"""Модели данных банковского API.

Схемы повторяют документацию из ``~/Documents/Хакатон``: обязательность полей
взята из таблиц, имена — из примеров ответов.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import (
    AfterValidator,
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    TypeAdapter,
    field_validator,
    model_validator,
)


def _require_non_blank(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("строка не должна быть пустой")
    return stripped


PositiveStrictInt = Annotated[int, Strict(), Field(gt=0)]
NonNegativeStrictInt = Annotated[int, Strict(), Field(ge=0)]
StrictBool = Annotated[bool, Strict()]
NonBlankStr = Annotated[str, Strict(), AfterValidator(_require_non_blank)]


class ApiModel(BaseModel):
    """Базовая модель: принимает и camelCase из API, и snake_case из Python."""

    model_config = ConfigDict(populate_by_name=True)


# --- Клиенты ---------------------------------------------------------------


class BranchInfo(ApiModel):
    id: int
    bic: str = Field(min_length=8, max_length=11)
    name_bic: str = Field(alias="nameBic")


class ClientTypeInfo(ApiModel):
    id: int
    name_short: str = Field(alias="nameShort")
    description: str


class LawAddress(ApiModel):
    address: str
    country: str
    region: str | None = None
    zip: str | None = None


class Contacts(ApiModel):
    chief_name: str | None = Field(default=None, alias="chiefName")
    chief_phone: str | None = Field(default=None, alias="chiefPhone")


class ClientResponse(ApiModel):
    # В таблице спеки поле называется "Id", в примерах ответа и в фикстурах — "id".
    id: int = Field(validation_alias=AliasChoices("id", "Id"))
    name: str
    branch: BranchInfo | None = None
    unp: str
    type: ClientTypeInfo | None = None
    law_address: LawAddress = Field(alias="lawAddress")
    contacts: Contacts | None = None
    accounts: list[str]


# --- Контрагенты -----------------------------------------------------------


class Counterparty(ApiModel):
    counterparty_id: str
    name: str
    unp: str | None = None
    account: str
    bank: str | None = None
    bic: str | None = None


# --- Баланс ----------------------------------------------------------------


class Currency(ApiModel):
    code: str
    alpha_code: str = Field(alias="alphaCode")


class AccountBalance(ApiModel):
    account_number: str = Field(alias="accountNumber")
    client_id: int = Field(alias="clientId")
    currency: Currency
    # decimal, а не float: деньги в строке с двумя знаками после точки.
    balance: Decimal = Field(allow_inf_nan=False)


# --- Документы -------------------------------------------------------------


class DocType(StrEnum):
    PAYDOCBY = "PAYDOCBY"


class ServiceType(StrEnum):
    MOBILE_CLIENT = "MOBILE_CLIENT"
    INTERNET_CLIENT = "INTERNET_CLIENT"


class SignType(StrEnum):
    GOS_ECP = "GOS_ECP"
    MOBILE_ECP = "MOBILE_ECP"
    OTP_SMS = "OTP_SMS"


class DocumentAttribute(ApiModel):
    enum_name: NonBlankStr = Field(alias="enumName")
    # null и "" по спеке означают «очистить реквизит», поэтому None обязателен в модели.
    value: str | None


class DocumentStatus(ApiModel):
    id: int
    name: str
    business_description: str | None = Field(default=None, alias="businessDescription")
    icon_name: str | None = Field(default=None, alias="iconName")
    status_color: str | None = Field(default=None, alias="statusColor")


class Document(ApiModel):
    id: int
    doc_type: DocType = Field(alias="docType")
    attributes: list[DocumentAttribute]
    status: DocumentStatus
    customer_creator_id: int | None = Field(default=None, alias="customerCreatorId")
    post_client_creator_id: int | None = Field(default=None, alias="postClientCreatorId")
    service_type: ServiceType | None = Field(default=None, alias="serviceType")
    is_favorite: bool = Field(alias="isFavorite")


class CreatedDocument(ApiModel):
    id: int


COUNTERPARTIES_ADAPTER: TypeAdapter[list[Counterparty]] = TypeAdapter(list[Counterparty])
DOCUMENTS_ADAPTER: TypeAdapter[list[Document]] = TypeAdapter(list[Document])


# --- Тела запросов ---------------------------------------------------------


class CreateDocumentRequest(ApiModel):
    doc_type: DocType = Field(alias="docType")
    service_type: ServiceType = Field(alias="serviceType")
    customer_creator_id: PositiveStrictInt = Field(alias="customerCreatorId")


class DocumentsQuery(ApiModel):
    doc_type: DocType | None = Field(default=None, alias="docType")
    status_id: PositiveStrictInt | None = Field(default=None, alias="statusId")
    date_from: date | None = Field(default=None, alias="dateFrom")
    date_to: date | None = Field(default=None, alias="dateTo")
    is_favorite: StrictBool | None = Field(default=None, alias="isFavorite")
    limit: Annotated[int, Strict(), Field(ge=1, le=100)] | None = None
    offset: NonNegativeStrictInt | None = None

    @field_validator("date_from", "date_to", mode="before")
    @classmethod
    def _reject_datetime(cls, value: object) -> object:
        if isinstance(value, datetime):
            raise ValueError("ожидается date, а не datetime")
        return value

    @model_validator(mode="after")
    def _check_dates_order(self) -> "DocumentsQuery":
        if self.date_from is not None and self.date_to is not None and self.date_from > self.date_to:
            raise ValueError("date_from не может быть позже date_to")
        return self


class UpdateDocumentRequest(ApiModel):
    attributes: list[DocumentAttribute] = Field(min_length=1)
    is_favorite: StrictBool | None = Field(default=None, alias="isFavorite")

    @field_validator("attributes")
    @classmethod
    def _check_unique_attributes(cls, attributes: list[DocumentAttribute]) -> list[DocumentAttribute]:
        seen: set[str] = set()
        for attr in attributes:
            if attr.enum_name in seen:
                raise ValueError(f"дублирующийся enum_name: {attr.enum_name}")
            seen.add(attr.enum_name)
        return attributes


class SignDocumentRequest(ApiModel):
    signer_id: PositiveStrictInt = Field(alias="signerId")
    post_client_signer_id: PositiveStrictInt | None = Field(
        default=None, alias="postClientSignerId"
    )
    sign_type: SignType = Field(alias="signType")
    signature: NonBlankStr
    certificate_serial: NonBlankStr | None = Field(default=None, alias="certificateSerial")

    @model_validator(mode="after")
    def _check_certificate_serial(self) -> "SignDocumentRequest":
        if self.sign_type in (SignType.GOS_ECP, SignType.MOBILE_ECP) and self.certificate_serial is None:
            raise ValueError("certificate_serial обязателен для GOS_ECP и MOBILE_ECP")
        return self


# --- Ошибки ----------------------------------------------------------------


class BankApiError(ApiModel):
    timestamp: str | None = None
    status: int
    error: str
    message: str
    path: str | None = None
    request_id: str | None = Field(default=None, alias="requestId")
