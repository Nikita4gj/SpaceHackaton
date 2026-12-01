"""Тесты конфигурации приложения."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from spacehackaton.config import Settings


def test_settings_defaults_without_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("BANK_BASE_URL", "BANK_JWT_TOKEN", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.bank_base_url == "http://127.0.0.1:8000"
    assert settings.llm_base_url == "http://127.0.0.1:11434/v1"
    assert settings.audit_log_path == Path("logs/audit_log.jsonl")


def test_settings_reads_env_and_masks_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BANK_BASE_URL", "https://bank.internal")
    monkeypatch.setenv("BANK_JWT_TOKEN", "super-secret-jwt")
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:8001/v1")
    monkeypatch.setenv("LLM_API_KEY", "local-key")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5:14b")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.bank_base_url == "https://bank.internal"
    assert settings.bank_jwt_token.get_secret_value() == "super-secret-jwt"
    assert "super-secret-jwt" not in repr(settings)
    assert settings.llm_model == "qwen2.5:14b"


def test_settings_rejects_blank_secret_and_non_positive_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BANK_JWT_TOKEN", "   ")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]

    monkeypatch.setenv("BANK_JWT_TOKEN", "ok")
    monkeypatch.setenv("LLM_TIMEOUT", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]
