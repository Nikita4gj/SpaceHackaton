"""Тесты структурированного аудита."""

import json
from pathlib import Path

import pytest

from spacehackaton.audit import AuditEventType, AuditLogger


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


def test_audit_logger_rejects_unknown_event_type(tmp_path: Path) -> None:
    logger = AuditLogger(tmp_path / "audit.jsonl")

    with pytest.raises(ValueError):
        logger.log("unknown_event")
