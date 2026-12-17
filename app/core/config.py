from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "ModelSwitch"
    app_version: str = "0.1.0"
    app_env: str = "development"
    database_url: str = "sqlite+aiosqlite:///./modelswitch.db"
    admin_api_key: str | None = None
    request_timeout_seconds: float = Field(default=30.0, gt=0)
    gemini_timeout_seconds: float = Field(default=120.0, gt=0)
    completion_deadline_seconds: float = Field(default=150.0, gt=0)
    default_requests_per_minute: int = Field(default=60, gt=0)

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
