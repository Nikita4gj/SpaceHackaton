"""Модели данных банковского API.

Схемы повторяют документацию из ``~/Documents/Хакатон``: обязательность полей
взята из таблиц, имена — из примеров ответов.
"""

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


# --- Ошибки ----------------------------------------------------------------


class BankApiError(ApiModel):
    timestamp: str | None = None
    status: int
    error: str
    message: str
    path: str | None = None
    request_id: str | None = Field(default=None, alias="requestId")
