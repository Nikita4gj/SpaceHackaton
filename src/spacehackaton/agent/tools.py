"""Инструменты (tools) агента поверх BankClient."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

from spacehackaton.client import BankClient

_JSON_ADAPTER: TypeAdapter[Any] = TypeAdapter(Any)


class ToolArgumentError(ValueError):
    """Ошибка имени инструмента или валидации аргументов от LLM."""


def _reject_bool_or_float(value: Any) -> Any:
    if isinstance(value, (bool, float)):
        raise ValueError("ожидается целое число")
    return value


ToolPositiveInt = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(gt=0)]


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetClientArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(
        description="Уникальный числовой идентификатор клиента банка (например, 2000000020)."
    )


@dataclass(frozen=True, slots=True)
class _ToolSpec:
    name: str
    description: str
    params_model: type[BaseModel]
    handler: Callable[[Any], Any]


def _to_openai_schema(spec: _ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": spec.params_model.model_json_schema(),
        },
    }


class BankTools:
    """Адаптер между вызовами инструментов LLM и методами BankClient."""

    def __init__(self, bank_client: BankClient) -> None:
        self._bank_client = bank_client
        specs = [
            _ToolSpec(
                name="get_client",
                description=(
                    "Получить регистрационные данные клиента банка по его ID: "
                    "наименование, УНП, филиал, юридический адрес, контакты и список счетов."
                ),
                params_model=GetClientArgs,
                handler=lambda params: self._bank_client.get_client(params.client_id),
            ),
        ]
        self._tools: dict[str, _ToolSpec] = {spec.name: spec for spec in specs}
        self.schemas: list[dict[str, Any]] = [_to_openai_schema(spec) for spec in specs]

    def execute(self, name: str, args: dict[str, Any]) -> Any:
        """Выполняет инструмент по имени и возвращает JSON-совместимые данные."""
        if not isinstance(args, dict):
            raise ToolArgumentError(
                f"Аргументы инструмента должны быть объектом dict, получено {type(args).__name__}"
            )
        spec = self._tools.get(name)
        if spec is None:
            raise ToolArgumentError(f"Неизвестный инструмент: {name}")

        try:
            validated = spec.params_model.model_validate(args)
        except ValidationError as exc:
            raise ToolArgumentError(str(exc)) from exc

        result = spec.handler(validated)
        return _JSON_ADAPTER.dump_python(result, mode="json")
