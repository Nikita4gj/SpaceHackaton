"""Структурированный журнал аудита операций агента."""

import json
import threading
from collections import deque
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

REDACTED_VALUE = "***"
_SENSITIVE_KEYS = frozenset(
    {
        "signature",
        "certificate_serial",
        "certificateserial",
        "jwt_token",
        "bank_jwt_token",
        "api_key",
        "llm_api_key",
        "token",
        "authorization",
        "otp_code",
        "access_token",
        "refresh_token",
        "password",
        "secret",
        "secret_key",
        "bearer",
    }
)


class AuditEventType(StrEnum):
    TOOL_CALL = "tool_call"
    API_RESPONSE = "api_response"
    API_ERROR = "api_error"
    TOOL_ERROR = "tool_error"
    LLM_ERROR = "llm_error"
    DRAFT_CREATED = "draft_created"
    PAYMENT_CONFIRMED = "payment_confirmed"
    PAYMENT_REJECTED = "payment_rejected"
    OFF_TOPIC = "off_topic"


class AuditLogger:
    """Потокобезопасно пишет события в JSONL и хранит буфер сессии в памяти."""

    def __init__(
        self,
        log_path: Path | str = Path("logs/audit_log.jsonl"),
        *,
        max_events: int | None = 1000,
    ) -> None:
        self._log_path = Path(log_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._lock = threading.Lock()

    @property
    def events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)

    def log(self, event_type: AuditEventType | str, **details: Any) -> dict[str, Any]:
        """Фиксирует событие с UTC-меткой времени в памяти и в JSONL-файле."""
        sanitized = {
            key: _sanitize(value, key=key)
            for key, value in details.items()
            if key not in ("timestamp", "event")
        }
        record: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "event": AuditEventType(event_type).value,
            **sanitized,
        }
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"{line}\n")
                fh.flush()
            self._events.append(record)
        return record


def _sanitize(value: Any, *, key: str | None = None) -> Any:
    if key is not None and key.lower() in _SENSITIVE_KEYS:
        return REDACTED_VALUE
    if isinstance(value, dict):
        return {k: _sanitize(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value
