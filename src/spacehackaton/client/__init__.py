"""Клиент банковского API."""

from spacehackaton.client.bank_client import BankClient, create_bank_http_client
from spacehackaton.client.exceptions import BankApiException, BankResponseValidationError
from spacehackaton.client.schemas import (
    AccountBalance,
    BankApiError,
    BranchInfo,
    ClientResponse,
    ClientTypeInfo,
    Contacts,
    Counterparty,
    CreatedDocument,
    Currency,
    Document,
    DocumentAttribute,
    DocumentAttributeResponse,
    DocumentStatus,
    DocType,
    LawAddress,
    ServiceType,
    SignType,
)

__all__ = [
    "AccountBalance",
    "BankApiError",
    "BankApiException",
    "BankClient",
    "BankResponseValidationError",
    "BranchInfo",
    "ClientResponse",
    "ClientTypeInfo",
    "Contacts",
    "Counterparty",
    "CreatedDocument",
    "Currency",
    "Document",
    "DocumentAttribute",
    "DocumentAttributeResponse",
    "DocumentStatus",
    "DocType",
    "LawAddress",
    "ServiceType",
    "SignType",
    "create_bank_http_client",
]
