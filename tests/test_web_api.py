"""Тесты FastAPI веб-бэкенда поверх реального BankClient + httpx.MockTransport."""

import json
from decimal import Decimal
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from spacehackaton.client import BankClient
from spacehackaton.config import Settings
from spacehackaton.web.api import create_app
from spacehackaton.web.service import build_web_service


class _FakeBankBackend:
    """Минимальный HTTP-двойник внешнего банковского стенда на уровне httpx.MockTransport."""

    def __init__(self) -> None:
        self.balance = Decimal("15000.00")
        self.next_doc_id = 3001
        self.docs: dict[int, dict[str, object]] = {
            3000: {
                "id": 3000,
                "docType": "PAYDOCBY",
                "customerCreatorId": 2000000020,
                "serviceType": "MOBILE_CLIENT",
                "isFavorite": False,
                "status": {"id": 4, "name": "EXECUTED", "businessDescription": "Исполнен"},
                "attributes": [
                    {"enumName": "COMMON_COLUMNS_CUSTOMER_ACCOUNT", "value": "BY01ALFA30130000000000000001"},
                    {"enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE", "value": "BYN"},
                    {"enumName": "COMMON_COLUMNS_CONTRAGENT", "value": "ООО Альфа"},
                    {"enumName": "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER", "value": "191222333"},
                    {"enumName": "COMMON_COLUMNS_CONTRAGENT_ACCOUNT", "value": "BY55MTBK30120000000000000002"},
                    {"enumName": "COMMON_COLUMNS_CONTRAGENT_BANK_BIC", "value": "MTBKBY22"},
                    {"enumName": "CONTRAGENT_BANK_NAME", "value": "ЗАО МТБанк"},
                    {"enumName": "COMMON_COLUMNS_AMOUNT", "value": "450.00"},
                    {"enumName": "COMMON_COLUMNS_DOC_DATE", "value": "02.12.2026"},
                    {"enumName": "PAYMENT_PURPOSE", "value": "Услуги связи"},
                ],
            }
        }
        self.counterparties = [
            {
                "counterparty_id": "cp-1",
                "name": "ООО Альфа",
                "unp": "191222333",
                "account": "BY55MTBK30120000000000000002",
                "bank": "ЗАО МТБанк",
                "bic": "MTBKBY22",
            }
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/clients/2000000020":
            return httpx.Response(
                200,
                json={
                    "id": 2000000020,
                    "name": "ИП Петров П.П.",
                    "branch": {"id": 1, "bic": "ALFABY2X", "nameBic": "ЗАО Альфа-Банк"},
                    "unp": "190000111",
                    "type": {"id": 2, "nameShort": "ИП", "description": "ИП"},
                    "lawAddress": {"address": "г. Минск", "country": "BY"},
                    "accounts": ["BY01ALFA30130000000000000001"],
                },
            )
        if path == "/api/v1/accounts/BY01ALFA30130000000000000001/balance":
            return httpx.Response(
                200,
                json={
                    "accountNumber": "BY01ALFA30130000000000000001",
                    "clientId": 2000000020,
                    "currency": {"code": "933", "alphaCode": "BYN"},
                    "balance": f"{self.balance:.2f}",
                },
            )
        if path == "/api/v1/clients/2000000020/counterparties":
            q = (request.url.params.get("name") or "").lower()
            items = [c for c in self.counterparties if q in str(c["name"]).lower()]
            return httpx.Response(200, json=items)
        if path == "/api/v1/clients/2000000020/documents" and request.method == "GET":
            return httpx.Response(200, json=list(self.docs.values()))
        if path == "/api/v1/clients/2000000020/documents" and request.method == "POST":
            doc_id = self.next_doc_id
            self.next_doc_id += 1
            self.docs[doc_id] = {
                "id": doc_id,
                "docType": "PAYDOCBY",
                "customerCreatorId": 2000000020,
                "serviceType": "MOBILE_CLIENT",
                "isFavorite": False,
                "status": {"id": 1, "name": "DRAFT", "businessDescription": "Черновик"},
                "attributes": [],
            }
            return httpx.Response(200, json={"id": doc_id})
        if path.startswith("/api/v1/clients/2000000020/documents/") and request.method in {"PUT", "PATCH"}:
            doc_id = int(path.split("/")[-1])
            body = json.loads(request.content.decode())
            doc = self.docs[doc_id]
            existing = {a["enumName"]: a["value"] for a in doc["attributes"]}  # type: ignore[index]
            for attr in body["attributes"]:
                existing[attr["enumName"]] = attr["value"]
            doc["attributes"] = [{"enumName": k, "value": v} for k, v in existing.items()]
            return httpx.Response(200, json=doc)
        if path.endswith("/sign") and request.method == "POST":
            doc_id = int(path.split("/")[-2])
            doc = self.docs[doc_id]
            attrs = {a["enumName"]: a["value"] for a in doc["attributes"]}  # type: ignore[index]
            self.balance -= Decimal(attrs["COMMON_COLUMNS_AMOUNT"])
            doc["status"] = {"id": 4, "name": "EXECUTED", "businessDescription": "Исполнен"}
            return httpx.Response(200, json=doc)
        return httpx.Response(404, json={"status": 404, "error": "Not Found", "message": "Не найден"})


def _build_client(tmp_path: Path, handler) -> TestClient:
    settings = Settings(
        bank_base_url="http://bank.local",
        bank_jwt_token="test-bank-token",
        llm_api_key="test-llm-token",
        llm_model="test-model",
        audit_log_path=tmp_path / "audit.jsonl",
    )
    http_client = httpx.Client(
        base_url="http://bank.local",
        transport=httpx.MockTransport(handler),
    )
    bank_client = BankClient(http_client)
    service = build_web_service(settings=settings, bank_client=bank_client, audit_path=tmp_path / "audit.jsonl")
    return TestClient(create_app(service=service, frontend_dist=None))


def test_real_overview_has_no_seeded_stubs(tmp_path: Path) -> None:
    backend = _FakeBankBackend()
    client = _build_client(tmp_path, backend.handler)

    res = client.get("/api/overview")
    assert res.status_code == 200
    body = res.json()
    assert body["bank_connected"] is True
    assert body["bank_error"] is None
    assert body["client"]["name"] == "ИП Петров П.П."
    assert body["total_balance"] == "15 000,00 BYN"
    assert len(body["accounts"]) == 1
    assert len(body["documents"]) == 1
    # Никаких фейковых сообщений и черновиков при старте
    assert body["messages"] == []
    assert body["pending_draft"] is None
    assert body["audit_events"] == []


def test_unreachable_bank_returns_honest_disconnected_state(tmp_path: Path) -> None:
    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _build_client(tmp_path, failing_handler)
    res = client.get("/api/overview")
    assert res.status_code == 200
    body = res.json()
    assert body["bank_connected"] is False
    assert body["bank_error"]
    assert body["client"] is None
    assert body["accounts"] == []
    assert body["documents"] == []


def test_create_update_sign_and_reset_flow(tmp_path: Path) -> None:
    backend = _FakeBankBackend()
    client = _build_client(tmp_path, backend.handler)

    created = client.post(
        "/api/documents",
        json={
            "counterparty_name": "ООО Альфа",
            "amount": "1200.00",
            "purpose": "Оплата счёта №5",
        },
    )
    assert created.status_code == 200
    doc_id = created.json()["document"]["id"]
    assert created.json()["overview"]["pending_draft"]["document_id"] == doc_id

    updated = client.patch(
        f"/api/documents/{doc_id}",
        json={"amount": "1000.00", "purpose": "Уточнено"},
    )
    assert updated.status_code == 200
    assert updated.json()["document"]["amount"] == "1000.00"

    # Без кода и с кодом не из 4 цифр подпись не уходит в банк.
    assert client.post(f"/api/documents/{doc_id}/sign", json={}).status_code == 422
    assert client.post(f"/api/documents/{doc_id}/sign", json={"otp_code": "111222"}).status_code == 422
    assert backend.docs[doc_id]["status"]["name"] == "DRAFT"

    signed = client.post(f"/api/documents/{doc_id}/sign", json={"otp_code": "1112"})
    assert signed.status_code == 200
    assert signed.json()["document"]["status_kind"] == "done"
    assert signed.json()["overview"]["total_balance"] == "14 000,00 BYN"
    assert signed.json()["overview"]["pending_draft"] is None

    reset_res = client.post("/api/assistant/reset")
    assert reset_res.status_code == 200
    assert reset_res.json()["messages"] == []


def test_sign_attempts_in_chat_do_not_reach_llm_or_bank(tmp_path: Path) -> None:
    backend = _FakeBankBackend()
    client = _build_client(tmp_path, backend.handler)
    created = client.post(
        "/api/documents",
        json={"counterparty_name": "ООО Альфа", "amount": "300.00", "purpose": "Связь"},
    )
    doc_id = created.json()["document"]["id"]

    for text in ("подтверждаю", "Подпиши!", "1203"):
        res = client.post("/api/assistant/chat", json={"message": text})
        assert res.status_code == 200
        body = res.json()
        assert "кнопкой" in body["reply"] or "нажмите" in body["reply"]
        assert body["overview"]["pending_draft"]["document_id"] == doc_id

    # Черновик так и остался черновиком: подпись через чат невозможна.
    assert backend.docs[doc_id]["status"]["name"] == "DRAFT"


def test_code_in_chat_without_draft_is_not_sent_anywhere(tmp_path: Path) -> None:
    backend = _FakeBankBackend()
    client = _build_client(tmp_path, backend.handler)
    res = client.post("/api/assistant/chat", json={"message": "0000"})
    assert res.status_code == 200
    assert "Коды подтверждения в чат не вводятся" in res.json()["reply"]


def test_bank_ready_to_sign_status_is_signable_in_ui(tmp_path: Path) -> None:
    # Реальный банк отдаёт неподписанный документ как 17010 «Готов к подписанию» без описания.
    backend = _FakeBankBackend()
    backend.docs[3000]["status"] = {"id": 17010, "name": "Готов к подписанию", "businessDescription": None}
    client = _build_client(tmp_path, backend.handler)

    doc = client.get("/api/documents/3000").json()["document"]
    assert doc["status_kind"] == "draft"
    assert doc["can_sign"] is True
    assert doc["status_label"] == "Готов к подписанию"
