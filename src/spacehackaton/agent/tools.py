"""Инструменты (tools) агента поверх BankClient."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from spacehackaton.client import (
    BankClient,
    Counterparty,
    DocumentAttribute,
    DocType,
    ServiceType,
    SignType,
)

_JSON_ADAPTER: TypeAdapter[Any] = TypeAdapter(Any)


class ToolArgumentError(ValueError):
    """Ошибка имени инструмента или валидации аргументов от LLM."""


def _reject_bool_or_float(value: Any) -> Any:
    if isinstance(value, (bool, float)):
        raise ValueError("ожидается целое число")
    return value


ToolPositiveInt = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(gt=0)]
ToolNonNegativeInt = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=0)]
ToolDocumentsLimit = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=1, le=100)]
ToolNonBlankStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetClientArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(
        description="Уникальный числовой идентификатор клиента банка (например, 2000000020)."
    )


class FindCounterpartyArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(
        description="Идентификатор клиента банка, чей справочник контрагентов нужен."
    )
    query: ToolNonBlankStr = Field(
        description="Название, часть названия или УНП контрагента."
    )


class GetBalanceArgs(_ToolArgs):
    account_number: ToolNonBlankStr = Field(
        description="Номер счёта в формате IBAN, например BY02BPSB30121962750139330010."
    )


class GetDocumentsArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    doc_type: DocType | None = Field(default=None, description="Тип документа.")
    status_id: ToolPositiveInt | None = Field(
        default=None,
        description="Идентификатор статуса, если нужны документы конкретного статуса.",
    )
    date_from: date | None = Field(
        default=None, description="Начало периода в формате YYYY-MM-DD."
    )
    date_to: date | None = Field(
        default=None, description="Конец периода в формате YYYY-MM-DD."
    )
    is_favorite: bool | None = Field(
        default=None, description="Вернуть только избранные документы."
    )
    limit: ToolDocumentsLimit | None = Field(
        default=None,
        description="Сколько документов вернуть, от 1 до 100. Без необходимости не больше 20.",
    )
    offset: ToolNonNegativeInt | None = Field(
        default=None, description="Смещение от начала списка для постраничного вывода."
    )

    @model_validator(mode="after")
    def _check_period(self) -> "GetDocumentsArgs":
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("date_from не может быть позже date_to")
        return self


class CreateDocumentArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    customer_creator_id: ToolPositiveInt | None = Field(
        default=None,
        description="ID создателя документа. Если не указан, используется client_id.",
    )
    doc_type: DocType = Field(
        default=DocType.PAYDOCBY, description="Тип создаваемого документа."
    )
    service_type: ServiceType = Field(
        default=ServiceType.MOBILE_CLIENT, description="Канал обслуживания клиента."
    )


class DocumentAttributeArg(_ToolArgs):
    enum_name: ToolNonBlankStr = Field(
        description=(
            "Системное имя реквизита документа (enumName). "
            "Не придумывай имя: если оно неизвестно, уточни у пользователя."
        )
    )
    value: str | None = Field(
        default=None,
        description="Значение реквизита. null или пустая строка очищают реквизит.",
    )


class UpdateDocumentArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    document_id: ToolPositiveInt = Field(description="Идентификатор документа.")
    attributes: list[DocumentAttributeArg] = Field(
        min_length=1,
        description="Реквизиты для заполнения. Повторяющиеся enum_name запрещены.",
    )
    is_favorite: bool | None = Field(
        default=None, description="Пометить документ избранным."
    )

    @model_validator(mode="after")
    def _check_unique_attributes(self) -> "UpdateDocumentArgs":
        seen: set[str] = set()
        for attribute in self.attributes:
            if attribute.enum_name in seen:
                raise ValueError(f"дублирующийся enum_name: {attribute.enum_name}")
            seen.add(attribute.enum_name)
        return self


class SignDocumentArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    document_id: ToolPositiveInt = Field(description="Идентификатор документа.")
    signer_id: ToolPositiveInt | None = Field(
        default=None, description="ID подписанта. Если не указан, используется client_id."
    )
    sign_type: SignType = Field(
        description="Способ подписи. Для подтверждения по SMS используй OTP_SMS."
    )
    signature: ToolNonBlankStr = Field(
        description=(
            "Для OTP_SMS — код из SMS, который ввёл пользователь. "
            "Для GOS_ECP и MOBILE_ECP — Base64 ЭЦП. Никогда не выдумывай значение."
        )
    )
    certificate_serial: ToolNonBlankStr | None = Field(
        default=None,
        description="Серийный номер сертификата; обязателен для GOS_ECP и MOBILE_ECP.",
    )
    post_client_signer_id: ToolPositiveInt | None = Field(
        default=None,
        description="ID дополнительного подписанта после клиента, если требуется.",
    )

    @model_validator(mode="after")
    def _check_certificate_serial(self) -> "SignDocumentArgs":
        if (
            self.sign_type in (SignType.GOS_ECP, SignType.MOBILE_ECP)
            and self.certificate_serial is None
        ):
            raise ValueError("certificate_serial обязателен для GOS_ECP и MOBILE_ECP")
        return self


@dataclass(frozen=True, slots=True)
class _ToolSpec:
    name: str
    description: str
    params_model: type[BaseModel]
    handler: Callable[[Any], Any]


def _inline_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Разворачивает ``$defs``/``$ref``: часть LLM-бэкендов их не понимает."""
    definitions = schema.get("$defs")
    if not definitions:
        return schema

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/$defs/"):
                target = definitions.get(ref.rsplit("/", 1)[-1])
                if target is not None:
                    return resolve(target)
            return {key: resolve(value) for key, value in node.items() if key != "$defs"}
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    resolved = resolve(schema)
    resolved.pop("$defs", None)
    return resolved


def _to_openai_schema(spec: _ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": spec.name,
            "description": spec.description,
            "parameters": _inline_json_schema(spec.params_model.model_json_schema()),
        },
    }


class BankTools:
    """Адаптер между вызовами инструментов LLM и методами BankClient."""

    def __init__(self, bank_client: BankClient) -> None:
        self._bank_client = bank_client
        specs = self._build_specs()
        self._tools: dict[str, _ToolSpec] = {spec.name: spec for spec in specs}
        self.schemas: list[dict[str, Any]] = [_to_openai_schema(spec) for spec in specs]

    def _build_specs(self) -> list[_ToolSpec]:
        return [
            _ToolSpec(
                name="get_client",
                description=(
                    "Получить регистрационные данные клиента банка по его ID: "
                    "наименование, УНП, филиал, юридический адрес, контакты и список счетов."
                ),
                params_model=GetClientArgs,
                handler=lambda params: self._bank_client.get_client(params.client_id),
            ),
            _ToolSpec(
                name="find_counterparty",
                description=(
                    "Найти контрагента клиента по названию или УНП. Вызывай перед "
                    "созданием платёжного документа, если получатель назван словами."
                ),
                params_model=FindCounterpartyArgs,
                handler=self._find_counterparty,
            ),
            _ToolSpec(
                name="get_balance",
                description=(
                    "Получить остаток и валюту счёта по его номеру IBAN. "
                    "Номера счетов можно взять из get_client."
                ),
                params_model=GetBalanceArgs,
                handler=lambda params: self._bank_client.get_balance(params.account_number),
            ),
            _ToolSpec(
                name="get_documents",
                description=(
                    "Получить документы клиента (платёжные поручения) со статусами. "
                    "Можно фильтровать по типу, статусу, периоду и избранному."
                ),
                params_model=GetDocumentsArgs,
                handler=lambda params: self._bank_client.get_documents(
                    params.client_id,
                    doc_type=params.doc_type,
                    status_id=params.status_id,
                    date_from=params.date_from,
                    date_to=params.date_to,
                    is_favorite=params.is_favorite,
                    limit=params.limit,
                    offset=params.offset,
                ),
            ),
            _ToolSpec(
                name="create_document",
                description=(
                    "Создать черновик платёжного документа. Деньги не списываются. "
                    "После создания заполни реквизиты через update_document."
                ),
                params_model=CreateDocumentArgs,
                handler=lambda params: self._bank_client.create_document(
                    params.client_id,
                    customer_creator_id=params.customer_creator_id or params.client_id,
                    doc_type=params.doc_type,
                    service_type=params.service_type,
                ),
            ),
            _ToolSpec(
                name="update_document",
                description=(
                    "Заполнить реквизиты черновика документа списком пар enumName/value. "
                    "null или пустая строка очищают реквизит."
                ),
                params_model=UpdateDocumentArgs,
                handler=lambda params: self._bank_client.update_document(
                    params.client_id,
                    params.document_id,
                    attributes=[
                        DocumentAttribute(enum_name=attribute.enum_name, value=attribute.value)
                        for attribute in params.attributes
                    ],
                    is_favorite=params.is_favorite,
                ),
            ),
            _ToolSpec(
                name="sign_document",
                description=(
                    "Подписать и отправить документ. Вызывай только после явного "
                    "подтверждения пользователя. Для OTP_SMS код из SMS вводит "
                    "пользователь; никогда не придумывай код и не подставляй пример."
                ),
                params_model=SignDocumentArgs,
                handler=lambda params: self._bank_client.sign_document(
                    params.client_id,
                    params.document_id,
                    signer_id=params.signer_id or params.client_id,
                    sign_type=params.sign_type,
                    signature=params.signature,
                    certificate_serial=params.certificate_serial,
                    post_client_signer_id=params.post_client_signer_id,
                ),
            ),
        ]

    def _find_counterparty(self, params: FindCounterpartyArgs) -> list[Counterparty]:
        if params.query.isdigit():
            return self._bank_client.get_counterparties(params.client_id, unp=params.query)
        return self._bank_client.get_counterparties(params.client_id, name=params.query)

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
