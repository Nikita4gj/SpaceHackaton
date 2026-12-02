from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SpaceHackaton API"
    debug: bool = False
    api_prefix: str = "/api"
    cors_origins: list[str] = ["*"]
    database_url: str = "postgresql+psycopg://admin:admin@localhost:5432/bank"

    USER_TOKEN: str = "CHANGE_ME_IN_PROD"

settings = Settings()


def validate_token(token: str):
    return token == settings.USER_TOKEN