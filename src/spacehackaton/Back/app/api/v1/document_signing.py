import base64
import binascii
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.v1.document_mapper import document_to_response
from app.core.config import validate_token
from app.db.database import get_db
from app.db.tables import Payment, PaymentStatus
from app.repositories.company import CompanyRepository
from app.repositories.payment import PaymentRepository
from app.schemas.document import DocumentResponse, DocumentSignRequest

router = APIRouter(prefix="/clients", tags=["documents"])

security = HTTPBearer()

ACCEPTED_STATUS_ID = 17020
READY_STATUS_ID = 17010
SECOND_SIGNATURE_STATUS_ID = 17015
SIGNABLE_STATUS_IDS = {READY_STATUS_ID, SECOND_SIGNATURE_STATUS_ID}

ALLOWED_SIGN_TYPES = {"GOS_ECP", "OTP_SMS", "MOBILE_ECP"}
CERTIFICATE_SIGN_TYPES = {"GOS_ECP", "MOBILE_ECP"}


def _validate_signature(value: str) -> None:
    compact = "".join(value.split())

    # Documentation examples may end with an ellipsis.
    compact = compact.rstrip(".")

    if not compact:
        raise HTTPException(
            status_code=400,
            detail="Неверный формат Base64 в поле signature",
        )

    padded = compact + "=" * (-len(compact) % 4)

    try:
        decoded = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(
            status_code=400,
            detail="Неверный формат Base64 в поле signature",
        )

    if not decoded:
        raise HTTPException(
            status_code=400,
            detail="Неверный формат Base64 в поле signature",
        )


def _is_ready(payment: Payment) -> bool:
    return (
        payment.customer_account is not None
        and payment.counterparty is not None
        and payment.counterparty_account is not None
        and payment.amount is not None
    )


def _build_doc_reference(payment_id: int) -> str:
    return f"IFT{payment_id:013d}"


def _debit_customer_account(payment: Payment) -> None:
    """Withdraw the document amount from the sender's account.

    Only the customer (sender) account is touched; the counterparty account
    is intentionally left unchanged.
    """
    account = payment.customer_account

    if account is None or payment.amount is None:
        return

    amount = Decimal(payment.amount)
    balance = (
        account.balance
        if account.balance is not None
        else Decimal("0.00")
    )

    account.balance = balance - amount


def _get_accepted_status(db: Session) -> PaymentStatus:
    status = db.get(PaymentStatus, ACCEPTED_STATUS_ID)

    if status is None:
        status = PaymentStatus(
            id=ACCEPTED_STATUS_ID,
            name="Принят банком",
            business_description=(
                "Документ прошел первичную проверку (ЭЦП, реквизиты) "
                "и поставлен в очередь на исполнение."
            ),
            icon_name="InProgress",
            status_color="#2B7DE9",
        )
        db.add(status)
        db.flush()

        return status

    if status.icon_name != "InProgress":
        status.icon_name = "InProgress"

    if status.status_color != "#2B7DE9":
        status.status_color = "#2B7DE9"

    return status


@router.post(
    "/{client_id}/documents/{document_id}/sign",
    response_model=DocumentResponse,
    summary="Подписание и отправка документа",
)
def sign_client_document(
    client_id: str,
    document_id: str,
    payload: DocumentSignRequest,
    response: Response,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: str = Header(alias="X-Request-ID"),
    idempotency_key: str = Header(alias="X-Idempotency-Key"),
) -> DocumentResponse:
    if not validate_token(credentials.credentials):
        raise HTTPException(
            status_code=401,
            detail="Bad token",
        )
    response.headers["X-Request-ID"] = x_request_id

    try:
        parsed_client_id = int(client_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Нарушен формат параметра id: ожидается целое число",
        )

    try:
        parsed_document_id = int(document_id)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=(
                "Нарушен формат параметра documentId: ожидается целое число"
            ),
        )

    company = CompanyRepository(db).get_by_id(parsed_client_id)

    if company is None:
        raise HTTPException(
            status_code=404,
            detail=f"Клиент с id={parsed_client_id} не найден",
        )

    payment = PaymentRepository(db).get_by_id(parsed_document_id)

    if payment is None or payment.company_id != parsed_client_id:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Документ с id={parsed_document_id} не найден у клиента "
                f"{parsed_client_id}"
            ),
        )

    if payment.status_id not in SIGNABLE_STATUS_IDS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Подписание невозможно: документ id={payment.id} "
                f"находится в статусе '{payment.status.name}' "
                f"({payment.status.id})"
            ),
        )

    if not _is_ready(payment):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Подписание невозможно: документ id={payment.id} "
                "заполнен не полностью"
            ),
        )

    if payload.signType not in ALLOWED_SIGN_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимое значение signType: {payload.signType}",
        )

    certificate_serial = (payload.certificateSerial or "").strip()

    if (
        payload.signType in CERTIFICATE_SIGN_TYPES
        and not certificate_serial
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "Для signType="
                f"{payload.signType} обязателен certificateSerial"
            ),
        )

    if payload.signType in CERTIFICATE_SIGN_TYPES:
        _validate_signature(payload.signature)
    elif not payload.signature.strip():
        raise HTTPException(
            status_code=400,
            detail="Поле signature не может быть пустым",
        )

    _debit_customer_account(payment)

    payment.date_received = datetime.now(timezone.utc).replace(tzinfo=None)

    if payment.doc_reference is None:
        payment.doc_reference = _build_doc_reference(payment.id)

    if payload.postClientSignerId is not None:
        payment.post_client_creator_id = payload.postClientSignerId

    payment.status = _get_accepted_status(db)

    db.commit()

    return document_to_response(payment, company)
