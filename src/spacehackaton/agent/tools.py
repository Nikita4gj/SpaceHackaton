"""Инструменты (tools) агента поверх BankClient."""

import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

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

from spacehackaton.agent.document_data import (
    ATTR_AMOUNT,
    ATTR_COUNTERPARTY,
    ATTR_COUNTERPARTY_ACCOUNT,
    ATTR_COUNTERPARTY_BANK_NAME,
    ATTR_COUNTERPARTY_BIC,
    ATTR_COUNTERPARTY_COUNTRY,
    ATTR_COUNTERPARTY_UNP,
    ATTR_CURRENCY,
    ATTR_CUSTOMER_ACCOUNT,
    ATTR_DOC_DATE,
    ATTR_PURPOSE,
    DocumentView,
    counterparty_key,
    document_payload,
    fetch_document_views,
    group_by_currency,
    group_label,
    iso_date,
    money,
    sum_amounts,
    to_view,
)
from spacehackaton.client import (
    BankApiException,
    BankClient,
    Counterparty,
    Document,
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


def _parse_decimal_input(value: Any) -> Any:
    # Деньги принимаем строкой, целым числом или JSON-числом. Float переводим
    # через str, чтобы не протащить двоичные артефакты вроде 0.30000000000000004.
    if isinstance(value, bool):
        raise ValueError("ожидается десятичное число или строка с числом")
    if isinstance(value, float):
        return str(value)
    return value


ToolPositiveInt = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(gt=0)]
ToolNonNegativeInt = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=0)]
ToolDocumentsLimit = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=1, le=100)]
ToolNonBlankStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ToolNonNegativeDecimal = Annotated[
    Decimal, BeforeValidator(_parse_decimal_input), Field(ge=0)
]
ToolPositiveDecimal = Annotated[
    Decimal, BeforeValidator(_parse_decimal_input), Field(gt=0)
]
ToolTopN = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=1, le=50)]
ToolHorizonDays = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=1, le=365)]
ToolHistoryDays = Annotated[int, BeforeValidator(_reject_bool_or_float), Field(ge=7, le=365)]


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


class SearchDocumentsArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    counterparty: ToolNonBlankStr | None = Field(
        default=None,
        description="Часть названия или УНП контрагента. Регистр не важен.",
    )
    purpose: ToolNonBlankStr | None = Field(
        default=None, description="Часть назначения платежа."
    )
    amount_min: ToolNonNegativeDecimal | None = Field(
        default=None, description="Минимальная сумма включительно."
    )
    amount_max: ToolNonNegativeDecimal | None = Field(
        default=None, description="Максимальная сумма включительно."
    )
    date_from: date | None = Field(
        default=None, description="Начало периода в формате YYYY-MM-DD."
    )
    date_to: date | None = Field(
        default=None, description="Конец периода в формате YYYY-MM-DD."
    )
    status: ToolNonBlankStr | None = Field(
        default=None,
        description="Название статуса (например, 'Исполнен') или его числовой ID.",
    )
    currency: ToolNonBlankStr | None = Field(
        default=None, description="Код валюты, например BYN."
    )
    doc_number: ToolNonBlankStr | None = Field(
        default=None, description="Часть номера документа."
    )
    sort_by: Literal["date", "amount"] = Field(
        default="date", description="Поле сортировки: date или amount."
    )
    descending: bool = Field(
        default=True, description="True — от новых/больших к старым/меньшим."
    )
    limit: ToolTopN = Field(
        default=20, description="Сколько документов вернуть, от 1 до 50."
    )

    @model_validator(mode="after")
    def _check_ranges(self) -> "SearchDocumentsArgs":
        if (
            self.amount_min is not None
            and self.amount_max is not None
            and self.amount_min > self.amount_max
        ):
            raise ValueError("amount_min не может быть больше amount_max")
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("date_from не может быть позже date_to")
        return self


class DocumentsSummaryArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    date_from: date | None = Field(
        default=None, description="Начало периода в формате YYYY-MM-DD."
    )
    date_to: date | None = Field(
        default=None, description="Конец периода в формате YYYY-MM-DD."
    )
    group_by: Literal["counterparty", "month", "status", "currency", "none"] = Field(
        default="counterparty",
        description="Как сгруппировать итоги: counterparty, month, status, currency или none.",
    )
    top_n: ToolTopN = Field(
        default=10, description="Сколько групп вернуть, от 1 до 50."
    )

    @model_validator(mode="after")
    def _check_period(self) -> "DocumentsSummaryArgs":
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("date_from не может быть позже date_to")
        return self


class ForecastCashflowArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    account_number: ToolNonBlankStr | None = Field(
        default=None,
        description="IBAN конкретного счёта. Если не указан — все счета клиента.",
    )
    horizon_days: ToolHorizonDays = Field(
        default=30, description="Горизонт прогноза в днях, от 1 до 365."
    )
    history_days: ToolHistoryDays = Field(
        default=90,
        description="Окно истории для среднего дневного расхода, от 7 до 365 дней.",
    )


class FindAnomaliesArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    history_days: ToolHistoryDays = Field(
        default=180, description="Окно истории для анализа, от 7 до 365 дней."
    )
    z_threshold: float = Field(
        default=2.0,
        ge=1.0,
        le=10.0,
        description="Порог z-score: чем меньше, тем больше платежей попадёт в аномалии.",
    )
    min_history: int = Field(
        default=3,
        ge=2,
        le=50,
        description="Минимум платежей контрагенту, чтобы считать его историю достаточной.",
    )
    limit: ToolTopN = Field(
        default=20, description="Сколько аномалий вернуть, от 1 до 50."
    )


class ComparePeriodsArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    period_a_from: date = Field(description="Начало первого периода YYYY-MM-DD.")
    period_a_to: date = Field(description="Конец первого периода YYYY-MM-DD.")
    period_b_from: date = Field(description="Начало второго периода YYYY-MM-DD.")
    period_b_to: date = Field(description="Конец второго периода YYYY-MM-DD.")
    top_n: ToolTopN = Field(
        default=10, description="Сколько контрагентов с наибольшим изменением вернуть."
    )

    @model_validator(mode="after")
    def _check_periods(self) -> "ComparePeriodsArgs":
        if self.period_a_from > self.period_a_to:
            raise ValueError("period_a_from не может быть позже period_a_to")
        if self.period_b_from > self.period_b_to:
            raise ValueError("period_b_from не может быть позже period_b_to")
        return self


class CounterpartyProfileArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    counterparty: ToolNonBlankStr = Field(
        description="Название, часть названия или УНП контрагента."
    )
    history_days: ToolHistoryDays = Field(
        default=365, description="Окно истории в днях, от 7 до 365."
    )


class CheckFundsArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    amount: ToolPositiveDecimal = Field(
        description="Сумма будущего платежа, которую нужно проверить."
    )
    account_number: ToolNonBlankStr | None = Field(
        default=None,
        description="IBAN конкретного счёта. Если не указан — все счета клиента.",
    )
    currency: ToolNonBlankStr | None = Field(
        default=None, description="Код валюты, например BYN."
    )
    horizon_days: ToolHorizonDays = Field(
        default=30,
        description="На сколько дней вперёд учитывать ближайшие списания.",
    )
    include_upcoming: bool = Field(
        default=True,
        description="Учитывать ли будущие платежи с датой исполнения в горизонте.",
    )


class ExplainDocumentArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    document_id: ToolPositiveInt = Field(description="Идентификатор документа.")


class PreparePaymentArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(description="Идентификатор клиента банка.")
    amount: ToolPositiveDecimal = Field(description="Сумма платежа.")
    counterparty: ToolNonBlankStr = Field(
        description=(
            "Название или УНП контрагента. Если в справочнике ровно одно "
            "совпадение, реквизиты подставятся автоматически."
        )
    )
    payment_purpose: ToolNonBlankStr = Field(description="Назначение платежа.")
    customer_account: ToolNonBlankStr | None = Field(
        default=None,
        description="IBAN счёта плательщика. Если не указан — первый счёт клиента.",
    )
    counterparty_account: ToolNonBlankStr | None = Field(
        default=None, description="IBAN счёта контрагента."
    )
    counterparty_unp: ToolNonBlankStr | None = Field(
        default=None, description="УНП контрагента."
    )
    counterparty_bank_bic: ToolNonBlankStr | None = Field(
        default=None, description="БИК банка контрагента."
    )
    counterparty_bank_name: ToolNonBlankStr | None = Field(
        default=None, description="Название банка контрагента."
    )
    counterparty_bank_country_code: ToolNonBlankStr | None = Field(
        default=None, description="Код страны банка контрагента, например BY."
    )
    currency: ToolNonBlankStr = Field(
        default="BYN", description="Код валюты платежа."
    )
    doc_date: date | None = Field(
        default=None,
        description="Дата документа YYYY-MM-DD. Если не указана — сегодня.",
    )
    payment_type: ToolNonBlankStr | None = Field(
        default=None, description="Код типа платежа, если он известен."
    )
    payment_urgency: ToolNonBlankStr | None = Field(
        default=None, description="Код срочности платежа, если он известен."
    )
    charges_type: ToolNonBlankStr | None = Field(
        default=None, description="Код распределения комиссии, если он известен."
    )
    is_favorite: bool = Field(
        default=False, description="Пометить черновик избранным."
    )
    idempotency_key: ToolNonBlankStr | None = Field(
        default=None,
        description="UUID для идемпотентного создания. Обычно не нужен.",
    )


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


def _matches_search(view: DocumentView, params: SearchDocumentsArgs) -> bool:
    if params.counterparty is not None:
        needle = params.counterparty.casefold()
        if (
            needle not in (view.counterparty or "").casefold()
            and needle not in (view.counterparty_unp or "").casefold()
        ):
            return False
    if params.purpose is not None:
        if params.purpose.casefold() not in (view.purpose or "").casefold():
            return False
    if params.amount_min is not None:
        if view.amount is None or view.amount < params.amount_min:
            return False
    if params.amount_max is not None:
        if view.amount is None or view.amount > params.amount_max:
            return False
    if not _in_period(view.effective_date, params.date_from, params.date_to):
        return False
    if params.status is not None:
        if params.status.isdigit():
            if view.status_id != int(params.status):
                return False
        elif params.status.casefold() not in view.status_name.casefold():
            return False
    if params.currency is not None:
        if (view.currency or "").casefold() != params.currency.casefold():
            return False
    if params.doc_number is not None:
        if params.doc_number.casefold() not in (view.doc_number or "").casefold():
            return False
    return True


def _sort_value(view: DocumentView, sort_by: str) -> Decimal | date | None:
    return view.amount if sort_by == "amount" else view.effective_date


def _in_period(value: date | None, date_from: date | None, date_to: date | None) -> bool:
    if value is None:
        return date_from is None and date_to is None
    if date_from is not None and value < date_from:
        return False
    if date_to is not None and value > date_to:
        return False
    return True


def _summary(items: list[DocumentView]) -> dict[str, Any]:
    amounts = [view.amount for view in items if view.amount is not None]
    total = sum(amounts, Decimal(0))
    return {
        "count": len(items),
        "total": money(total),
        "average": money(total / len(amounts)) if amounts else None,
        "min": money(min(amounts)) if amounts else None,
        "max": money(max(amounts)) if amounts else None,
    }


def _group_summary(
    items: list[DocumentView], group_by: str, top_n: int
) -> list[dict[str, Any]]:
    if group_by == "none":
        return []
    grouped: dict[str, list[DocumentView]] = defaultdict(list)
    for view in items:
        grouped[group_label(view, group_by)].append(view)

    result = [
        {"key": key, **_summary(group_items)}
        for key, group_items in grouped.items()
    ]
    result.sort(key=lambda item: Decimal(item["total"] or "0"), reverse=True)
    return result[:top_n]


def _observed_days(
    history: list[DocumentView], today: date, configured_days: int
) -> int:
    dates = [view.effective_date for view in history if view.effective_date is not None]
    if not dates:
        return configured_days
    observed = (today - min(dates)).days + 1
    return max(1, min(configured_days, observed))


def _compare_currencies(
    period_a: list[DocumentView], period_b: list[DocumentView], top_n: int
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    currencies = sorted(
        {view.currency or "UNKNOWN" for view in period_a + period_b}
    )
    for currency in currencies:
        a_items = [view for view in period_a if (view.currency or "UNKNOWN") == currency]
        b_items = [view for view in period_b if (view.currency or "UNKNOWN") == currency]
        a_total = sum_amounts(a_items)
        b_total = sum_amounts(b_items)
        delta = b_total - a_total

        result[currency] = {
            "period_a_total": money(a_total),
            "period_b_total": money(b_total),
            "delta": money(delta),
            "delta_percent": _percent(delta, a_total),
            "top_changes": _counterparty_changes(a_items, b_items, top_n),
        }
    return result


def _counterparty_changes(
    period_a: list[DocumentView], period_b: list[DocumentView], top_n: int
) -> list[dict[str, Any]]:
    keys = {counterparty_key(view) for view in period_a + period_b}
    changes: list[dict[str, Any]] = []

    for key in keys:
        a_total = sum_amounts(
            view for view in period_a if counterparty_key(view) == key
        )
        b_total = sum_amounts(
            view for view in period_b if counterparty_key(view) == key
        )
        delta = b_total - a_total
        if delta == 0:
            continue
        sample = next(
            view for view in period_a + period_b if counterparty_key(view) == key
        )
        changes.append(
            {
                "counterparty": sample.counterparty or "Без контрагента",
                "period_a": money(a_total),
                "period_b": money(b_total),
                "delta": money(delta),
                "delta_percent": _percent(delta, a_total),
            }
        )

    changes.sort(key=lambda item: abs(Decimal(item["delta"] or "0")), reverse=True)
    return changes[:top_n]


def _percent(delta: Decimal, base: Decimal) -> float | None:
    if base == 0:
        return None
    return round(float(delta / base * 100), 1)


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
            _ToolSpec(
                name="search_documents",
                description=(
                    "Найти платежи по контрагенту, сумме, дате, статусу, валюте, "
                    "номеру или назначению. Умеет сортировать по дате или сумме. "
                    "Используй для вопросов вроде «самая дорогая транзакция», "
                    "«платежи ООО Альфа за ноябрь», «что я платил в декабре»."
                ),
                params_model=SearchDocumentsArgs,
                handler=self._search_documents,
            ),
            _ToolSpec(
                name="documents_summary",
                description=(
                    "Посчитать агрегаты по платежам: количество, сумму, среднее, "
                    "минимум, максимум и топ-группы по контрагенту, месяцу, статусу "
                    "или валюте. Используй для «сколько я потратил», «на что уходит "
                    "больше всего», «средний платёж»."
                ),
                params_model=DocumentsSummaryArgs,
                handler=self._documents_summary,
            ),
            _ToolSpec(
                name="forecast_cashflow",
                description=(
                    "Спрогнозировать остаток на счетах по истории исходящих платежей "
                    "и будущим датам исполнения. Возвращает средний дневной расход, "
                    "ожидаемый остаток и количество дней до нуля. Используй для "
                    "«хватит ли денег до конца месяца», «когда закончатся деньги»."
                ),
                params_model=ForecastCashflowArgs,
                handler=self._forecast_cashflow,
            ),
            _ToolSpec(
                name="find_anomalies",
                description=(
                    "Найти нетипичные платежи: сумма резко отличается от истории "
                    "этого контрагента, а также точные дубли. Используй для «есть ли "
                    "странные или нетипичные платежи»."
                ),
                params_model=FindAnomaliesArgs,
                handler=self._find_anomalies,
            ),
            _ToolSpec(
                name="compare_periods",
                description=(
                    "Сравнить два периода по суммам и контрагентам, показать "
                    "изменение в деньгах и процентах. Используй для «в этом месяце "
                    "больше, чем в прошлом?»."
                ),
                params_model=ComparePeriodsArgs,
                handler=self._compare_periods,
            ),
            _ToolSpec(
                name="counterparty_profile",
                description=(
                    "Показать историю расчётов с конкретным контрагентом: сколько "
                    "платили, как часто, средний и последний платёж, назначения и "
                    "разбивку по месяцам. Используй для «что я платил Альфе»."
                ),
                params_model=CounterpartyProfileArgs,
                handler=self._counterparty_profile,
            ),
            _ToolSpec(
                name="check_funds",
                description=(
                    "Проверить, хватит ли остатка на счёте на платёж с учётом "
                    "ближайших списаний. Возвращает доступную сумму, достаточность "
                    "и нехватку. Используй перед подготовкой платежа."
                ),
                params_model=CheckFundsArgs,
                handler=self._check_funds,
            ),
            _ToolSpec(
                name="explain_document",
                description=(
                    "Объяснить статус документа и каких обязательных реквизитов не "
                    "хватает для подписания. Используй, если пользователь спрашивает, "
                    "почему документ не готов или что нужно заполнить."
                ),
                params_model=ExplainDocumentArgs,
                handler=self._explain_document,
            ),
            _ToolSpec(
                name="prepare_payment",
                description=(
                    "Создать черновик платёжного документа и заполнить реквизиты. "
                    "Деньги не списываются. После вызова покажи пользователю полные "
                    "реквизиты и запроси явное подтверждение; подписывай только через "
                    "sign_document после подтверждения."
                ),
                params_model=PreparePaymentArgs,
                handler=self._prepare_payment,
            ),
        ]

    def _find_counterparty(self, params: FindCounterpartyArgs) -> list[Counterparty]:
        if params.query.isdigit():
            return self._bank_client.get_counterparties(params.client_id, unp=params.query)
        return self._bank_client.get_counterparties(params.client_id, name=params.query)

    def _search_documents(self, params: SearchDocumentsArgs) -> dict[str, Any]:
        views = fetch_document_views(self._bank_client, params.client_id)
        matched = [view for view in views if _matches_search(view, params)]

        present = [view for view in matched if _sort_value(view, params.sort_by) is not None]
        absent = [view for view in matched if _sort_value(view, params.sort_by) is None]
        present.sort(key=lambda view: _sort_value(view, params.sort_by), reverse=params.descending)
        ordered = present + absent

        return {
            "total_matched": len(ordered),
            "returned": min(len(ordered), params.limit),
            "documents": [document_payload(view) for view in ordered[: params.limit]],
        }

    def _documents_summary(self, params: DocumentsSummaryArgs) -> dict[str, Any]:
        views = fetch_document_views(self._bank_client, params.client_id)
        filtered = [
            view
            for view in views
            if _in_period(view.effective_date, params.date_from, params.date_to)
        ]

        currencies: dict[str, Any] = {}
        for currency, items in sorted(group_by_currency(filtered).items()):
            currencies[currency] = {
                **_summary(items),
                "groups": _group_summary(items, params.group_by, params.top_n),
            }

        return {
            "documents": len(filtered),
            "period": {
                "date_from": iso_date(params.date_from),
                "date_to": iso_date(params.date_to),
            },
            "group_by": params.group_by,
            "currencies": currencies,
        }

    def _forecast_cashflow(self, params: ForecastCashflowArgs) -> dict[str, Any]:
        client = self._bank_client.get_client(params.client_id)
        accounts = (
            [params.account_number]
            if params.account_number is not None
            else list(client.accounts)
        )
        today = date.today()
        history_start = today - timedelta(days=params.history_days)
        horizon_end = today + timedelta(days=params.horizon_days)
        views = fetch_document_views(self._bank_client, params.client_id)
        has_account_attribute = any(view.customer_account for view in views)

        result: list[dict[str, Any]] = []
        for account in accounts:
            try:
                balance = self._bank_client.get_balance(account)
            except BankApiException as exc:
                result.append({"account": account, "error": exc.api_error.message})
                continue

            account_views = [
                view
                for view in views
                if not has_account_attribute or view.customer_account == account
            ]
            history = [
                view
                for view in account_views
                if view.amount is not None
                and view.effective_date is not None
                and history_start <= view.effective_date <= today
            ]
            spent = sum_amounts(history)
            observed_days = _observed_days(history, today, params.history_days)
            average_daily = spent / observed_days if observed_days else Decimal(0)

            upcoming = [
                view
                for view in account_views
                if view.amount is not None
                and view.execution_at is not None
                and today < view.execution_at.date() <= horizon_end
            ]
            upcoming.sort(key=lambda view: view.execution_at or datetime.min)
            upcoming_total = sum_amounts(upcoming)
            available = balance.balance - upcoming_total
            projected = available - average_daily * params.horizon_days

            result.append(
                {
                    "account": account,
                    "currency": balance.currency.alpha_code or balance.currency.code,
                    "balance": money(balance.balance),
                    "history_payments": len(history),
                    "history_spent": money(spent),
                    "history_observed_days": observed_days,
                    "average_daily_outflow": money(average_daily),
                    "upcoming_payments_count": len(upcoming),
                    "upcoming_payments_total": money(upcoming_total),
                    "horizon_days": params.horizon_days,
                    "projected_balance": money(projected),
                    "days_until_zero": (
                        max(0, int(available / average_daily))
                        if average_daily > 0
                        else None
                    ),
                    "sufficient": projected >= 0,
                    "upcoming_payments": [
                        document_payload(view) for view in upcoming[:10]
                    ],
                }
            )

        return {
            "as_of": today.isoformat(),
            "assumption": (
                "Учитываются только исходящие платежи; поступления не прогнозируются."
            ),
            "accounts": result,
        }

    def _find_anomalies(self, params: FindAnomaliesArgs) -> dict[str, Any]:
        today = date.today()
        start = today - timedelta(days=params.history_days)
        views = [
            view
            for view in fetch_document_views(self._bank_client, params.client_id)
            if view.amount is not None
            and view.effective_date is not None
            and start <= view.effective_date <= today
            and (view.counterparty or view.counterparty_unp)
        ]

        by_counterparty: dict[tuple[str, str], list[DocumentView]] = defaultdict(list)
        for view in views:
            by_counterparty[(counterparty_key(view), view.currency or "UNKNOWN")].append(
                view
            )

        anomalies: list[dict[str, Any]] = []
        for items in by_counterparty.values():
            if len(items) < params.min_history:
                continue
            amounts = [float(view.amount) for view in items if view.amount is not None]
            if not amounts:
                continue
            average = statistics.mean(amounts)
            deviation = statistics.pstdev(amounts)

            for view in items:
                if view.amount is None:
                    continue
                z_score = (
                    (float(view.amount) - average) / deviation
                    if deviation > 0
                    else 0.0
                )
                if abs(z_score) < params.z_threshold:
                    continue
                anomalies.append(
                    {
                        "document": document_payload(view),
                        "counterparty": view.counterparty,
                        "counterparty_average": money(Decimal(str(average))),
                        "counterparty_std": money(Decimal(str(deviation))),
                        "history_count": len(items),
                        "z_score": round(z_score, 2),
                    }
                )

        anomalies.sort(key=lambda item: abs(item["z_score"]), reverse=True)

        duplicate_groups: dict[
            tuple[str, str, Decimal | None, date | None], list[DocumentView]
        ] = defaultdict(list)
        for view in views:
            duplicate_groups[
                (
                    counterparty_key(view),
                    view.currency or "UNKNOWN",
                    view.amount,
                    view.effective_date,
                )
            ].append(view)
        duplicates = [
            {
                "count": len(group),
                "documents": [document_payload(view) for view in group],
            }
            for group in duplicate_groups.values()
            if len(group) > 1
        ]
        duplicates.sort(key=lambda item: item["count"], reverse=True)

        return {
            "analyzed_documents": len(views),
            "z_threshold": params.z_threshold,
            "anomalies": anomalies[: params.limit],
            "duplicates": duplicates[: params.limit],
        }

    def _compare_periods(self, params: ComparePeriodsArgs) -> dict[str, Any]:
        views = fetch_document_views(self._bank_client, params.client_id)
        period_a = [
            view
            for view in views
            if view.effective_date is not None
            and params.period_a_from <= view.effective_date <= params.period_a_to
        ]
        period_b = [
            view
            for view in views
            if view.effective_date is not None
            and params.period_b_from <= view.effective_date <= params.period_b_to
        ]

        return {
            "period_a": {
                "date_from": iso_date(params.period_a_from),
                "date_to": iso_date(params.period_a_to),
                "documents": len(period_a),
            },
            "period_b": {
                "date_from": iso_date(params.period_b_from),
                "date_to": iso_date(params.period_b_to),
                "documents": len(period_b),
            },
            "currencies": _compare_currencies(period_a, period_b, params.top_n),
        }

    def _counterparty_profile(self, params: CounterpartyProfileArgs) -> dict[str, Any]:
        today = date.today()
        start = today - timedelta(days=params.history_days)
        needle = params.counterparty.casefold()
        matched = [
            view
            for view in fetch_document_views(self._bank_client, params.client_id)
            if view.effective_date is not None
            and start <= view.effective_date <= today
            and (
                needle in (view.counterparty or "").casefold()
                or needle in (view.counterparty_unp or "").casefold()
            )
        ]

        grouped: dict[str, list[DocumentView]] = defaultdict(list)
        for view in matched:
            grouped[counterparty_key(view)].append(view)

        profiles: list[dict[str, Any]] = []
        for items in grouped.values():
            dates = [view.effective_date for view in items if view.effective_date is not None]
            last_item = max(
                items, key=lambda view: (view.effective_date or date.min, view.id)
            )
            purposes = Counter(view.purpose for view in items if view.purpose)

            monthly: dict[str, Decimal] = defaultdict(lambda: Decimal(0))
            for view in items:
                if view.effective_date is not None and view.amount is not None:
                    monthly[view.effective_date.strftime("%Y-%m")] += view.amount

            currency_totals: dict[str, Any] = {}
            for currency, currency_items in group_by_currency(items).items():
                currency_totals[currency] = _summary(currency_items)

            profiles.append(
                {
                    "counterparty": items[0].counterparty,
                    "unp": items[0].counterparty_unp,
                    "payments": len(items),
                    "currencies": currency_totals,
                    "first_payment": iso_date(min(dates)) if dates else None,
                    "last_payment": iso_date(last_item.effective_date),
                    "last_amount": money(last_item.amount),
                    "top_purposes": [
                        {"purpose": purpose, "count": count}
                        for purpose, count in purposes.most_common(5)
                    ],
                    "monthly": [
                        {"month": month, "total": money(total)}
                        for month, total in sorted(monthly.items())
                    ],
                }
            )

        profiles.sort(key=lambda profile: profile["payments"], reverse=True)
        return {"query": params.counterparty, "profiles": profiles[:10]}

    def _check_funds(self, params: CheckFundsArgs) -> dict[str, Any]:
        client = self._bank_client.get_client(params.client_id)
        accounts = (
            [params.account_number]
            if params.account_number is not None
            else list(client.accounts)
        )
        today = date.today()
        horizon_end = today + timedelta(days=params.horizon_days)
        views = fetch_document_views(self._bank_client, params.client_id)
        has_account_attribute = any(view.customer_account for view in views)

        result: list[dict[str, Any]] = []
        for account in accounts:
            try:
                balance = self._bank_client.get_balance(account)
            except BankApiException as exc:
                result.append({"account": account, "error": exc.api_error.message})
                continue

            currency = balance.currency.alpha_code or balance.currency.code
            if params.currency is not None and params.currency.casefold() not in {
                currency.casefold(),
                balance.currency.code.casefold(),
            }:
                continue

            upcoming = [
                view
                for view in views
                if (not has_account_attribute or view.customer_account == account)
                and view.amount is not None
                and view.execution_at is not None
                and today < view.execution_at.date() <= horizon_end
            ]
            upcoming_total = (
                sum_amounts(upcoming) if params.include_upcoming else Decimal(0)
            )
            available = balance.balance - upcoming_total

            result.append(
                {
                    "account": account,
                    "currency": currency,
                    "balance": money(balance.balance),
                    "upcoming_payments_total": money(upcoming_total),
                    "available": money(available),
                    "requested_amount": money(params.amount),
                    "sufficient": available >= params.amount,
                    "shortfall": money(max(Decimal(0), params.amount - available)),
                }
            )

        return {
            "requested_amount": money(params.amount),
            "currency": params.currency,
            "include_upcoming": params.include_upcoming,
            "horizon_days": params.horizon_days,
            "accounts": result,
        }

    def _explain_document(self, params: ExplainDocumentArgs) -> dict[str, Any]:
        views = fetch_document_views(self._bank_client, params.client_id)
        view = next((item for item in views if item.id == params.document_id), None)
        if view is None:
            return {
                "found": False,
                "message": (
                    f"Документ {params.document_id} не найден у клиента "
                    f"{params.client_id}."
                ),
            }

        required = {
            ATTR_CUSTOMER_ACCOUNT: "счёт плательщика",
            ATTR_COUNTERPARTY: "наименование контрагента",
            ATTR_COUNTERPARTY_ACCOUNT: "счёт контрагента",
            ATTR_AMOUNT: "сумма",
        }
        filled: dict[str, str] = {}
        missing: list[dict[str, str]] = []
        for attribute, title in required.items():
            value = view.attributes.get(attribute)
            if value:
                filled[attribute] = value
            else:
                missing.append({"attribute": attribute, "title": title})

        status_allows_signing = view.status_id in {17010, 17015}
        ready_to_sign = not missing and status_allows_signing
        if missing:
            hint = (
                "Заполни отсутствующие реквизиты через update_document, "
                "затем снова проверь документ."
            )
        elif not status_allows_signing:
            hint = (
                f"Реквизиты заполнены, но статус «{view.status_name}» "
                f"({view.status_id}) не позволяет подписывать. Сохрани документ "
                "через update_document, чтобы он перешёл в «Готов к подписанию»."
            )
        else:
            hint = (
                "Все обязательные реквизиты заполнены. Покажи реквизиты "
                "пользователю и запроси подтверждение перед sign_document."
            )

        return {
            "found": True,
            "document": document_payload(view),
            "required_filled": filled,
            "required_missing": missing,
            "status_allows_signing": status_allows_signing,
            "ready_to_sign": ready_to_sign,
            "hint": hint,
        }

    def _prepare_payment(self, params: PreparePaymentArgs) -> dict[str, Any]:
        client = self._bank_client.get_client(params.client_id)
        customer_account = params.customer_account
        if customer_account is None:
            if not client.accounts:
                return {
                    "status": "error",
                    "message": "У клиента нет счетов для списания.",
                }
            customer_account = client.accounts[0]

        candidate: Counterparty | None = None
        if params.counterparty_account is None or params.counterparty_unp is None:
            try:
                if params.counterparty.isdigit():
                    candidates = self._bank_client.get_counterparties(
                        params.client_id, unp=params.counterparty
                    )
                else:
                    candidates = self._bank_client.get_counterparties(
                        params.client_id, name=params.counterparty
                    )
            except BankApiException:
                candidates = []

            if len(candidates) > 1:
                if params.counterparty_account is None:
                    return {
                        "status": "ambiguous",
                        "message": (
                            "Найдено несколько контрагентов. Уточните, пожалуйста, "
                            "нужного, или передайте его счёт и УНП."
                        ),
                        "candidates": [
                            item.model_dump(mode="json") for item in candidates[:10]
                        ],
                    }
            elif len(candidates) == 1:
                candidate = candidates[0]

        counterparty_name = (
            params.counterparty if candidate is None else candidate.name
        )
        counterparty_unp = params.counterparty_unp or (
            candidate.unp if candidate is not None else None
        )
        counterparty_account = params.counterparty_account or (
            candidate.account if candidate is not None else None
        )
        counterparty_bank_bic = params.counterparty_bank_bic or (
            candidate.bic if candidate is not None else None
        )
        counterparty_bank_name = params.counterparty_bank_name or (
            candidate.bank if candidate is not None else None
        )
        counterparty_country = params.counterparty_bank_country_code or "BY"

        if counterparty_account is None:
            return {
                "status": "not_found",
                "message": (
                    "Не удалось определить счёт контрагента. Передайте "
                    "counterparty_account или уточните контрагента."
                ),
            }

        created = self._bank_client.create_document(
            params.client_id,
            customer_creator_id=params.client_id,
            idempotency_key=params.idempotency_key,
        )

        attributes = [
            DocumentAttribute(enum_name=ATTR_CUSTOMER_ACCOUNT, value=customer_account),
            DocumentAttribute(enum_name=ATTR_CURRENCY, value=params.currency),
            DocumentAttribute(enum_name=ATTR_COUNTERPARTY, value=counterparty_name),
            DocumentAttribute(
                enum_name=ATTR_COUNTERPARTY_ACCOUNT, value=counterparty_account
            ),
            DocumentAttribute(
                enum_name=ATTR_AMOUNT, value=f"{params.amount:.2f}"
            ),
            DocumentAttribute(
                enum_name=ATTR_DOC_DATE,
                value=(params.doc_date or date.today()).strftime("%d.%m.%Y"),
            ),
            DocumentAttribute(enum_name=ATTR_PURPOSE, value=params.payment_purpose),
        ]

        optional = {
            ATTR_COUNTERPARTY_UNP: counterparty_unp,
            ATTR_COUNTERPARTY_BIC: counterparty_bank_bic,
            ATTR_COUNTERPARTY_BANK_NAME: counterparty_bank_name,
            ATTR_COUNTERPARTY_COUNTRY: counterparty_country,
            "PAYMENT_TYPE": params.payment_type,
            "PAYMENT_URGENCY": params.payment_urgency,
            "CHARGES_TYPE": params.charges_type,
        }
        for name, value in optional.items():
            if value:
                attributes.append(DocumentAttribute(enum_name=name, value=value))

        document = self._bank_client.update_document(
            params.client_id,
            created.id,
            attributes=attributes,
            is_favorite=params.is_favorite,
        )
        view = to_view(document)

        return {
            "status": "draft_prepared",
            "document": document_payload(view),
            "attributes": {
                attribute.enum_name: attribute.value
                for attribute in document.attributes
            },
            "requires_confirmation": True,
            "next_step": (
                "Покажи пользователю полные реквизиты и запроси явное "
                "подтверждение. Только после подтверждения вызывай sign_document."
            ),
        }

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
