from pydantic import BaseModel, ConfigDict, Field


class BranchOut(BaseModel):
    id: int
    bic: str
    nameBic: str


class CompanyTypeOut(BaseModel):
    id: int
    nameShort: str
    description: str


class AddressOut(BaseModel):
    address: str
    country: str
    region: str | None = None
    zip: str | None = None


class ContactsOut(BaseModel):
    chiefName: str | None = None
    chiefPhone: str | None = None


class ClientResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: int = Field(alias="Id")
    name: str
    branch: BranchOut | None = None
    unp: str
    type: CompanyTypeOut | None = None
    lawAddress: AddressOut
    contacts: ContactsOut | None = None
    accounts: list[str]
