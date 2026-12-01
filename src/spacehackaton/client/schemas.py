"""Модели данных банковского API.

Схемы повторяют документацию из ``~/Documents/Хакатон``: обязательность полей
взята из таблиц, имена — из примеров ответов.
"""

from decimal import Decimal
from enum import StrEnum

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    """Базовая модель: принимает и camelCase из API, и snake_case из Python."""

    model_config = ConfigDict(populate_by_name=True)


# --- Клиенты ---------------------------------------------------------------


class BranchInfo(ApiModel):
    id: int
    bic: str = Field(min_length=8, max_length=8)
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
    branch: BranchInfo
    unp: str
    type: ClientTypeInfo
    law_address: LawAddress = Field(alias="lawAddress")
    contacts: Contacts | None = None
    accounts: list[str]


# --- Контрагенты -----------------------------------------------------------


class Counterparty(ApiModel):
    counterparty_id: str
    name: str
    unp: str
    account: str
    bank: str
    bic: str


# --- Баланс ----------------------------------------------------------------


class Currency(ApiModel):
    code: str
    alpha_code: str = Field(alias="alphaCode")


class AccountBalance(ApiModel):
    account_number: str = Field(alias="accountNumber")
    client_id: int = Field(alias="clientId")
    currency: Currency
    # decimal, а не float: деньги в строке с двумя знаками после точки.
    balance: Decimal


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
    enum_name: str = Field(alias="enumName")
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
    customer_creator_id: int = Field(alias="customerCreatorId")
    post_client_creator_id: int | None = Field(default=None, alias="postClientCreatorId")
    service_type: ServiceType = Field(alias="serviceType")
    is_favorite: bool = Field(alias="isFavorite")


class CreatedDocument(ApiModel):
    id: int


# --- Тела запросов ---------------------------------------------------------


class CreateDocumentRequest(ApiModel):
    doc_type: DocType = Field(alias="docType")
    service_type: ServiceType = Field(alias="serviceType")
    customer_creator_id: int = Field(alias="customerCreatorId")


class UpdateDocumentRequest(ApiModel):
    attributes: list[DocumentAttribute]
    is_favorite: bool | None = Field(default=None, alias="isFavorite")


class SignDocumentRequest(ApiModel):
    signer_id: int = Field(alias="signerId")
    post_client_signer_id: int | None = Field(default=None, alias="postClientSignerId")
    sign_type: SignType = Field(alias="signType")
    signature: str
    certificate_serial: str | None = Field(default=None, alias="certificateSerial")


# --- Ошибки ----------------------------------------------------------------


class BankApiError(ApiModel):
    timestamp: str | None = None
    status: int
    error: str
    message: str
    path: str | None = None
    request_id: str | None = Field(default=None, alias="requestId")
