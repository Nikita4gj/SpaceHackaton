from pydantic import BaseModel


class DocumentAttribute(BaseModel):
    enumName: str
    value: str | None = None


class DocumentStatus(BaseModel):
    id: int
    name: str
    businessDescription: str | None = None
    iconName: str | None = None
    statusColor: str | None = None


class DocumentResponse(BaseModel):
    id: int
    attributes: list[DocumentAttribute]
    docType: str
    status: DocumentStatus
    customerCreatorId: int | None = None
    postClientCreatorId: int | None = None
    serviceType: str | None = None
    isFavorite: bool


class DocumentCreateRequest(BaseModel):
    docType: str
    serviceType: str
    customerCreatorId: int


class DocumentCreatedResponse(BaseModel):
    id: int


class DocumentAttributeUpdate(BaseModel):
    enumName: str
    value: str | None


class DocumentUpdateRequest(BaseModel):
    isFavorite: bool | None = None
    attributes: list[DocumentAttributeUpdate]


class DocumentSignRequest(BaseModel):
    signerId: int
    postClientSignerId: int | None = None
    signType: str
    signature: str
    certificateSerial: str | None = None
