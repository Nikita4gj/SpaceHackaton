"""Pydantic-схемы аргументов инструментов BankTools."""

from __future__ import annotations

from datetime import date
from datetime import date as _Date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from spacehackaton.client import DocType, ServiceType, SignType

CURRENCY_ALPHA_TO_ISO = {
    "BYN": "933",
    "RUB": "643",
    "RUR": "643",
    "USD": "840",
    "EUR": "978",
}


def _reject_bool_or_float(value: Any) -> Any:
    if isinstance(value, (bool, float)):
        raise ValueError("ожидается целое число")
    return value


def _parse_decimal_input(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("ожидается десятичное число или строка с числом")
    if isinstance(value, float):
        return str(value)
    return value


def _normalize_currency(value: Any) -> Any:
    if isinstance(value, str):
        cleaned = value.strip().upper()
        if cleaned in CURRENCY_ALPHA_TO_ISO:
            return CURRENCY_ALPHA_TO_ISO[cleaned]
        return cleaned
    return value


# ВАЖНО: Field(...) идёт ДО BeforeValidator, чтобы Pydantic генерировал
# стандартные JSON Schema ключевые слова (exclusiveMinimum, minimum, maximum).
ToolPositiveInt = Annotated[int, Field(gt=0), BeforeValidator(_reject_bool_or_float)]
ToolNonNegativeInt = Annotated[int, Field(ge=0), BeforeValidator(_reject_bool_or_float)]
ToolDocumentsLimit = Annotated[
    int, Field(ge=1, le=100), BeforeValidator(_reject_bool_or_float)
]
ToolNonBlankStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
ToolNonNegativeDecimal = Annotated[
    Decimal, Field(ge=0), BeforeValidator(_parse_decimal_input)
]
ToolPositiveDecimal = Annotated[
    Decimal, Field(gt=0), BeforeValidator(_parse_decimal_input)
]
ToolTopN = Annotated[int, Field(ge=1, le=50), BeforeValidator(_reject_bool_or_float)]
ToolHorizonDays = Annotated[
    int, Field(ge=1, le=365), BeforeValidator(_reject_bool_or_float)
]
ToolHistoryDays = Annotated[
    int, Field(ge=7, le=365), BeforeValidator(_reject_bool_or_float)
]


class _ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _ClientArgs(_ToolArgs):
    client_id: ToolPositiveInt = Field(
        description="Уникальный числовой идентификатор клиента банка (например, 2000000020)."
    )


class _DateRangeMixin(BaseModel):
    date_from: date | None = Field(
        default=None, description="Начало периода в формате YYYY-MM-DD."
    )
    date_to: date | None = Field(
        default=None, description="Конец периода в формате YYYY-MM-DD."
    )

    @model_validator(mode="after")
    def _check_date_range(self) -> "_DateRangeMixin":
        if (
            self.date_from is not None
            and self.date_to is not None
            and self.date_from > self.date_to
        ):
            raise ValueError("date_from не может быть позже date_to")
        return self


class GetClientArgs(_ClientArgs):
    pass


class FindCounterpartyArgs(_ClientArgs):
    query: ToolNonBlankStr | None = Field(
        default=None,
        description=(
            "Название, часть названия или УНП (или его фрагмент) контрагента. "
            "Не указывай, чтобы получить весь справочник."
        ),
    )

    @field_validator("query", mode="before")
    @classmethod
    def _blank_query_means_all(cls, value: Any) -> Any:
        # Модель на просьбу «весь список» присылает "" или " " — это не ошибка, а «без фильтра».
        if isinstance(value, str) and not value.strip():
            return None
        return value


class GetBalanceArgs(_ToolArgs):
    account_number: ToolNonBlankStr = Field(
        description="Номер счёта в формате IBAN, например BY02BPSB30121962750139330010."
    )


class GetExchangeRateArgs(_ToolArgs):
    # Единственный инструмент, который ходит во внешнюю сеть (api.nbrb.by), поэтому оба
    # параметра закрыты типами: валюта из списка и календарная дата. Свободный текст —
    # а с ним и данные клиента после промпт-инъекции — в запрос не попадёт.
    currency: Literal["USD", "EUR", "RUB"] = Field(
        description="Код валюты: USD, EUR или RUB."
    )
    date: _Date | None = Field(
        default=None,
        description="Дата YYYY-MM-DD. Не указывай для курса на сегодня.",
    )


class GetDocumentsArgs(_ClientArgs, _DateRangeMixin):
    doc_type: DocType | None = Field(default=None, description="Тип документа.")
    status_id: ToolPositiveInt | None = Field(
        default=None,
        description="Идентификатор статуса документа.",
    )
    is_favorite: bool | None = Field(
        default=None, description="Вернуть только избранные документы."
    )
    limit: ToolDocumentsLimit | None = Field(
        default=None,
        description="Сколько документов вернуть (от 1 до 100).",
    )
    offset: ToolNonNegativeInt | None = Field(
        default=None, description="Смещение от начала списка."
    )


class CreateDocumentArgs(_ClientArgs):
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
        description="Системное имя реквизита документа (enumName)."
    )
    value: str | None = Field(
        default=None,
        description="Значение реквизита. null или пустая строка очищают реквизит.",
    )


class UpdateDocumentArgs(_ClientArgs):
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


class SignDocumentArgs(_ClientArgs):
    document_id: ToolPositiveInt = Field(description="Идентификатор документа.")
    signer_id: ToolPositiveInt | None = Field(
        default=None, description="ID подписанта. Если не указан, используется client_id."
    )
    sign_type: SignType = Field(
        description="Способ подписи. Для подтверждения по SMS используй OTP_SMS."
    )
    signature: ToolNonBlankStr = Field(
        description="Код SMS (для OTP_SMS) или Base64 ЭЦП. Никогда не выдумывай."
    )
    certificate_serial: ToolNonBlankStr | None = Field(
        default=None,
        description="Серийный номер сертификата; обязателен для GOS_ECP и MOBILE_ECP.",
    )
    post_client_signer_id: ToolPositiveInt | None = Field(
        default=None,
        description="ID дополнительного подписанта после клиента.",
    )
    idempotency_key: ToolNonBlankStr | None = Field(
        default=None,
        description="UUID идемпотентности для безопасного повтора при сбое сети.",
    )

    @model_validator(mode="after")
    def _check_certificate_serial(self) -> "SignDocumentArgs":
        if (
            self.sign_type in (SignType.GOS_ECP, SignType.MOBILE_ECP)
            and self.certificate_serial is None
        ):
            raise ValueError("certificate_serial обязателен для GOS_ECP и MOBILE_ECP")
        return self


class SearchDocumentsArgs(_ClientArgs, _DateRangeMixin):
    counterparty: ToolNonBlankStr | None = Field(
        default=None, description="Часть названия или УНП контрагента."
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
    status: ToolNonBlankStr | None = Field(
        default=None,
        description=(
            "Название статуса или его числовой ID. Без статуса ищутся только проведённые "
            "и принятые платежи; черновики — статусом «Готов к подписанию»."
        ),
    )
    currency: ToolNonBlankStr | None = Field(
        default=None, description="Код валюты (BYN или 933)."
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
        default=20, description="Сколько документов вернуть (от 1 до 50)."
    )

    @model_validator(mode="after")
    def _check_amount_range(self) -> "SearchDocumentsArgs":
        if (
            self.amount_min is not None
            and self.amount_max is not None
            and self.amount_min > self.amount_max
        ):
            raise ValueError("amount_min не может быть больше amount_max")
        return self


class DocumentsSummaryArgs(_ClientArgs, _DateRangeMixin):
    group_by: Literal["counterparty", "month", "status", "currency", "none"] = Field(
        default="counterparty",
        description="Как сгруппировать итоги: counterparty, month, status, currency или none.",
    )
    top_n: ToolTopN = Field(
        default=10, description="Сколько групп вернуть (от 1 до 50)."
    )


class ForecastCashflowArgs(_ClientArgs):
    account_number: ToolNonBlankStr | None = Field(
        default=None, description="IBAN конкретного счёта или все счета клиента."
    )
    horizon_days: ToolHorizonDays = Field(
        default=30, description="Горизонт прогноза в днях (1..365)."
    )
    history_days: ToolHistoryDays = Field(
        default=90, description="Окно истории для среднего расхода (7..365 дней)."
    )


class FindAnomaliesArgs(_ClientArgs):
    history_days: ToolHistoryDays = Field(
        default=180, description="Окно истории для анализа (7..365 дней)."
    )
    z_threshold: Annotated[
        float, Field(ge=1.0, le=10.0), BeforeValidator(_reject_bool_or_float)
    ] = Field(
        default=2.0,
        description="Порог z-score (leave-one-out).",
    )
    min_history: Annotated[
        int, Field(ge=2, le=50), BeforeValidator(_reject_bool_or_float)
    ] = Field(
        default=3,
        description="Минимум платежей контрагенту для статистики.",
    )
    limit: ToolTopN = Field(
        default=20, description="Сколько аномалий вернуть (1..50)."
    )


class ComparePeriodsArgs(_ClientArgs):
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


class CounterpartyProfileArgs(_ClientArgs):
    counterparty: ToolNonBlankStr = Field(
        description="Название, часть названия или УНП контрагента."
    )
    history_days: ToolHistoryDays = Field(
        default=365, description="Окно истории в днях (7..365)."
    )


class CheckFundsArgs(_ClientArgs):
    amount: ToolPositiveDecimal = Field(
        description="Сумма будущего платежа, которую нужно проверить."
    )
    account_number: ToolNonBlankStr | None = Field(
        default=None, description="IBAN счёта или все счета клиента."
    )
    currency: ToolNonBlankStr | None = Field(
        default=None, description="Код валюты (BYN или 933)."
    )
    horizon_days: ToolHorizonDays = Field(
        default=30, description="Горизонт учёта ближайших списаний в днях."
    )
    include_upcoming: bool = Field(
        default=True,
        description="Учитывать ли будущие списания в горизонте.",
    )


class ExplainDocumentArgs(_ClientArgs):
    document_id: ToolPositiveInt = Field(description="Идентификатор документа.")


class PreparePaymentArgs(_ClientArgs):
    amount: ToolPositiveDecimal = Field(
        description="Сумма платежа с точностью до 2 знаков после запятой."
    )
    counterparty: ToolNonBlankStr = Field(
        description="Название или УНП контрагента; если однозначно — реквизиты подставятся из справочника."
    )
    payment_purpose: ToolNonBlankStr = Field(description="Назначение платежа.")
    customer_account: ToolNonBlankStr | None = Field(
        default=None, description="IBAN плательщика; по умолчанию первый счёт клиента."
    )
    counterparty_account: ToolNonBlankStr | None = Field(
        default=None, description="IBAN контрагента (если не в справочнике)."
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
        default=None, description="Код страны банка контрагента (по умолчанию из IBAN)."
    )
    currency: Annotated[
        str,
        Field(pattern=r"^\d{3}$", description="Цифровой код валюты ISO 4217 (например, 933 для BYN)."),
        BeforeValidator(_normalize_currency),
    ] = "933"
    doc_date: date | None = Field(
        default=None, description="Дата документа YYYY-MM-DD (по умолчанию сегодня)."
    )

    @model_validator(mode="after")
    def _check_amount_precision(self) -> "PreparePaymentArgs":
        exp = self.amount.as_tuple().exponent
        if isinstance(exp, int) and exp < -2:
            raise ValueError("сумма не должна содержать больше 2 знаков после запятой")
        return self
