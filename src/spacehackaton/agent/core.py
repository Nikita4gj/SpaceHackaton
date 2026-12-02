"""Ядро диалогового агента с циклом Tool Calling."""

import json
from typing import Any, Final

from openai import OpenAI, OpenAIError

from spacehackaton.agent.prompts import SYSTEM_PROMPT
from spacehackaton.agent.tools import BankTools, ToolArgumentError
from spacehackaton.agent.topic_guard import CLARIFY_REPLY, OFF_TOPIC_REPLY, TopicGuard
from spacehackaton.audit import AuditEventType, AuditLogger
from spacehackaton.client import BankApiException

DEFAULT_MAX_STEPS: Final = 8
DEFAULT_MAX_HISTORY: Final = 80


class AgentLlmError(RuntimeError):
    """Сбой обращения к LLM-серверу или некорректный ответ модели."""


class Agent:
    """Оркестрирует диалог с LLM, вызов инструментов BankTools и аудит-лог."""

    def __init__(
        self,
        llm_client: OpenAI,
        model: str,
        tools: BankTools,
        audit: AuditLogger,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_history: int = DEFAULT_MAX_HISTORY,
        temperature: float = 0.0,
        reasoning_effort: str | None = None,
        topic_guard: TopicGuard | None = None,
    ) -> None:
        if max_steps < 1:
            raise ValueError("max_steps должен быть >= 1")
        if max_history < 2:
            raise ValueError("max_history должен быть >= 2")
        self._llm_client = llm_client
        self._model = model
        self._tools = tools
        self._audit = audit
        self._system_prompt = system_prompt
        self._max_steps = max_steps
        self._max_history = max_history
        self._temperature = temperature
        # None — параметр не передаётся вовсе: не все OpenAI-совместимые серверы его знают.
        self._extra_params: dict[str, Any] = (
            {"reasoning_effort": reasoning_effort} if reasoning_effort is not None else {}
        )
        self._topic_guard = topic_guard or TopicGuard()

    def chat(
        self,
        user_message: str,
        history: list[dict[str, Any]] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Обрабатывает сообщение пользователя через цикл Tool Calling.

        Возвращает кортеж ``(финальный_ответ, обновлённая_история)`` без
        мутации переданного списка ``history``.
        """
        messages: list[dict[str, Any]] = list(history) if history is not None else []
        messages.append({"role": "user", "content": user_message})
        messages = _trim_history(messages, self._max_history)

        # Явный оффтоп отсекается до LLM: экономит вызов модели и не даёт увести агента в сторону.
        decision = self._topic_guard.check(user_message, history)
        if decision.topic in ("offtopic", "clarify"):
            reply = OFF_TOPIC_REPLY if decision.topic == "offtopic" else CLARIFY_REPLY
            self._audit.log(
                AuditEventType.OFF_TOPIC,
                topic=decision.topic,
                reason=decision.reason,
            )
            messages.append({"role": "assistant", "content": reply})
            return reply, _trim_history(messages, self._max_history)

        # Вызовы, уже упавшие с ошибкой в этом ходе: модель склонна повторять их
        # дословно, пока не кончится лимит шагов.
        failed_calls: set[tuple[str, str]] = set()

        for _ in range(self._max_steps):
            assistant_msg = self._call_llm(messages)
            tool_calls = getattr(assistant_msg, "tool_calls", None) or []

            if not tool_calls:
                reply = assistant_msg.content or ""
                messages.append({"role": "assistant", "content": reply})
                return reply, _trim_history(messages, self._max_history)

            normalized_calls = [
                (
                    tc.id,
                    tc.function.name,
                    tc.function.arguments
                    if isinstance(tc.function.arguments, dict)
                    else (tc.function.arguments or "{}"),
                )
                for tc in tool_calls
            ]

            messages.append(
                {
                    "role": "assistant",
                    "content": assistant_msg.content,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": raw_args
                                if isinstance(raw_args, str)
                                else _json_dumps(raw_args),
                            },
                        }
                        for call_id, name, raw_args in normalized_calls
                    ],
                }
            )

            for call_id, name, raw_args in normalized_calls:
                call_key = (name, _canonical_arguments(raw_args))
                if call_key in failed_calls:
                    tool_content = self._reject_repeated_call(name)
                else:
                    tool_content, succeeded = self._run_tool(name, raw_args)
                    if not succeeded:
                        failed_calls.add(call_key)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": tool_content,
                    }
                )

        fallback = (
            "Не удалось завершить обработку запроса за допустимое число шагов. "
            "Попробуйте уточнить или переформулировать запрос."
        )
        messages.append({"role": "assistant", "content": fallback})
        return fallback, _trim_history(messages, self._max_history)

    def _call_llm(self, messages: list[dict[str, Any]]) -> Any:
        try:
            response = self._llm_client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": self._system_prompt},
                    *_prepare_messages_for_llm(messages),
                ],
                tools=self._tools.schemas,
                temperature=self._temperature,
                **self._extra_params,
            )
        except OpenAIError as exc:
            self._audit.log(
                AuditEventType.LLM_ERROR,
                model=self._model,
                error=type(exc).__name__,
                message=str(exc),
            )
            raise AgentLlmError(f"Ошибка обращения к LLM: {exc}") from exc

        if not response.choices:
            self._audit.log(
                AuditEventType.LLM_ERROR,
                model=self._model,
                error="EmptyChoices",
                message="LLM вернула пустой список choices",
            )
            raise AgentLlmError("LLM вернула пустой список choices")

        return response.choices[0].message

    def _reject_repeated_call(self, name: str) -> str:
        message = (
            "Этот вызов с теми же аргументами уже завершился ошибкой. Не повторяй его: "
            "исправь аргументы по тексту прошлой ошибки, выбери другой инструмент "
            "или объясни пользователю, что не удалось сделать."
        )
        self._audit.log(
            AuditEventType.TOOL_ERROR,
            tool=name,
            error="RepeatedFailedCall",
            message=message,
        )
        return _json_dumps({"error": "RepeatedFailedCall", "message": message})

    def _run_tool(
        self, name: str, raw_arguments: str | dict[str, Any]
    ) -> tuple[str, bool]:
        """Выполняет инструмент; возвращает ``(содержимое_для_LLM, успех)``."""
        if isinstance(raw_arguments, dict):
            args: Any = raw_arguments
        else:
            try:
                args = json.loads(raw_arguments or "{}")
            except (json.JSONDecodeError, TypeError) as exc:
                self._audit.log(
                    AuditEventType.TOOL_ERROR,
                    tool=name,
                    error=type(exc).__name__,
                    message=str(exc),
                    raw_length=len(raw_arguments) if isinstance(raw_arguments, str) else 0,
                )
                return _json_dumps(
                    {"error": "InvalidToolArguments", "message": f"Некорректный JSON аргументов: {exc}"}
                ), False

        self._audit.log(AuditEventType.TOOL_CALL, tool=name, args=args)

        try:
            result = self._tools.execute(name, args)
        except BankApiException as exc:
            error_payload = exc.api_error.model_dump(mode="json")
            self._audit.log(
                AuditEventType.API_ERROR,
                tool=name,
                request_id=exc.request_id,
                idempotency_key=exc.idempotency_key,
                error=error_payload,
            )
            return _json_dumps(
                {
                    "error": error_payload,
                    "request_id": exc.request_id,
                    "idempotency_key": exc.idempotency_key,
                }
            ), False
        except ToolArgumentError as exc:
            self._audit.log(
                AuditEventType.TOOL_ERROR,
                tool=name,
                error=type(exc).__name__,
                message=str(exc),
            )
            return _json_dumps({"error": type(exc).__name__, "message": str(exc)}), False

        self._audit.log(AuditEventType.API_RESPONSE, tool=name, result=result)
        return _json_dumps(result), True


# Ollama собирает промпт из истории через Go-шаблон и печатает числа из arguments
# прошлых вызовов как float64 через %v: 2000000020 -> "2.00000002e+09" (экспонента
# начинается с 1e6). Модель копирует эту запись в следующие вызовы, и client_id /
# document_id перестают проходить валидацию. Строку шаблон выводит как есть, поэтому
# большие целые в истории отправляем строками; сами вызовы модель делает числами.
_LLM_SAFE_INT_LIMIT: Final = 1_000_000


def _stringify_large_ints(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and abs(value) >= _LLM_SAFE_INT_LIMIT:
        return str(value)
    if isinstance(value, dict):
        return {key: _stringify_large_ints(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_stringify_large_ints(item) for item in value]
    return value


def _llm_safe_arguments(raw_arguments: str) -> str:
    try:
        parsed = json.loads(raw_arguments)
    except (json.JSONDecodeError, TypeError):
        return raw_arguments
    return _json_dumps(_stringify_large_ints(parsed))


def _prepare_messages_for_llm(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Копия истории для отправки в LLM; сама история и аудит остаются как были."""
    prepared: list[dict[str, Any]] = []
    for message in messages:
        tool_calls = message.get("tool_calls")
        if message.get("role") == "assistant" and tool_calls:
            message = {
                **message,
                "tool_calls": [
                    {
                        **call,
                        "function": {
                            **call["function"],
                            "arguments": _llm_safe_arguments(call["function"]["arguments"]),
                        },
                    }
                    for call in tool_calls
                ],
            }
        prepared.append(message)
    return prepared


def _canonical_arguments(raw_arguments: str | dict[str, Any]) -> str:
    """Ключ для сравнения вызовов: порядок ключей и пробелы в JSON не важны."""
    if isinstance(raw_arguments, str):
        try:
            parsed: Any = json.loads(raw_arguments)
        except (json.JSONDecodeError, TypeError):
            return raw_arguments
    else:
        parsed = raw_arguments
    return json.dumps(parsed, sort_keys=True, ensure_ascii=False, default=str)


def _trim_history(messages: list[dict[str, Any]], max_history: int) -> list[dict[str, Any]]:
    if len(messages) <= max_history:
        return messages
    start = len(messages) - max_history
    while start < len(messages) and messages[start].get("role") != "user":
        start += 1
    if start >= len(messages):
        return messages[-max_history:]
    return messages[start:]


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)
