"""Тесты структурированного аудита."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from spacehackaton.audit import REDACTED_VALUE, AuditEventType, AuditLogger


def test_audit_logger_appends_jsonl_and_keeps_session_events(tmp_path: Path) -> None:
    log_path = tmp_path / "nested" / "audit_log.jsonl"
    logger = AuditLogger(log_path)

    logger.log(AuditEventType.TOOL_CALL, tool="get_client", args={"client_id": 2000000020})
    logger.log("payment_confirmed", document_id=20095192, amount="5000.00")

    events = logger.events
    assert len(events) == 2
    assert events[0]["event"] == "tool_call"
    assert events[1]["event"] == "payment_confirmed"
    assert "timestamp" in events[0]

    # Возвращается копия списка, чтобы внешний код не портил состояние логгера.
    events.clear()
    assert len(logger.events) == 2

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["tool"] == "get_client"
    assert json.loads(lines[1])["document_id"] == 20095192


def test_audit_logger_redacts_sensitive_fields(tmp_path: Path) -> None:
    log_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(log_path)

    record = logger.log(
        AuditEventType.TOOL_CALL,
        tool="sign_document",
        args=(
            {
                "Authorization": "Bearer secret",
                "bank_jwt_token": "jwt-123",
                "otp_code": "123456",
                "password": "pw",
                "access_token": "acc",
            },
            {"signature": "SECRET_SIG", "certificateSerial": "CERT-123", "amount": "100.00"},
        ),
        idempotency_key="idem-keep",
    )

    assert record["args"][0]["Authorization"] == REDACTED_VALUE
    assert record["args"][0]["bank_jwt_token"] == REDACTED_VALUE
    assert record["args"][0]["otp_code"] == REDACTED_VALUE
    assert record["args"][0]["password"] == REDACTED_VALUE
    assert record["args"][0]["access_token"] == REDACTED_VALUE
    assert record["args"][1]["signature"] == REDACTED_VALUE
    assert record["args"][1]["certificateSerial"] == REDACTED_VALUE
    assert record["args"][1]["amount"] == "100.00"
    assert record["idempotency_key"] == "idem-keep"
    assert "SECRET_SIG" not in log_path.read_text(encoding="utf-8")


def test_audit_logger_is_thread_safe_and_bounded(tmp_path: Path) -> None:
    log_path = tmp_path / "concurrent.jsonl"
    logger = AuditLogger(log_path, max_events=5)

    def write_one(idx: int) -> None:
        logger.log(AuditEventType.TOOL_CALL, idx=idx)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write_one, range(40)))

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 40
    assert all(json.loads(line)["event"] == "tool_call" for line in lines)
    assert len(logger.events) == 5


def test_audit_logger_rejects_unknown_event_type(tmp_path: Path) -> None:
    logger = AuditLogger(tmp_path / "audit.jsonl")

    with pytest.raises(ValueError):
        logger.log("unknown_event")


def test_audit_logger_protects_reserved_fields(tmp_path: Path) -> None:
    logger = AuditLogger(tmp_path / "audit.jsonl")
    record = logger.log(
        AuditEventType.TOOL_CALL,
        timestamp="fake",
        event="fake_event",
        tool="get_client",
    )

    assert record["event"] == "tool_call"
    assert record["timestamp"] != "fake"
    assert record["tool"] == "get_client"
