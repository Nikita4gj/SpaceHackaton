"""Тесты пользовательской сессии UI и подтверждения платежей."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from openai import APIConnectionError

from spacehackaton.agent import Agent, BankTools
from spacehackaton.audit import AuditLogger
from spacehackaton.client import BankClient
from spacehackaton.config import Settings
from spacehackaton.ui import ChatSession, PendingDraft, check_bank_health

CLIENT_PAYLOAD: dict[str, Any] = {
    "id": 2000000020,
    "name": "ИП Васин А.С.",
    "branch": {"id": 57, "bic": "BPSBBY2X", "nameBic": "ОАО 'СБЕР БАНК' Г.МИНСК"},
    "unp": "791006979",
    "type": {"id": 2, "nameShort": "ИП", "description": "Индивидуальный предприниматель"},
    "lawAddress": {"address": "Минская ул. 3", "country": "БЕЛАРУСЬ"},
    "contacts": None,
    "accounts": ["BY02BPSB30121962750139330010"],
}

DOCUMENT_PAYLOAD: dict[str, Any] = {
    "id": 20095192,
    "docType": "PAYDOCBY",
    "attributes": [{"enumName": "COMMON_COLUMNS_AMOUNT", "value": "500.00"}],
    "status": {"id": 17020, "name": "Принят банком"},
    "customerCreatorId": 30700047,
    "postClientCreatorId": None,
    "serviceType": "MOBILE_CLIENT",
    "isFavorite": False,
}


class FakeOpenAI:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_session(
    tmp_path: Path,
    bank_handler: Any,
    llm_responses: list[Any],
) -> ChatSession:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    bank_client = BankClient(
        httpx.Client(base_url="https://bank.test", transport=httpx.MockTransport(bank_handler))
    )
    audit = AuditLogger(tmp_path / "audit.jsonl")
    agent = Agent(
        FakeOpenAI(llm_responses),  # type: ignore[arg-type]
        settings.llm_model,
        BankTools(bank_client),
        audit,
    )
    return ChatSession(settings=settings, bank_client=bank_client, audit=audit, agent=agent)


def make_draft() -> PendingDraft:
    return PendingDraft(
        client_id=2000000020,
        document_id=20095192,
        recipient_name="ООО АСТРА",
        recipient_unp="200000107",
        customer_account="BY02BPSB30121962750139330010",
        recipient_account="BY02BPSB30121962750139330000",
        amount="500.00",
        purpose="Оплата по договору",
        signer_id=30700047,
    )


def test_tool_schema_uses_standard_exclusive_minimum(tmp_path: Path) -> None:
    session = make_session(tmp_path, lambda r: httpx.Response(200, json=CLIENT_PAYLOAD), [])
    try:
        prop = session.agent._tools.schemas[0]["function"]["parameters"]["properties"]["client_id"]
        assert prop["exclusiveMinimum"] == 0
        assert "gt" not in prop
    finally:
        session.close()


def test_session_send_message_and_llm_error_handling(tmp_path: Path) -> None:
    req = httpx.Request("POST", "http://localhost:11434/v1/chat/completions")
    ok_msg = SimpleNamespace(content="Всё ок", tool_calls=None)
    session = make_session(
        tmp_path,
        lambda r: httpx.Response(200, json=CLIENT_PAYLOAD),
        [
            SimpleNamespace(choices=[SimpleNamespace(message=ok_msg)]),
            APIConnectionError(request=req),
        ],
    )
    try:
        assert session.send_message("   ") == ""
        assert session.send_message("Привет") == "Всё ок"
        err_reply = session.send_message("Ещё вопрос")
        assert "Не удалось получить ответ от LLM" in err_reply
        assert len(session.ui_messages) == 4
    finally:
        session.close()


def test_session_confirm_and_reject_pending_draft(tmp_path: Path) -> None:
    called_sign = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called_sign
        called_sign = True
        return httpx.Response(200, json=DOCUMENT_PAYLOAD)

    session = make_session(tmp_path, handler, [])
    try:
        session.pending_draft = make_draft()
        reject_msg = session.reject_pending_draft()
        assert "отменена" in reject_msg
        assert not called_sign
        assert session.pending_draft is None

        session.pending_draft = make_draft()
        confirm_msg = session.confirm_pending_draft()
        assert called_sign
        assert "Принят банком" in confirm_msg
        assert session.pending_draft is None
        assert [e["event"] for e in session.audit.events] == [
            "payment_rejected",
            "payment_confirmed",
        ]
    finally:
        session.close()


def test_session_confirm_handles_bank_error_without_dropping_draft(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"status": 500, "error": "Error", "message": "АБС лежит"})

    session = make_session(tmp_path, handler, [])
    try:
        session.pending_draft = make_draft()
        msg = session.confirm_pending_draft()
        assert "АБС лежит" in msg
        assert session.pending_draft is not None
        assert session.audit.events[-1]["event"] == "api_error"
    finally:
        session.close()


def test_check_bank_health_handles_unreachable_host() -> None:
    ok, _ = check_bank_health("http://127.0.0.1:1", timeout=0.1)
    assert not ok
