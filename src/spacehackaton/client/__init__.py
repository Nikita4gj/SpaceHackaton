"""Клиент банковского API."""

from spacehackaton.client.bank_client import BankClient, create_bank_http_client
from spacehackaton.client.exceptions import BankApiException, BankResponseValidationError
from spacehackaton.client.schemas import (
    AccountBalance,
    BankApiError,
    ClientResponse,
    Counterparty,
    CreateDocumentRequest,
    CreatedDocument,
    Document,
    DocumentAttribute,
    DocumentStatus,
    DocType,
    ServiceType,
    SignType,
)

__all__ = [
    "AccountBalance",
    "BankApiError",
    "BankApiException",
    "BankClient",
    "BankResponseValidationError",
    "ClientResponse",
    "Counterparty",
    "CreateDocumentRequest",
    "CreatedDocument",
    "Document",
    "DocumentAttribute",
    "DocumentStatus",
    "DocType",
    "ServiceType",
    "SignType",
    "create_bank_http_client",
]
