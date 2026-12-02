import hmac
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# The shared configuration lives in the repository root, not in Back/.env:
# /home/yahor/Work/Proj/Hack/SpaceHackaton/.env
ENV_FILE = Path(__file__).resolve().parents[5] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SpaceHackaton API"
    debug: bool = False
    api_prefix: str = "/api"
    cors_origins: list[str] = ["*"]
    database_url: str = "postgresql+psycopg://admin:admin@localhost:5432/bank"

    # BANK_JWT_TOKEN is the token the agent client sends to this service.
    # USER_TOKEN is accepted as well for standalone deployments.
    user_token: str = Field(
        validation_alias=AliasChoices("USER_TOKEN", "BANK_JWT_TOKEN"),
        min_length=1,
    )


settings = Settings()


def validate_token(token: str) -> bool:
    return hmac.compare_digest(token, settings.user_token)
