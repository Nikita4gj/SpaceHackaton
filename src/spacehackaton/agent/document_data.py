"""Разбор документов банка и подготовка данных для аналитических инструментов.

Банковский API отдаёт документ как список пар ``enumName/value``. Этот модуль
превращает его в плоское представление, чтобы инструменты агента могли
фильтровать, сортировать и агрегировать платежи без участия LLM.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from spacehackaton.client import BankClient, Document

ATTR_AMOUNT = "COMMON_COLUMNS_AMOUNT"
ATTR_CURRENCY = "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE"
ATTR_CUSTOMER_ACCOUNT = "COMMON_COLUMNS_CUSTOMER_ACCOUNT"
ATTR_DOC_DATE = "COMMON_COLUMNS_DOC_DATE"
ATTR_DOC_NUMBER = "COMMON_COLUMNS_DOC_NUMBER"
ATTR_COUNTERPARTY = "COMMON_COLUMNS_CONTRAGENT"
ATTR_COUNTERPARTY_UNP = "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER"
ATTR_COUNTERPARTY_ACCOUNT = "COMMON_COLUMNS_CONTRAGENT_ACCOUNT"
ATTR_COUNTERPARTY_BIC = "COMMON_COLUMNS_CONTRAGENT_BANK_BIC"
ATTR_COUNTERPARTY_BANK_NAME = "CONTRAGENT_BANK_NAME"
ATTR_COUNTERPARTY_COUNTRY = "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE"
ATTR_PURPOSE = "PAYMENT_PURPOSE"
ATTR_DATE_RECEIVED = "COMMON_COLUMNS_DATE_RECEIVED"
ATTR_DATE_EXECUTION = "COMMON_COLUMNS_DATE_EXECUTION"

PAGE_SIZE = 100
MAX_DOCUMENTS = 1000

_DATE_FORMATS = ("%d.%m.%Y", "%Y-%m-%d")
_DATETIME_FORMATS = (
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)


@dataclass(frozen=True, slots=True)
class DocumentView:
    """Плоское представление платёжного документа."""

    id: int
    status_id: int
    status_name: str
    amount: Decimal | None
    currency: str | None
    doc_date: date | None
    received_at: datetime | None
    execution_at: datetime | None
    counterparty: str | None
    counterparty_unp: str | None
    purpose: str | None
    doc_number: str | None
    customer_account: str | None
    attributes: dict[str, str]

    @property
    def effective_date(self) -> date | None:
        """Дата, по которой документ попадает в период."""
        if self.doc_date is not None:
            return self.doc_date
        if self.received_at is not None:
            return self.received_at.date()
        if self.execution_at is not None:
            return self.execution_at.date()
        return None


def to_view(document: Document) -> DocumentView:
    attributes = {
        attribute.enum_name: attribute.value
        for attribute in document.attributes
        if attribute.value is not None
    }
    return DocumentView(
        id=document.id,
        status_id=document.status.id,
        status_name=document.status.name,
        amount=_parse_amount(attributes.get(ATTR_AMOUNT)),
        currency=_clean(attributes.get(ATTR_CURRENCY)),
        doc_date=_parse_date(attributes.get(ATTR_DOC_DATE)),
        received_at=_parse_datetime(attributes.get(ATTR_DATE_RECEIVED)),
        execution_at=_parse_datetime(attributes.get(ATTR_DATE_EXECUTION)),
        counterparty=_clean(attributes.get(ATTR_COUNTERPARTY)),
        counterparty_unp=_clean(attributes.get(ATTR_COUNTERPARTY_UNP)),
        purpose=_clean(attributes.get(ATTR_PURPOSE)),
        doc_number=_clean(attributes.get(ATTR_DOC_NUMBER)),
        customer_account=_clean(attributes.get(ATTR_CUSTOMER_ACCOUNT)),
        attributes=attributes,
    )


def fetch_document_views(
    bank_client: BankClient,
    client_id: int,
    *,
    max_documents: int = MAX_DOCUMENTS,
) -> list[DocumentView]:
    """Забирает документы клиента постранично, пока API отдаёт новые записи."""
    views: list[DocumentView] = []
    seen: set[int] = set()
    offset = 0

    while len(views) < max_documents:
        page = bank_client.get_documents(client_id, limit=PAGE_SIZE, offset=offset)
        new_items = 0

        for document in page:
            if document.id in seen:
                continue
            seen.add(document.id)
            views.append(to_view(document))
            new_items += 1

        # Короткая страница означает конец списка. Ноль новых записей —
        # признак того, что сервер игнорирует offset; дальше листать бессмысленно.
        if len(page) < PAGE_SIZE or new_items == 0:
            break
        offset += PAGE_SIZE

    return views


def document_payload(view: DocumentView) -> dict[str, Any]:
    """Компактное JSON-представление документа для ответа LLM."""
    return {
        "id": view.id,
        "status": {"id": view.status_id, "name": view.status_name},
        "amount": money(view.amount),
        "currency": view.currency,
        "doc_date": iso_date(view.effective_date),
        "counterparty": view.counterparty,
        "counterparty_unp": view.counterparty_unp,
        "purpose": view.purpose,
        "doc_number": view.doc_number,
        "customer_account": view.customer_account,
        "date_execution": iso_datetime(view.execution_at),
    }


def money(value: Decimal | None) -> str | None:
    return f"{value:.2f}" if value is not None else None


def iso_date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def iso_datetime(value: datetime | None) -> str | None:
    return value.isoformat(sep=" ") if value is not None else None


def counterparty_key(view: DocumentView) -> str:
    return (view.counterparty_unp or view.counterparty or "unknown").casefold()


def sum_amounts(views: Iterable[DocumentView]) -> Decimal:
    return sum((view.amount for view in views if view.amount is not None), Decimal(0))


def group_by_currency(views: Iterable[DocumentView]) -> dict[str, list[DocumentView]]:
    grouped: dict[str, list[DocumentView]] = defaultdict(list)
    for view in views:
        grouped[view.currency or "UNKNOWN"].append(view)
    return dict(grouped)


def group_label(view: DocumentView, group_by: str) -> str:
    if group_by == "counterparty":
        return view.counterparty or "Без контрагента"
    if group_by == "month":
        return view.effective_date.strftime("%Y-%m") if view.effective_date else "Без даты"
    if group_by == "status":
        return view.status_name
    if group_by == "currency":
        return view.currency or "UNKNOWN"
    return "all"


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_amount(value: str | None) -> Decimal | None:
    if value is None:
        return None
    cleaned = (
        value.replace("\u00a0", "")
        .replace("\u202f", "")
        .replace(" ", "")
        .replace(",", ".")
    )
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    cleaned = value.strip()
    for date_format in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, date_format).date()
        except ValueError:
            continue
    return None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    cleaned = value.strip()
    for datetime_format in _DATETIME_FORMATS:
        try:
            return datetime.strptime(cleaned, datetime_format)
        except ValueError:
            continue
    parsed_date = _parse_date(cleaned)
    return datetime.combine(parsed_date, datetime.min.time()) if parsed_date else None
