"""Тесты клиента банковского API на httpx.MockTransport."""

import uuid
from typing import Any

import httpx
import pytest

from spacehackaton.client import (
    BankApiException,
    BankClient,
    BankResponseValidationError,
    create_bank_http_client,
)
from spacehackaton.client.exceptions import parse_api_error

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
    response = httpx.Response(
        404,
        json={
            "timestamp": "2026-11-24T01:16:00+03:00",
            "requestId": "8f14e45f-ea9a-4b1e-9b2d-1a2b3c4d5e6f",
            "error": {
                "code": "ACCOUNT_NOT_FOUND",
                "message": "Счет не найден",
            },
        },
        request=httpx.Request("GET", f"{BASE_URL}/api/v1/accounts/BY02/balance"),
    )

    error = parse_api_error(response, "/api/v1/accounts/BY02/balance")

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


def test_array_instead_of_object_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[CLIENT_PAYLOAD])

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_client(2000000020)

    assert "valid dictionary" in exc_info.value.api_error.message


def test_empty_body_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with make_client(handler) as client, pytest.raises(BankResponseValidationError) as exc_info:
        client.get_client(2000000020)

    assert "Пустое тело ответа" in exc_info.value.api_error.message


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
