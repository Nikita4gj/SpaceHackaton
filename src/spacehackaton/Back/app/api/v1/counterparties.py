from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import validate_token
from app.db.database import get_db
from app.db.tables import Counterparty
from app.repositories.company import CompanyRepository
from app.repositories.counterparty import CounterpartyRepository
from app.schemas.counterparty import CounterpartyResponse

router = APIRouter(prefix="/clients", tags=["counterparties"])

security = HTTPBearer()

# Mock counterparty identifiers are encoded relative to this UNP base:
# 200000101 -> CP-001, 200000107 -> CP-007, ...
COUNTERPARTY_CODE_BASE = 200_000_100


def _counterparty_code(counterparty: Counterparty) -> str:
    unp = counterparty.identification_number

    if unp is not None and unp.isdigit():
        sequence = int(unp) - COUNTERPARTY_CODE_BASE

        if sequence > 0:
            return f"CP-{sequence:03d}"

    return f"CP-{counterparty.id:03d}"


@router.get(
    "/{client_id}/counterparties",
    response_model=list[CounterpartyResponse],
    summary="Справочник контрагентов клиента банка",
)
def get_client_counterparties(
    client_id: str,
    unp: str | None = Query(default=None),
    name: str | None = Query(default=None),
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: UUID = Header(alias="X-Request-ID"),
) -> list[CounterpartyResponse]:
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

    if CompanyRepository(db).get_by_id(parsed_id) is None:
        raise HTTPException(
            status_code=404,
            detail=f"Клиент с id={parsed_id} не найден",
        )

    rows = CounterpartyRepository(db).get_for_company(
        company_id=parsed_id,
        unp=unp,
        name=name,
    )

    return [
        CounterpartyResponse(
            counterparty_id=_counterparty_code(counterparty),
            name=counterparty.name,
            unp=counterparty.identification_number,
            account=account.account_number,
            bank=counterparty.bank_name,
            bic=counterparty.bank_bic,
        )
        for counterparty, account in rows
    ]
