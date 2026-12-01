from datetime import date, datetime
from decimal import Decimal

from app.db.tables import Company, Payment
from app.schemas.document import (
    DocumentAttribute,
    DocumentResponse,
    DocumentStatus,
)

ATTRIBUTE_ORDER = (
    "PAYMENT_TYPE",
    "COMMON_COLUMNS_CUSTOMER_UNP",
    "CONTRAGENT_BANK_NAME",
    "PAYMENT_PURPOSE",
    "PAYMENT_URGENCY",
    "CHARGES_TYPE",
    "COMMON_COLUMNS_DOC_DATE",
    "COMMON_COLUMNS_DOC_NUMBER",
    "COMMON_COLUMNS_CUSTOMER_ACCOUNT",
    "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE",
    "COMMON_COLUMNS_CONTRAGENT",
    "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER",
    "COMMON_COLUMNS_CONTRAGENT_ACCOUNT",
    "COMMON_COLUMNS_CONTRAGENT_BANK_BIC",
    "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE",
    "COMMON_COLUMNS_AMOUNT",
    "COMMON_COLUMNS_DATE_RECEIVED",
    "COMMON_COLUMNS_DATE_EXECUTION",
    "COMMON_COLUMNS_DOC_REFERENCE",
)


def _format_date(value: date | None) -> str | None:
    return value.strftime("%d.%m.%Y") if value is not None else None


def _format_datetime(value: datetime | None) -> str | None:
    return value.strftime("%d.%m.%Y %H:%M:%S") if value is not None else None


def _format_amount(value: Decimal | None) -> str | None:
    return f"{value:.2f}" if value is not None else None


def _document_attributes(
    payment: Payment, company: Company
) -> list[DocumentAttribute]:
    counterparty = payment.counterparty
    counterparty_account = payment.counterparty_account
    customer_account = payment.customer_account

    values = {
        "PAYMENT_TYPE": payment.payment_type,
        "COMMON_COLUMNS_CUSTOMER_UNP": company.unp,
        "CONTRAGENT_BANK_NAME": (
            counterparty.bank_name if counterparty is not None else None
        ),
        "PAYMENT_PURPOSE": payment.payment_purpose,
        "PAYMENT_URGENCY": payment.payment_urgency,
        "CHARGES_TYPE": payment.charges_type,
        "COMMON_COLUMNS_DOC_DATE": _format_date(payment.doc_date),
        "COMMON_COLUMNS_DOC_NUMBER": payment.doc_number,
        "COMMON_COLUMNS_CUSTOMER_ACCOUNT": (
            customer_account.account_number
            if customer_account is not None
            else None
        ),
        "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE": payment.currency_code,
        "COMMON_COLUMNS_CONTRAGENT": (
            counterparty.name if counterparty is not None else None
        ),
        "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": (
            counterparty.identification_number
            if counterparty is not None
            else None
        ),
        "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": (
            counterparty_account.account_number
            if counterparty_account is not None
            else None
        ),
        "COMMON_COLUMNS_CONTRAGENT_BANK_BIC": (
            counterparty.bank_bic if counterparty is not None else None
        ),
        "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE": (
            counterparty.bank_country_code
            if counterparty is not None
            else None
        ),
        "COMMON_COLUMNS_AMOUNT": _format_amount(payment.amount),
        "COMMON_COLUMNS_DATE_RECEIVED": _format_datetime(
            payment.date_received
        ),
        "COMMON_COLUMNS_DATE_EXECUTION": _format_datetime(
            payment.date_execution
        ),
        "COMMON_COLUMNS_DOC_REFERENCE": payment.doc_reference,
    }

    return [
        DocumentAttribute(enumName=name, value=values.get(name))
        for name in ATTRIBUTE_ORDER
    ]


def document_to_response(
    payment: Payment, company: Company
) -> DocumentResponse:
    status = payment.status

    return DocumentResponse(
        id=payment.id,
        attributes=_document_attributes(payment, company),
        docType=payment.doc_type,
        status=DocumentStatus(
            id=status.id,
            name=status.name,
            businessDescription=(
                status.business_description
                if status.name == "Отклонен"
                else None
            ),
            iconName=status.icon_name,
            statusColor=status.status_color,
        ),
        customerCreatorId=payment.customer_creator_id,
        postClientCreatorId=payment.post_client_creator_id,
        serviceType=payment.service_type,
        isFavorite=payment.is_favorite,
    )
