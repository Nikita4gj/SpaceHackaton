"""Тесты клиента банковского API на httpx.MockTransport."""

import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest

from spacehackaton.client import (
    BankApiException,
    BankClient,
    BankResponseValidationError,
    DocumentAttribute,
    DocType,
    ServiceType,
    SignType,
    create_bank_http_client,
)

BASE_URL = "https://bank.test"

CLIENT_PAYLOAD: dict[str, Any] = {
    "id": 2000000020,
    "name": "Индивидуальный предприниматель Васин Александр Сергеевич",
    "branch": {"id": 57, "bic": "BPSBBY2X", "nameBic": "ОАО 'СБЕР БАНК' Г.МИНСК"},
    "unp": "791006979",
    "type": {"id": 2, "nameShort": "ИП", "description": "Индивидуальный предприниматель"},
    "lawAddress": {
        "address": "Минская ул. 3\n",
        "country": "БЕЛАРУСЬ",
        "region": "Минская",
        "zip": "220033",
    },
    "contacts": {"chiefName": "Васин Анатолий Константинович", "chiefPhone": "375331214152"},
    "accounts": ["BY02BPSB30121962750139330010", "BY03BPSB30121692710539330020"],
}

DOCUMENT_PAYLOAD: dict[str, Any] = {
    "id": 20095191,
    "docType": "PAYDOCBY",
    "attributes": [
        {"enumName": "PAYMENT_PURPOSE", "value": "Оплата по договору"},
        {"enumName": "COMMON_COLUMNS_AMOUNT", "value": "5000.00"},
    ],
    "status": {
        "id": 17041,
        "name": "Исполнен",
        "businessDescription": None,
        "iconName": "Success",
        "statusColor": "#21A19A",
    },
    "customerCreatorId": 30700047,
    "postClientCreatorId": 1100000025,
    "serviceType": "MOBILE_CLIENT",
    "isFavorite": False,
}


def make_client(handler: Any) -> BankClient:
    return BankClient(
        httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    )


def test_get_client_parses_documented_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/v1/clients/2000000020"
        return httpx.Response(200, json=CLIENT_PAYLOAD)

    with make_client(handler) as client:
        result = client.get_client(2000000020)

    assert result.id == 2000000020
    assert result.branch.name_bic == "ОАО 'СБЕР БАНК' Г.МИНСК"
    assert result.type.name_short == "ИП"
    assert result.law_address.zip == "220033"
    assert result.contacts is not None
    assert len(result.accounts) == 2


def test_request_id_is_sent_and_reported_on_error() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["request_id"] = request.headers["X-Request-ID"]
        return httpx.Response(
            404,
            json={
                "timestamp": "2026-11-23T03:06:00Z",
                "status": 404,
                "error": "Not Found",
                "message": "Клиент с id=2000000020 не найден",
                "path": "/api/v1/clients/2000000020",
            },
        )

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    error = exc_info.value
    assert uuid.UUID(captured["request_id"])
    assert error.request_id == captured["request_id"]
    assert error.status == 404
    assert error.api_error.message == "Клиент с id=2000000020 не найден"


def test_nested_error_envelope_keeps_business_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={
                "timestamp": "2026-11-24T01:16:00+03:00",
                "requestId": "8f14e45f-ea9a-4b1e-9b2d-1a2b3c4d5e6f",
                "error": {
                    "code": "ACCOUNT_NOT_FOUND",
                    "message": "Счет не найден",
                },
            },
        )

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_balance("BY02BPSB30121962750139330010")

    error = exc_info.value.api_error
    assert error.status == 404
    assert error.error == "ACCOUNT_NOT_FOUND"
    assert error.message == "Счет не найден"
    assert error.request_id == "8f14e45f-ea9a-4b1e-9b2d-1a2b3c4d5e6f"


def test_timeout_maps_to_504() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("слишком долго", request=request)

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 504
    assert exc_info.value.api_error.error == "Timeout"


def test_connection_error_maps_to_503() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("нет связи", request=request)

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 503
    assert exc_info.value.api_error.error == "ConnectionError"


def test_broken_json_maps_to_502() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>oops</html>")

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 502
    assert exc_info.value.api_error.error == "InvalidJSON"


def test_schema_mismatch_maps_to_response_validation_error() -> None:
    broken = {**CLIENT_PAYLOAD, "branch": {**CLIENT_PAYLOAD["branch"], "bic": None}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=broken)

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_client(2000000020)

    error = exc_info.value
    assert error.status == 502
    assert error.api_error.error == "InvalidResponse"
    assert "branch.bic" in error.api_error.message


def test_get_counterparties_sends_filters() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/clients/2000000020/counterparties"
        assert request.url.params["unp"] == "200000107"
        assert "name" not in request.url.params
        return httpx.Response(
            200,
            json=[
                {
                    "counterparty_id": "CP-007",
                    "name": "ООО АСТРА",
                    "unp": "200000107",
                    "account": "BY02BPSB30121962750139330000",
                    "bank": "ОАО 'СБЕР БАНК' Г.МИНСК",
                    "bic": "BPSBBY2X",
                }
            ],
        )

    with make_client(handler) as client:
        result = client.get_counterparties(2000000020, unp="200000107")

    assert len(result) == 1
    assert result[0].counterparty_id == "CP-007"
    assert result[0].bic == "BPSBBY2X"


def test_empty_counterparty_list_is_not_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with make_client(handler) as client:
        assert client.get_counterparties(2000000020) == []


def test_get_balance_keeps_decimal_precision() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/accounts/BY02BPSB30121962750139330010/balance"
        return httpx.Response(
            200,
            json={
                "accountNumber": "BY02BPSB30121962750139330010",
                "clientId": 2000000020,
                "currency": {"code": "933", "alphaCode": "BYN"},
                "balance": "15420.50",
            },
        )

    with make_client(handler) as client:
        result = client.get_balance("BY02BPSB30121962750139330010")

    assert result.balance == Decimal("15420.50")
    assert result.currency.alpha_code == "BYN"


def test_get_documents_sends_camel_case_query_and_skips_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["docType"] == "PAYDOCBY"
        assert params["dateFrom"] == "2026-11-01"
        assert params["isFavorite"] == "false"
        assert "statusId" not in params
        assert "limit" not in params
        return httpx.Response(200, json=[DOCUMENT_PAYLOAD])

    with make_client(handler) as client:
        result = client.get_documents(
            2000000020,
            doc_type=DocType.PAYDOCBY,
            date_from=date(2026, 11, 1),
            is_favorite=False,
        )

    assert len(result) == 1
    assert result[0].doc_type is DocType.PAYDOCBY
    assert result[0].status.name == "Исполнен"
    assert result[0].attributes[0].enum_name == "PAYMENT_PURPOSE"


def test_create_document_sends_idempotency_key_and_alias_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/v1/clients/2000000020/documents"
        assert request.headers["X-Idempotency-Key"] == "fixed-key"
        assert json.loads(request.content) == {
            "docType": "PAYDOCBY",
            "serviceType": "MOBILE_CLIENT",
            "customerCreatorId": 30700047,
        }
        return httpx.Response(201, json={"id": 20095192})

    with make_client(handler) as client:
        result = client.create_document(
            2000000020,
            customer_creator_id=30700047,
            doc_type=DocType.PAYDOCBY,
            service_type=ServiceType.MOBILE_CLIENT,
            idempotency_key="fixed-key",
        )

    assert result.id == 20095192


def test_create_document_generates_idempotency_key() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["key"] = request.headers["X-Idempotency-Key"]
        return httpx.Response(201, json={"id": 1})

    with make_client(handler) as client:
        client.create_document(2000000020, customer_creator_id=30700047)

    assert uuid.UUID(captured["key"])


def test_update_document_omits_is_favorite_and_keeps_null_value() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PATCH"
        assert request.url.path == "/api/v1/clients/2000000020/documents/20095191"
        body = json.loads(request.content)
        assert "isFavorite" not in body
        assert body["attributes"] == [
            {"enumName": "PAYMENT_PURPOSE", "value": "Оплата по договору"},
            {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": None},
        ]
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(handler) as client:
        result = client.update_document(
            2000000020,
            20095191,
            attributes=[
                DocumentAttribute(enum_name="PAYMENT_PURPOSE", value="Оплата по договору"),
                DocumentAttribute(enum_name="COMMON_COLUMNS_CONTRAGENT", value=None),
            ],
        )

    assert result.id == 20095191


def test_update_document_sends_is_favorite_when_given() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["isFavorite"] is True
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(handler) as client:
        client.update_document(
            2000000020,
            20095191,
            attributes=[DocumentAttribute(enum_name="PAYMENT_TYPE", value="1")],
            is_favorite=True,
        )


def test_sign_document_sends_signature_and_idempotency_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/clients/2000000020/documents/20095191/sign"
        assert request.headers["X-Idempotency-Key"] == "sign-key"
        assert json.loads(request.content) == {
            "signerId": 30700047,
            "signType": "GOS_ECP",
            "signature": "MIIBgAYJKoZIhvcNAQcC",
            "certificateSerial": "4A1B2C3D4E5F6789",
        }
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(handler) as client:
        result = client.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.GOS_ECP,
            signature="MIIBgAYJKoZIhvcNAQcC",
            certificate_serial="4A1B2C3D4E5F6789",
            idempotency_key="sign-key",
        )

    assert result.status.id == 17041


def test_empty_body_with_model_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_client(2000000020)

    assert "Пустое тело ответа" in exc_info.value.api_error.message


def test_empty_body_returns_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    with make_client(handler) as client:
        assert client._request("DELETE", "/api/v1/clients/2000000020") is None


# --- Контракт: наружу выходит только BankApiException ----------------------


ENDPOINT_CALLS = [
    pytest.param(lambda c: c.get_client(2000000020), id="get_client"),
    pytest.param(lambda c: c.get_counterparties(2000000020), id="get_counterparties"),
    pytest.param(lambda c: c.get_balance("BY02BPSB30121962750139330010"), id="get_balance"),
    pytest.param(lambda c: c.get_documents(2000000020), id="get_documents"),
    pytest.param(
        lambda c: c.create_document(2000000020, customer_creator_id=30700047),
        id="create_document",
    ),
    pytest.param(
        lambda c: c.update_document(
            2000000020,
            20095191,
            attributes=[DocumentAttribute(enum_name="PAYMENT_TYPE", value="1")],
        ),
        id="update_document",
    ),
    pytest.param(
        lambda c: c.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.OTP_SMS,
            signature="123456",
        ),
        id="sign_document",
    ),
]


@pytest.mark.parametrize("call", ENDPOINT_CALLS)
def test_every_endpoint_wraps_transport_errors(call: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("нет связи", request=request)

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        call(client)

    assert exc_info.value.status == 503


@pytest.mark.parametrize("call", ENDPOINT_CALLS)
def test_every_endpoint_wraps_broken_json(call: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>oops</html>")

    with make_client(handler) as client, pytest.raises(BankApiException):
        call(client)


def test_closed_client_raises_bank_api_exception() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=CLIENT_PAYLOAD)

    client = make_client(handler)
    client.close()

    with pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 500
    assert exc_info.value.api_error.error == "ClientError"
    assert "closed" in exc_info.value.api_error.message


def test_invalid_url_at_request_time_is_wrapped() -> None:
    class RaisingClient:
        def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            raise httpx.InvalidURL("Invalid port: ':abc'")

        def close(self) -> None:
            pass

    client = BankClient(RaisingClient())  # type: ignore[arg-type]

    with pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.api_error.error == "ClientError"


def test_invalid_base_url_raises_bank_api_exception() -> None:
    with pytest.raises(BankApiException) as exc_info:
        create_bank_http_client("http://[::1", "token")

    assert exc_info.value.status == 500
    assert exc_info.value.api_error.error == "ClientError"
    assert exc_info.value.request_id is None


def test_bad_arguments_raise_bank_api_exception_without_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("запрос не должен уходить в банк")

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.create_document(2000000020, customer_creator_id=30700047, doc_type="НЕТ_ТАКОГО")

    error = exc_info.value
    assert error.status == 400
    assert error.api_error.error == "InvalidRequest"
    assert error.request_id is None
    assert "doc_type" in error.api_error.message


def test_array_instead_of_object_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[CLIENT_PAYLOAD])

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_client(2000000020)

    assert "Ожидался" not in exc_info.value.api_error.message
    assert "valid dictionary" in exc_info.value.api_error.message


def test_object_instead_of_array_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_documents(2000000020)

    assert "Ожидался JSON-массив" in exc_info.value.api_error.message
