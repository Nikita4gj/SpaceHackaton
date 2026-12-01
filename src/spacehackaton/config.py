"""Конфигурация приложения и агента через pydantic-settings."""

from pathlib import Path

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
    bank_jwt_token: SecretStr = Field(default=SecretStr("dev-token"))
    bank_timeout: float = Field(default=5.0, gt=0)

    llm_base_url: str = Field(default="http://127.0.0.1:11434/v1", min_length=1)
    llm_api_key: SecretStr = Field(default=SecretStr("ollama"))
    llm_model: str = Field(default="qwen2.5:7b", min_length=1)
    llm_timeout: float = Field(default=60.0, gt=0)

    audit_log_path: Path = Path("logs/audit_log.jsonl")

    @field_validator("bank_jwt_token", "llm_api_key")
    @classmethod
    def _check_non_empty_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("секрет не должен быть пустым")
        return value
