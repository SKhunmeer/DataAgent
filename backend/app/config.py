from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DataSentinel"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://datasentinel:change_me@localhost:5432/datasentinel"
    redis_url: str = "redis://localhost:6379/0"

    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    session_cookie_name: str = "ds_session"
    session_ttl_hours: int = 24
    session_cookie_secure: bool = False

    worker_enabled: bool = True
    worker_poll_interval_seconds: float = 1.0
    job_max_attempts: int = 3
    job_retry_backoff_seconds: float = 5.0
    job_lease_seconds: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
