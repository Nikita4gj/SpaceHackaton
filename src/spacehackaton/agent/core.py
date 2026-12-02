"""Ядро диалогового агента с циклом Tool Calling."""

import json
from typing import Any, Final

from openai import OpenAI, OpenAIError

from spacehackaton.agent.prompts import SYSTEM_PROMPT
from spacehackaton.agent.tools import BankTools, ToolArgumentError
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
                tool_content = self._run_tool(name, raw_args)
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
                messages=[{"role": "system", "content": self._system_prompt}, *messages],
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

    def _run_tool(self, name: str, raw_arguments: str | dict[str, Any]) -> str:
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
                )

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
            )
        except ToolArgumentError as exc:
            self._audit.log(
                AuditEventType.TOOL_ERROR,
                tool=name,
                error=type(exc).__name__,
                message=str(exc),
            )
            return _json_dumps({"error": type(exc).__name__, "message": str(exc)})

        self._audit.log(AuditEventType.API_RESPONSE, tool=name, result=result)
        return _json_dumps(result)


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
