"""Тесты клиента банковского API на httpx.MockTransport."""

import json
import uuid
from datetime import date, datetime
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
    idempotency_key = "c3d4e5f6-a7b8-9012-cdef-123456789012"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/v1/clients/2000000020/documents"
        assert request.headers["X-Idempotency-Key"] == idempotency_key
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
            idempotency_key=idempotency_key,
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
    idempotency_key = "f6a7b8c9-d0e1-2345-f012-456789012345"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/clients/2000000020/documents/20095191/sign"
        assert request.headers["X-Idempotency-Key"] == idempotency_key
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
            idempotency_key=idempotency_key,
        )

    assert result.status.id == 17041


def test_empty_body_with_model_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 502
    assert exc_info.value.api_error.error == "InvalidResponse"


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

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        call(client)

    assert exc_info.value.status == 502
    assert exc_info.value.api_error.error == "InvalidJSON"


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

    assert exc_info.value.status == 500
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

    error = exc_info.value
    assert error.status == 502
    assert error.api_error.error == "InvalidResponse"
    assert error.api_error.path == "/api/v1/clients/2000000020"


def test_object_instead_of_array_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_documents(2000000020)

    error = exc_info.value
    assert error.status == 502
    assert error.api_error.error == "InvalidResponse"
    assert error.api_error.path == "/api/v1/clients/2000000020/documents"


def test_empty_string_message_in_error_is_preserved() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"status": 404, "error": "Not Found", "message": ""},
        )

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.api_error.error == "Not Found"
    assert exc_info.value.api_error.message == ""


def test_sign_document_otp_sms_omits_optional_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body == {
            "signerId": 30700047,
            "signType": "OTP_SMS",
            "signature": "123456",
        }
        assert "certificateSerial" not in body
        assert "postClientSignerId" not in body
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(handler) as client:
        result = client.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.OTP_SMS,
            signature="123456",
        )

    assert result.id == 20095191


def test_get_balance_accepts_non_28_char_valid_iban() -> None:
    iban = "DE89370400440532013000"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/v1/accounts/{iban}/balance"
        return httpx.Response(
            200,
            json={
                "accountNumber": iban,
                "clientId": 2000000020,
                "currency": {"code": "978", "alphaCode": "EUR"},
                "balance": "100.00",
            },
        )

    with make_client(handler) as client:
        assert client.get_balance(iban).account_number == iban


def test_nested_error_with_non_string_fields_does_not_leak_validation_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"requestId": 12345, "timestamp": 999, "error": {"code": "X", "message": "Y"}},
        )

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 404
    assert exc_info.value.api_error.error == "X"
    assert exc_info.value.api_error.message == "Y"
    assert exc_info.value.api_error.request_id == "12345"
    assert exc_info.value.api_error.path == "/api/v1/clients/2000000020"


def test_flat_error_without_status_uses_http_status_and_path_fallback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            json={"status": 200, "error": "Internal Error", "message": "Сбой АБС"},
        )

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    error = exc_info.value.api_error
    assert error.status == 500
    assert error.error == "Internal Error"
    assert error.message == "Сбой АБС"
    assert error.path == "/api/v1/clients/2000000020"


def test_html_error_body_is_wrapped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, content=b"<html>Bad Gateway</html>")

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 502
    assert "Bad Gateway" in exc_info.value.api_error.message


def test_value_error_at_request_time_is_wrapped() -> None:
    class RaisingClient:
        def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
            raise UnicodeEncodeError("ascii", "ключ", 0, 4, "ordinal not in range(128)")

        def close(self) -> None:
            pass

    client = BankClient(RaisingClient())  # type: ignore[arg-type]

    with pytest.raises(BankApiException) as exc_info:
        client.get_client(2000000020)

    assert exc_info.value.status == 500
    assert exc_info.value.api_error.error == "ClientError"


@pytest.mark.parametrize(
    ("base_url", "jwt_token", "timeout"),
    [
        ("", "token", 5.0),
        ("example.com", "token", 5.0),
        ("https://bank.test", "", 5.0),
        ("https://bank.test", "токен", 5.0),
        ("https://bank.test", "bad\ntoken", 5.0),
        ("https://bank.test", "token", 0.0),
        ("https://bank.test", "token", -1.0),
        ("https://bank.test/api/v1", "token", 5.0),
        ("https://bank.test?x=1", "token", 5.0),
        ("https://bank.test#frag", "token", 5.0),
        ("https://bank.test", "bad\x0btoken", 5.0),
        ("https://bank.test", "bad\x7ftoken", 5.0),
        ("https://bank.test", "bad token", 5.0),
        ("https://bank.test", "bad\ttoken", 5.0),
    ],
)
def test_create_bank_http_client_rejects_invalid_config(
    base_url: str, jwt_token: str, timeout: float
) -> None:
    with pytest.raises(BankApiException) as exc_info:
        create_bank_http_client(base_url, jwt_token, timeout=timeout)

    assert exc_info.value.status == 500
    assert exc_info.value.api_error.error == "ClientError"


def test_create_bank_http_client_sets_headers_and_strips_slash() -> None:
    http_client = create_bank_http_client("https://bank.test/", "jwt-123")
    try:
        assert str(http_client.base_url) == "https://bank.test"
        assert http_client.headers["Authorization"] == "Bearer jwt-123"
        assert http_client.headers["Accept"] == "application/json"
    finally:
        http_client.close()


def test_owns_client_false_keeps_external_http_client_open() -> None:
    http_client = httpx.Client(
        base_url=BASE_URL,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)),
    )
    try:
        with BankClient(http_client, owns_client=False) as client:
            client.get_client(2000000020)
        assert not http_client.is_closed
    finally:
        http_client.close()


def test_get_client_accepts_uppercase_id_and_optional_nulls() -> None:
    payload = {
        "Id": 2000000024,
        "name": "ИП Краснов",
        "branch": {"id": 51, "bic": "BPSBBY2X", "nameBic": "ОАО 'СБЕР БАНК' Г.МИНСК"},
        "unp": "922117914",
        "type": {"id": 2, "nameShort": "ИП", "description": "Индивидуальный предприниматель"},
        "lawAddress": {"address": "Мельникайте ул. 16", "country": "БЕЛАРУСЬ", "region": None, "zip": None},
        "contacts": None,
        "accounts": [],
    }

    with make_client(lambda r: httpx.Response(200, json=payload)) as client:
        result = client.get_client(2000000024)

    assert result.id == 2000000024
    assert result.contacts is None
    assert result.law_address.region is None
    assert result.accounts == []


def test_get_counterparties_sends_name_filter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["name"] == "АСТРА"
        return httpx.Response(200, json=[])

    with make_client(handler) as client:
        assert client.get_counterparties(2000000020, name="АСТРА") == []


def test_get_documents_sends_all_optional_filters() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["statusId"] == "17041"
        assert params["dateTo"] == "2026-11-23"
        assert params["isFavorite"] == "true"
        assert params["limit"] == "50"
        assert params["offset"] == "10"
        return httpx.Response(200, json=[DOCUMENT_PAYLOAD])

    with make_client(handler) as client:
        result = client.get_documents(
            2000000020,
            status_id=17041,
            date_to=date(2026, 11, 23),
            is_favorite=True,
            limit=50,
            offset=10,
        )

    assert len(result) == 1


def test_list_validation_error_includes_item_index() -> None:
    bad_doc = {**DOCUMENT_PAYLOAD, "id": "not-an-int"}

    with (
        make_client(lambda r: httpx.Response(200, json=[DOCUMENT_PAYLOAD, bad_doc])) as client,
        pytest.raises(BankResponseValidationError) as exc_info,
    ):
        client.get_documents(2000000020)

    assert "1.id" in exc_info.value.api_error.message


@pytest.mark.parametrize(
    "bad_call",
    [
        lambda c: c.get_client(True),
        lambda c: c.get_client(0),
        lambda c: c.get_counterparties(2000000020, unp="   "),
        lambda c: c.get_counterparties(2000000020, name="   "),
        lambda c: c.get_balance("../../clients/1"),
        lambda c: c.get_balance("123?admin=1"),
        lambda c: c.get_balance("BY02SHORT"),
        lambda c: c.get_balance("BY02BPSB30121962750139330010\n"),
        lambda c: c.get_documents(2000000020, doc_type="BAD"),
        lambda c: c.get_documents(2000000020, status_id=0),
        lambda c: c.get_documents(2000000020, status_id=True),
        lambda c: c.get_documents(2000000020, date_from=datetime(2026, 11, 1, 12, 0)),
        lambda c: c.get_documents(2000000020, date_from=0),  # type: ignore[arg-type]
        lambda c: c.get_documents(2000000020, date_from=86400),  # type: ignore[arg-type]
        lambda c: c.get_documents(2000000020, date_to=1767225600.0),  # type: ignore[arg-type]
        lambda c: c.get_documents(2000000020, date_from=True),  # type: ignore[arg-type]
        lambda c: c.get_documents(2000000020, date_from=date(2026, 11, 10), date_to=date(2026, 11, 1)),
        lambda c: c.get_documents(2000000020, is_favorite="true"),  # type: ignore[arg-type]
        lambda c: c.get_documents(2000000020, limit=0),
        lambda c: c.get_documents(2000000020, limit=True),
        lambda c: c.get_documents(2000000020, limit=101),
        lambda c: c.get_documents(2000000020, offset=-1),
        lambda c: c.get_documents(2000000020, offset=True),
        lambda c: c.create_document(2000000020, customer_creator_id=30700047, idempotency_key=""),
        lambda c: c.create_document(2000000020, customer_creator_id=30700047, idempotency_key="ключ"),
        lambda c: c.update_document(
            2000000020,
            20095191,
            attributes=[
                DocumentAttribute(enum_name="PAYMENT_TYPE", value="1"),
                DocumentAttribute(enum_name="  PAYMENT_TYPE  ", value="2"),
            ],
        ),
        lambda c: c.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.OTP_SMS,
            signature="   ",
        ),
        lambda c: c.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.GOS_ECP,
            signature="sig",
        ),
        lambda c: c.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.MOBILE_ECP,
            signature="sig",
            certificate_serial="   ",
        ),
        lambda c: c.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            sign_type=SignType.OTP_SMS,
            signature="123456",
            idempotency_key="not-a-uuid",
        ),
    ],
)
def test_invalid_arguments_raise_400_without_sending_request(bad_call: Any) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("запрос не должен уходить в банк")

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        bad_call(client)

    assert exc_info.value.status == 400
    assert exc_info.value.api_error.error == "InvalidRequest"
    assert exc_info.value.request_id is None


def test_generated_idempotency_key_is_preserved_on_network_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("нет связи", request=request)

    with make_client(handler) as client, pytest.raises(BankApiException) as exc_info:
        client.create_document(2000000020, customer_creator_id=30700047)

    assert exc_info.value.status == 503
    assert exc_info.value.idempotency_key is not None
    assert uuid.UUID(exc_info.value.idempotency_key)


def test_blank_document_attribute_enum_name_is_rejected() -> None:
    with pytest.raises(ValueError):
        DocumentAttribute(enum_name="   ", value="1")

    cleaned = DocumentAttribute(enum_name="  PAYMENT_PURPOSE  ", value="Тест")
    assert cleaned.enum_name == "PAYMENT_PURPOSE"


def test_client_handles_http_status_204_and_error_statuses() -> None:
    with make_client(lambda r: httpx.Response(204)) as client:
        with pytest.raises(BankResponseValidationError) as exc_204:
            client.get_client(2000000020)
        assert exc_204.value.status == 502

    for code in (401, 403, 409, 422):
        with make_client(lambda r, c=code: httpx.Response(c, json=["list-error"])) as client:
            with pytest.raises(BankApiException) as exc_info:
                client.get_client(2000000020)
            assert exc_info.value.status == code
            assert exc_info.value.api_error.path == "/api/v1/clients/2000000020"


def test_create_bank_http_client_strips_url_and_validates_jwt_and_timeout() -> None:
    http = create_bank_http_client(" https://bank.test/ ", " valid-token ", timeout=5.0)
    try:
        assert str(http.base_url) == "https://bank.test"
        assert http.headers["Authorization"] == "Bearer valid-token"
    finally:
        http.close()

    for bad_token in ("не-ascii", "bad\x00token"):
        with pytest.raises(BankApiException) as exc_tok:
            create_bank_http_client("https://bank.test", bad_token)
        assert exc_tok.value.status == 500
        assert exc_tok.value.api_error.error == "ClientError"

    for bad_timeout in (float("inf"), float("nan"), True):
        with pytest.raises(BankApiException) as exc_to:
            create_bank_http_client("https://bank.test", "token", timeout=bad_timeout)  # type: ignore[arg-type]
        assert exc_to.value.status == 500
        assert exc_to.value.api_error.error == "ClientError"


def test_empty_update_attributes_rejected_and_errors_truncated() -> None:
    with make_client(lambda r: httpx.Response(200, json=CLIENT_PAYLOAD)) as client:
        with pytest.raises(BankApiException) as exc_empty:
            client.update_document(2000000020, 20095191, attributes=[])
        assert exc_empty.value.status == 400

    # Проверка >3 ошибок в ответе для _describe_errors
    invalid_list = [{"counterparty_id": None} for _ in range(5)]
    with make_client(lambda r: httpx.Response(200, json=invalid_list)) as client:
        with pytest.raises(BankResponseValidationError) as exc_many:
            client.get_counterparties(2000000020)
        assert "и ещё" in exc_many.value.api_error.message


def test_response_optional_fields_and_serialization_aliases() -> None:
    client_payload = {
        **CLIENT_PAYLOAD,
        "branch": {"id": 57, "bic": "BPSBBY2X123", "nameBic": "ОАО 'СБЕР БАНК'"},
        "type": None,
    }
    client_minimal = {**CLIENT_PAYLOAD, "branch": None, "type": None}
    cp_payload = [
        {"counterparty_id": "CP-1", "name": "ООО Тест", "account": "BY02BPSB30121962750139330000"}
    ]
    doc_payload = {
        "id": 20095199,
        "docType": "CURRENCY_PAY",
        "attributes": [{"enumName": "PAYMENT_PURPOSE"}],
        "status": {"id": 17001, "name": "Черновик"},
        "customerCreatorId": None,
        "serviceType": None,
        "isFavorite": False,
    }

    with make_client(lambda r: httpx.Response(200, json=client_payload)) as client:
        parsed = client.get_client(2000000020)
        assert parsed.branch is not None and parsed.branch.bic == "BPSBBY2X123"
        assert parsed.type is None
        assert parsed.model_dump(by_alias=True)["Id"] == 2000000020

    with make_client(lambda r: httpx.Response(200, json=client_minimal)) as client:
        assert client.get_client(2000000020).branch is None

    with make_client(lambda r: httpx.Response(200, json=cp_payload)) as client:
        cp = client.get_counterparties(2000000020)[0]
        assert cp.unp is None and cp.bank is None and cp.bic is None

    with make_client(lambda r: httpx.Response(200, json=[doc_payload])) as client:
        doc = client.get_documents(2000000020)[0]
        assert doc.doc_type == "CURRENCY_PAY"
        assert doc.attributes[0].value is None
        assert isinstance(doc.attributes[0], DocumentAttribute)
        assert doc.customer_creator_id is None
        assert doc.service_type is None


def test_balance_nan_rejected_and_iban_normalized() -> None:
    with make_client(
        lambda r: httpx.Response(
            200,
            json={
                "accountNumber": "BY02BPSB30121962750139330010",
                "clientId": 2000000020,
                "currency": {"code": "933", "alphaCode": "BYN"},
                "balance": "NaN",
            },
        )
    ) as client:
        with pytest.raises(BankResponseValidationError):
            client.get_balance(" by02bpsb30121962750139330010 ")

    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/accounts/BY02BPSB30121962750139330010/balance"
        return httpx.Response(
            200,
            json={
                "accountNumber": "BY02BPSB30121962750139330010",
                "clientId": 2000000020,
                "currency": {"code": "933", "alphaCode": "BYN"},
                "balance": "10.00",
            },
        )

    with make_client(ok_handler) as client:
        assert client.get_balance(" by02bpsb30121962750139330010 ").balance == Decimal("10.00")


def test_documents_query_boundaries_update_false_and_idempotency_preserved() -> None:
    def docs_handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert params["dateFrom"] == "2026-11-01"
        assert params["dateTo"] == "2026-11-01"
        assert params["limit"] == "100"
        assert params["offset"] == "0"
        return httpx.Response(200, json=[])

    with make_client(docs_handler) as client:
        assert (
            client.get_documents(
                2000000020,
                date_from=date(2026, 11, 1),
                date_to=date(2026, 11, 1),
                limit=100,
                offset=0,
            )
            == []
        )

    def patch_handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["isFavorite"] is False
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    with make_client(patch_handler) as client:
        client.update_document(
            2000000020,
            20095191,
            attributes=[DocumentAttribute(enum_name="PAYMENT_TYPE", value="1")],
            is_favorite=False,
        )

    def conflict_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"status": 409, "error": "Conflict", "message": "дубль"})

    with make_client(conflict_handler) as client, pytest.raises(BankApiException) as exc_409:
        client.sign_document(
            2000000020,
            20095191,
            signer_id=30700047,
            post_client_signer_id=12,
            sign_type=SignType.MOBILE_ECP,
            signature="sig",
            certificate_serial="SERIAL123",
        )
    assert exc_409.value.status == 409
    assert exc_409.value.idempotency_key is not None
    assert uuid.UUID(exc_409.value.idempotency_key)

    with make_client(lambda r: httpx.Response(200, content=b"{bad")) as client:
        with pytest.raises(BankApiException) as exc_502:
            client.create_document(2000000020, customer_creator_id=30700047)
    assert exc_502.value.status == 502
    assert exc_502.value.idempotency_key is not None
    assert uuid.UUID(exc_502.value.idempotency_key)
