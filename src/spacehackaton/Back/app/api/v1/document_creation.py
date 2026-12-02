from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import validate_token
from app.db.database import get_db
from app.db.tables import Payment
from app.repositories.company import CompanyRepository
from app.schemas.document import DocumentCreateRequest, DocumentCreatedResponse

router = APIRouter(prefix="/clients", tags=["documents"])

security = HTTPBearer()

ALLOWED_DOC_TYPES = {"PAYDOCBY"}
ALLOWED_SERVICE_TYPES = {"MOBILE_CLIENT", "INTERNET_CLIENT"}

DRAFT_STATUS_ID = 17001

# Process-local idempotency store: key -> (request signature, document id).
# A distributed deployment should persist this in the database instead.
_idempotency_lock = Lock()
_idempotency_keys: dict[str, tuple[tuple[int, str, str, int], int]] = {}


def _next_payment_id(db: Session) -> int:
    statement = select(func.coalesce(func.max(Payment.id), 0) + 1)

    return db.scalar(statement)


def _create_draft(
    db: Session,
    company_id: int,
    payload: DocumentCreateRequest,
) -> int:
    for _ in range(5):
        payment = Payment(
            id=_next_payment_id(db),
            company_id=company_id,
            status_id=DRAFT_STATUS_ID,
            doc_type=payload.docType,
            service_type=payload.serviceType,
            customer_creator_id=payload.customerCreatorId,
            is_favorite=False,
        )
        db.add(payment)

        try:
            db.commit()
        except IntegrityError:
            print("Integrity error")
            db.rollback()
            continue

        return payment.id

    raise HTTPException(
        status_code=500,
        detail="Не удалось сгенерировать идентификатор документа",
    )


def _created_response(
    response: Response,
    company_id: int,
    document_id: int,
    request_id: UUID,
) -> DocumentCreatedResponse:
    response.headers["Location"] = (
        f"/api/v1/clients/{company_id}/documents/{document_id}"
    )
    response.headers["X-Request-ID"] = str(request_id)

    return DocumentCreatedResponse(id=document_id)


@router.post(
    "/{client_id}/documents",
    response_model=DocumentCreatedResponse,
    status_code=201,
    summary="Создание черновика платежного документа",
)
def create_client_document(
    client_id: str,
    payload: DocumentCreateRequest,
    response: Response,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: UUID = Header(alias="X-Request-ID"),
    idempotency_key: UUID = Header(alias="X-Idempotency-Key"),
) -> DocumentCreatedResponse:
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

    if payload.docType not in ALLOWED_DOC_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимое значение docType: {payload.docType}",
        )

    if payload.serviceType not in ALLOWED_SERVICE_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимое значение serviceType: {payload.serviceType}",
        )

    if CompanyRepository(db).get_by_id(parsed_id) is None:
        raise HTTPException(
            status_code=404,
            detail=f"Клиент с id={parsed_id} не найден",
        )

    signature = (
        parsed_id,
        payload.docType,
        payload.serviceType,
        payload.customerCreatorId,
    )
    key = str(idempotency_key)

    with _idempotency_lock:
        cached = _idempotency_keys.get(key)

        if cached is not None:
            cached_signature, document_id = cached

            if cached_signature != signature:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Конфликт X-Idempotency-Key: параметры запроса "
                        "отличаются от предыдущего"
                    ),
                )

            return _created_response(
                response, parsed_id, document_id, x_request_id
            )

        document_id = _create_draft(db, parsed_id, payload)
        _idempotency_keys[key] = (signature, document_id)

    return _created_response(response, parsed_id, document_id, x_request_id)
