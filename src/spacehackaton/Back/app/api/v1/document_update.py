from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.v1.document_mapper import document_to_response
from app.core.config import validate_token
from app.db.database import get_db
from app.db.tables import (
    Account,
    Counterparty,
    CounterpartyAccount,
    Payment,
    PaymentStatus,
)
from app.repositories.account import AccountRepository
from app.repositories.company import CompanyRepository
from app.repositories.counterparty import CounterpartyRepository
from app.repositories.counterparty_account import CounterpartyAccountRepository
from app.repositories.payment import PaymentRepository
from app.schemas.document import DocumentResponse, DocumentUpdateRequest

router = APIRouter(prefix="/clients", tags=["documents"])

security = HTTPBearer()

DRAFT_STATUS_ID = 17001
READY_STATUS_ID = 17010
EDITABLE_STATUS_IDS = {DRAFT_STATUS_ID, READY_STATUS_ID}

READ_ONLY_ATTRIBUTES = {
    "COMMON_COLUMNS_CUSTOMER_UNP",
    "COMMON_COLUMNS_DOC_REFERENCE",
    "COMMON_COLUMNS_DATE_RECEIVED",
    "COMMON_COLUMNS_DATE_EXECUTION",
}

SHORT_CODE_ATTRIBUTE_FIELDS = {
    "PAYMENT_TYPE": "payment_type",
    "PAYMENT_URGENCY": "payment_urgency",
    "CHARGES_TYPE": "charges_type",
}

TEXT_ATTRIBUTE_FIELDS = {
    "COMMON_COLUMNS_DOC_NUMBER": ("doc_number", 50),
    "PAYMENT_PURPOSE": ("payment_purpose", None),
}

COUNTERPARTY_ATTRIBUTE_FIELDS = {
    "COMMON_COLUMNS_CONTRAGENT": "name",
    "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": (
        "identification_number"
    ),
    "COMMON_COLUMNS_CONTRAGENT_BANK_BIC": "bank_bic",
    "CONTRAGENT_BANK_NAME": "bank_name",
    "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE": "bank_country_code",
}

COUNTERPARTY_FIELD_MAX_LENGTHS = {
    "name": 255,
    "identification_number": 20,
    "bank_bic": 11,
    "bank_name": 255,
    "bank_country_code": 3,
}

CUSTOMER_ACCOUNT_ATTRIBUTE = "COMMON_COLUMNS_CUSTOMER_ACCOUNT"
COUNTERPARTY_ACCOUNT_ATTRIBUTE = "COMMON_COLUMNS_CONTRAGENT_ACCOUNT"
DOC_DATE_ATTRIBUTE = "COMMON_COLUMNS_DOC_DATE"
AMOUNT_ATTRIBUTE = "COMMON_COLUMNS_AMOUNT"
CURRENCY_ATTRIBUTE = "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE"

EDITABLE_ATTRIBUTES = (
    set(SHORT_CODE_ATTRIBUTE_FIELDS)
    | set(TEXT_ATTRIBUTE_FIELDS)
    | set(COUNTERPARTY_ATTRIBUTE_FIELDS)
    | {
        CUSTOMER_ACCOUNT_ATTRIBUTE,
        COUNTERPARTY_ACCOUNT_ATTRIBUTE,
        DOC_DATE_ATTRIBUTE,
        AMOUNT_ATTRIBUTE,
        CURRENCY_ATTRIBUTE,
    }
)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None

    return value if value.strip() else None


def _collect_attributes(payload: DocumentUpdateRequest) -> dict[str, str | None]:
    values: dict[str, str | None] = {}

    for item in payload.attributes:
        if item.enumName in values:
            raise HTTPException(
                status_code=400,
                detail=f"Атрибут {item.enumName} передан более одного раза",
            )

        if item.enumName in READ_ONLY_ATTRIBUTES:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Атрибут {item.enumName} доступен только для чтения"
                ),
            )

        if item.enumName not in EDITABLE_ATTRIBUTES:
            raise HTTPException(
                status_code=400,
                detail=f"Неизвестный атрибут {item.enumName}",
            )

        values[item.enumName] = item.value

    return values


def _normalize_iban(value: str, attribute: str) -> str:
    normalized = "".join(value.split()).upper()

    # Mock data contains synthetically generated IBANs, so only the shape is
    # validated here; the mod-97 check digit is not enforced.
    if (
        len(normalized) != 28
        or not normalized.startswith("BY")
        or not normalized.isascii()
        or not normalized.isalnum()
    ):
        raise HTTPException(
            status_code=422,
            detail=f"Неверный ключ IBAN в атрибуте {attribute}",
        )

    return normalized


def _parse_doc_date(value: str) -> date:
    for date_format in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue

    raise HTTPException(
        status_code=422,
        detail=(
            "Нарушен формат атрибута "
            f"{DOC_DATE_ATTRIBUTE}: ожидается дата ДД.ММ.ГГГГ"
        ),
    )


def _parse_amount(value: str) -> Decimal:
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        raise HTTPException(
            status_code=422,
            detail=f"Нарушен формат атрибута {AMOUNT_ATTRIBUTE}",
        )

    if not amount.is_finite():
        raise HTTPException(
            status_code=422,
            detail=f"Нарушен формат атрибута {AMOUNT_ATTRIBUTE}",
        )

    if amount < 0:
        raise HTTPException(
            status_code=422,
            detail="Сумма документа не может быть отрицательной",
        )

    if amount >= Decimal("1e16"):
        raise HTTPException(
            status_code=422,
            detail=f"Слишком большое значение атрибута {AMOUNT_ATTRIBUTE}",
        )

    try:
        quantized = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise HTTPException(
            status_code=422,
            detail=f"Нарушен формат атрибута {AMOUNT_ATTRIBUTE}",
        )

    if quantized != amount:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Слишком много знаков после запятой в атрибуте "
                f"{AMOUNT_ATTRIBUTE}"
            ),
        )

    return quantized


def _parse_currency_code(value: str) -> str:
    if len(value) != 3 or not value.isdigit():
        raise HTTPException(
            status_code=422,
            detail=(
                "Нарушен формат атрибута "
                f"{CURRENCY_ATTRIBUTE}: ожидается трехзначный код"
            ),
        )

    return value


def _apply_scalar_attributes(
    payment: Payment, values: dict[str, str | None]
) -> None:
    for attribute, field in SHORT_CODE_ATTRIBUTE_FIELDS.items():
        if attribute not in values:
            continue

        value = _clean(values[attribute])

        if value is not None and len(value) > 10:
            raise HTTPException(
                status_code=422,
                detail=f"Слишком длинное значение атрибута {attribute}",
            )

        setattr(payment, field, value)

    for attribute, (field, max_length) in TEXT_ATTRIBUTE_FIELDS.items():
        if attribute not in values:
            continue

        value = _clean(values[attribute])

        if (
            value is not None
            and max_length is not None
            and len(value) > max_length
        ):
            raise HTTPException(
                status_code=422,
                detail=f"Слишком длинное значение атрибута {attribute}",
            )

        setattr(payment, field, value)

    if DOC_DATE_ATTRIBUTE in values:
        value = _clean(values[DOC_DATE_ATTRIBUTE])
        payment.doc_date = _parse_doc_date(value) if value is not None else None

    if CURRENCY_ATTRIBUTE in values:
        value = _clean(values[CURRENCY_ATTRIBUTE])
        payment.currency_code = (
            _parse_currency_code(value) if value is not None else None
        )

    if AMOUNT_ATTRIBUTE in values:
        value = _clean(values[AMOUNT_ATTRIBUTE])
        payment.amount = _parse_amount(value) if value is not None else None


def _apply_counterparty(
    db: Session, payment: Payment, values: dict[str, str | None]
) -> None:
    if not any(
        attribute in values for attribute in COUNTERPARTY_ATTRIBUTE_FIELDS
    ):
        return

    current = payment.counterparty
    desired: dict[str, str | None] = {}

    for attribute, field in COUNTERPARTY_ATTRIBUTE_FIELDS.items():
        if attribute in values:
            desired[field] = _clean(values[attribute])
        elif current is not None:
            desired[field] = getattr(current, field)
        else:
            desired[field] = None

    for attribute, field in COUNTERPARTY_ATTRIBUTE_FIELDS.items():
        value = desired[field]
        max_length = COUNTERPARTY_FIELD_MAX_LENGTHS[field]

        if value is not None and len(value) > max_length:
            raise HTTPException(
                status_code=422,
                detail=f"Слишком длинное значение атрибута {attribute}",
            )

    if desired["name"] is None:
        if current is not None:
            payment.counterparty = None
            payment.counterparty_account = None
            return

        raise HTTPException(
            status_code=422,
            detail=(
                "Не указано наименование контрагента "
                "(COMMON_COLUMNS_CONTRAGENT)"
            ),
        )

    repository = CounterpartyRepository(db)

    if current is not None:
        if all(
            getattr(current, field) == value
            for field, value in desired.items()
        ):
            return

        # Do not modify a counterparty that is shared with other documents:
        # clone it so edits stay scoped to the current document.
        if repository.count_payments(current.id) > 1:
            counterparty = Counterparty(**desired)
            db.add(counterparty)
            db.flush()
            payment.counterparty = counterparty
            return

        for field, value in desired.items():
            setattr(current, field, value)

        return

    # No counterparty is linked yet: reuse one with the same identification
    # number when possible, preserving fields that were not supplied.
    identification_number = desired["identification_number"]

    if identification_number is not None:
        existing = repository.get_by_identification_number(
            identification_number
        )

        if existing is not None:
            merged: dict[str, str | None] = {}

            for attribute, field in COUNTERPARTY_ATTRIBUTE_FIELDS.items():
                if attribute in values:
                    merged[field] = _clean(values[attribute])
                else:
                    merged[field] = getattr(existing, field)

            if all(
                getattr(existing, field) == value
                for field, value in merged.items()
            ):
                payment.counterparty = existing
                return

            desired = merged

    counterparty = Counterparty(**desired)
    db.add(counterparty)
    db.flush()
    payment.counterparty = counterparty


def _apply_counterparty_account(
    db: Session, payment: Payment, values: dict[str, str | None]
) -> None:
    if COUNTERPARTY_ACCOUNT_ATTRIBUTE not in values:
        return

    value = _clean(values[COUNTERPARTY_ACCOUNT_ATTRIBUTE])

    if value is None:
        payment.counterparty_account = None
        return

    account_number = _normalize_iban(value, COUNTERPARTY_ACCOUNT_ATTRIBUTE)
    existing = CounterpartyAccountRepository(db).get_by_account_number(
        account_number
    )

    if existing is not None:
        payment.counterparty_account = existing
        return

    if payment.counterparty is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "Для указания счета контрагента необходимо заполнить "
                "контрагента"
            ),
        )

    account = CounterpartyAccount(
        counterparty=payment.counterparty,
        account_number=account_number,
    )
    db.add(account)
    db.flush()
    payment.counterparty_account = account


def _apply_customer_account(
    db: Session, payment: Payment, values: dict[str, str | None]
) -> None:
    if CUSTOMER_ACCOUNT_ATTRIBUTE not in values:
        return

    value = _clean(values[CUSTOMER_ACCOUNT_ATTRIBUTE])

    if value is None:
        payment.customer_account = None
        return

    account_number = _normalize_iban(value, CUSTOMER_ACCOUNT_ATTRIBUTE)
    repository = AccountRepository(db)
    existing = repository.get_by_account_number(account_number)

    if existing is not None:
        if existing.company_id != payment.company_id:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Счет {account_number} не принадлежит клиенту "
                    f"{payment.company_id}"
                ),
            )

        payment.customer_account = existing
        return

    account = Account(
        company_id=payment.company_id,
        account_number=account_number,
    )
    db.add(account)
    db.flush()
    payment.customer_account = account


def _get_status(db: Session, status_id: int) -> PaymentStatus:
    status = db.get(PaymentStatus, status_id)

    if status is not None:
        return status

    if status_id != READY_STATUS_ID:
        raise HTTPException(
            status_code=500,
            detail=f"Статус документа {status_id} не найден",
        )

    status = PaymentStatus(
        id=READY_STATUS_ID,
        name="Готов к подписанию",
        business_description=None,
        icon_name="InProgress",
        status_color="#F5A623",
    )
    db.add(status)
    db.flush()

    return status


def _refresh_status(db: Session, payment: Payment) -> None:
    is_ready = (
        payment.customer_account is not None
        and payment.counterparty is not None
        and payment.counterparty_account is not None
        and payment.amount is not None
    )
    target_status_id = READY_STATUS_ID if is_ready else DRAFT_STATUS_ID

    if payment.status is None or payment.status.id != target_status_id:
        payment.status = _get_status(db, target_status_id)


@router.patch(
    "/{client_id}/documents/{document_id}",
    response_model=DocumentResponse,
    summary="Сохранение и обновление реквизитов документа",
)
def update_client_document(
    client_id: str,
    document_id: str,
    payload: DocumentUpdateRequest,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: UUID = Header(alias="X-Request-ID"),
) -> DocumentResponse:
    if not validate_token(credentials.credentials):
        raise HTTPException(
            status_code=401,
            detail="Bad token",
        )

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

    if payment.status_id not in EDITABLE_STATUS_IDS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Редактирование запрещено: документ id={payment.id} "
                f"находится в статусе '{payment.status.name}' "
                f"({payment.status.id})"
            ),
        )

    values = _collect_attributes(payload)

    _apply_scalar_attributes(payment, values)
    _apply_counterparty(db, payment, values)
    _apply_counterparty_account(db, payment, values)
    _apply_customer_account(db, payment, values)

    if payload.isFavorite is not None:
        payment.is_favorite = payload.isFavorite

    _refresh_status(db, payment)

    db.commit()

    return document_to_response(payment, company)
