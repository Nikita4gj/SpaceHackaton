from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.v1.document_mapper import document_to_response
from app.core.config import validate_token
from app.db.database import get_db
from app.repositories.company import CompanyRepository
from app.repositories.payment import PaymentRepository
from app.schemas.document import DocumentResponse

router = APIRouter(prefix="/clients", tags=["documents"])

security = HTTPBearer()


def _parse_date(value: str, parameter: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Нарушен формат параметра {parameter}: "
                "ожидается дата YYYY-MM-DD"
            ),
        )


@router.get(
    "/{client_id}/documents",
    response_model=list[DocumentResponse],
    summary="Документы клиента банка",
)
def get_client_documents(
    client_id: str,
    doc_type: str | None = Query(default=None, alias="docType"),
    status_id: str | None = Query(default=None, alias="statusId"),
    date_from: str | None = Query(default=None, alias="dateFrom"),
    date_to: str | None = Query(default=None, alias="dateTo"),
    is_favorite: bool | None = Query(default=None, alias="isFavorite"),
    limit: int = Query(default=20),
    offset: int = Query(default=0),
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: UUID = Header(alias="X-Request-ID"),
) -> list[DocumentResponse]:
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

    if limit < 1 or limit > 100:
        raise HTTPException(
            status_code=400,
            detail="Параметр limit должен быть от 1 до 100",
        )

    if offset < 0:
        raise HTTPException(
            status_code=400,
            detail="Параметр offset не может быть отрицательным",
        )

    parsed_status_id: int | None = None

    if status_id not in (None, ""):
        try:
            parsed_status_id = int(status_id)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Нарушен формат параметра statusId: "
                    "ожидается целое число"
                ),
            )

    parsed_date_from = (
        _parse_date(date_from, "dateFrom")
        if date_from not in (None, "")
        else None
    )
    parsed_date_to = (
        _parse_date(date_to, "dateTo")
        if date_to not in (None, "")
        else None
    )

    if (
        parsed_date_from is not None
        and parsed_date_to is not None
        and parsed_date_from > parsed_date_to
    ):
        raise HTTPException(
            status_code=400,
            detail="Параметр dateFrom не может быть больше dateTo",
        )

    company = CompanyRepository(db).get_by_id(parsed_id)

    if company is None:
        raise HTTPException(
            status_code=404,
            detail=f"Клиент с id={parsed_id} не найден",
        )

    payments = PaymentRepository(db).get_for_company(
        company_id=parsed_id,
        doc_type=doc_type if doc_type not in (None, "") else None,
        status_id=parsed_status_id,
        date_from=parsed_date_from,
        date_to=parsed_date_to,
        is_favorite=is_favorite,
        limit=limit,
        offset=offset,
    )

    return [document_to_response(payment, company) for payment in payments]
