"""Конфигурация приложения и агента через pydantic-settings."""

from pathlib import Path
from typing import Literal

import httpx
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки банковского API, локальной LLM и журнала аудита."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bank_base_url: str = Field(default="http://127.0.0.1:8000", min_length=1)
    bank_jwt_token: SecretStr = Field(default=SecretStr("CHANGE_ME_IN_PROD"))
    bank_timeout: float = Field(default=5.0, gt=0, allow_inf_nan=False)

    llm_base_url: str = Field(default="http://127.0.0.1:11434/v1", min_length=1)
    llm_api_key: SecretStr = Field(default=SecretStr("ollama"))
    llm_model: str = Field(default="qwen2.5:7b", min_length=1)
    llm_timeout: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    # "none" отключает рассуждения (thinking) у моделей, которые их поддерживают:
    # на qwen3.8:27b шаг агента ускоряется примерно вдвое при тех же вызовах инструментов
    # (медианы 02.12.2026: 2,1 -> 0,9 с на простом запросе, 3,2 -> 1,6 с на сложном).
    # Пустое значение — параметр не передаётся, решает сервер модели.
    llm_reasoning_effort: Literal["none", "low", "medium", "high"] | None = "none"

    audit_log_path: Path = Path("logs/audit_log.jsonl")

    @field_validator("bank_base_url", "llm_base_url")
    @classmethod
    def _check_http_url(cls, value: str) -> str:
        stripped = value.strip()
        try:
            parsed = httpx.URL(stripped)
        except httpx.InvalidURL as exc:
            raise ValueError(f"некорректный URL: {exc}") from exc
        if parsed.scheme not in ("http", "https") or not parsed.host:
            raise ValueError("URL должен содержать схему http/https и хост")
        return stripped

    @field_validator("llm_model")
    @classmethod
    def _check_non_blank_str(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("значение не должно быть пустым")
        return stripped

    @field_validator("llm_reasoning_effort", mode="before")
    @classmethod
    def _empty_reasoning_effort_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip().lower()
            return stripped or None
        return value

    @field_validator("audit_log_path", mode="before")
    @classmethod
    def _check_audit_log_path(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("audit_log_path не должен быть пустым")
        if value == Path(""):
            raise ValueError("audit_log_path не должен быть пустым")
        return value

    @field_validator("bank_jwt_token", "llm_api_key")
    @classmethod
    def _check_non_empty_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("секрет не должен быть пустым")
        return value
