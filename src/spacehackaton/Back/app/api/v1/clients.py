from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import validate_token
from app.db.database import get_db
from app.repositories.company import CompanyRepository
from app.schemas.client import (
    AddressOut,
    BranchOut,
    ClientResponse,
    CompanyTypeOut,
    ContactsOut,
)

router = APIRouter(prefix="/clients", tags=["clients"])

security = HTTPBearer()

@router.get(
    "/{client_id}",
    response_model=ClientResponse,
    summary="Регистрационные сведения о клиенте банка",
)
def get_client(
    client_id: str,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: UUID = Header(alias="X-Request-ID"),
) -> ClientResponse:

    if not validate_token(credentials.credentials):
        raise HTTPException(
            status_code=401,
            detail="Bad token",
        )

    try:
        parsed_id = int(client_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Нарушен формат параметра id: ожидается целое число",
        )

    company = CompanyRepository(db).get_by_id(parsed_id)

    if company is None:
        raise HTTPException(
            status_code=404,
            detail=f"Клиент с id={parsed_id} не найден",
        )

    if company.address is None:
        raise HTTPException(
            status_code=500,
            detail=f"У клиента с id={parsed_id} отсутствуют данные юридического адреса",
        )

    return ClientResponse(
        Id=company.id,
        name=company.name,
        branch=(
            BranchOut(
                id=company.branch.id,
                bic=company.branch.bic,
                nameBic=company.branch.name_bic,
            )
            if company.branch is not None
            else None
        ),
        unp=company.unp,
        type=(
            CompanyTypeOut(
                id=company.company_type.id,
                nameShort=company.company_type.name_short,
                description=company.company_type.description,
            )
            if company.company_type is not None
            else None
        ),
        lawAddress=AddressOut(
            address=company.address.address,
            country=company.address.country,
            region=company.address.region,
            zip=company.address.zip,
        ),
        contacts=(
            ContactsOut(
                chiefName=company.contact.chief_name,
                chiefPhone=company.contact.chief_phone,
            )
            if company.contact is not None
            else None
        ),
        accounts=[
            account.account_number
            for account in sorted(company.accounts, key=lambda item: item.id)
        ],
    )
