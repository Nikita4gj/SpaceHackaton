"""Структурированный журнал аудита операций агента."""

import json
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class AuditEventType(StrEnum):
    TOOL_CALL = "tool_call"
    API_RESPONSE = "api_response"
    API_ERROR = "api_error"
    TOOL_ERROR = "tool_error"
    DRAFT_CREATED = "draft_created"
    PAYMENT_CONFIRMED = "payment_confirmed"
    PAYMENT_REJECTED = "payment_rejected"


class AuditLogger:
    """Пишет события в JSONL-файл и хранит историю текущей сессии в памяти."""

    def __init__(self, log_path: Path | str = Path("logs/audit_log.jsonl")) -> None:
        self._log_path = Path(log_path)
        self._events: list[dict[str, Any]] = []

    @property
    def events(self) -> list[dict[str, Any]]:
        return list(self._events)

    def log(self, event_type: AuditEventType | str, **details: Any) -> dict[str, Any]:
        """Фиксирует событие с UTC-меткой времени в памяти и в JSONL-файле."""
        record: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "event": AuditEventType(event_type).value,
            **details,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        with self._log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{line}\n")
            fh.flush()
        self._events.append(record)
        return record
