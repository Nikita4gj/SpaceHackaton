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


@pytest.mark.parametrize(
    "overrides",
    [
        {"bank_jwt_token": "   "},
        {"llm_api_key": ""},
        {"bank_base_url": "   "},
        {"bank_base_url": "example.com"},
        {"llm_base_url": "   "},
        {"llm_base_url": "ftp://localhost:11434/v1"},
        {"llm_model": "   "},
        {"bank_timeout": float("inf")},
        {"bank_timeout": float("nan")},
        {"llm_timeout": 0.0},
        {"llm_timeout": float("inf")},
        {"audit_log_path": ""},
        {"audit_log_path": "   "},
    ],
)
def test_settings_rejects_invalid_values(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


@pytest.mark.parametrize(("raw", "expected"), [("", None), ("  ", None), ("NONE", "none"), ("high", "high")])
def test_llm_reasoning_effort_parsing(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: str | None
) -> None:
    monkeypatch.setenv("LLM_REASONING_EFFORT", raw)
    assert Settings(_env_file=None).llm_reasoning_effort == expected  # type: ignore[call-arg]


def test_llm_reasoning_effort_defaults_to_none_string() -> None:
    assert Settings(_env_file=None).llm_reasoning_effort == "none"  # type: ignore[call-arg]
