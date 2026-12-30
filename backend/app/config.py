from functools import lru_cache

from pydantic import Field, model_validator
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
    openai_temperature: float = Field(default=0.0, ge=0, le=2)
    openai_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    openai_max_retries: int = Field(default=1, ge=0, le=5)
    openai_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=10)
    ai_investigation_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    ai_investigation_concurrency: int = Field(default=4, ge=1, le=100)

    rate_limit_enabled: bool = True
    rate_limit_fail_open: bool = False
    auth_rate_limit_requests: int = Field(default=10, ge=1, le=1_000)
    auth_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3_600)
    investigation_rate_limit_requests: int = Field(default=5, ge=1, le=1_000)
    investigation_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3_600)

    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=200)
    db_pool_timeout_seconds: float = Field(default=30, gt=0, le=300)
    db_pool_recycle_seconds: int = Field(default=1_800, ge=60, le=86_400)

    rag_enabled: bool = False
    rag_embedding_model: str = ""
    rag_embedding_dimensions: int = Field(default=1536, ge=1, le=8192)
    rag_embedding_batch_size: int = Field(default=64, ge=1, le=512)
    rag_embedding_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    rag_embedding_max_retries: int = Field(default=1, ge=0, le=5)
    rag_embedding_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=10)
    rag_dense_batch_size: int = Field(default=256, ge=1, le=10_000)
    rag_vector_backend: str = Field(default="auto", pattern="^(auto|jsonb|pgvector)$")
    rag_retrieval_top_k: int = Field(default=12, ge=1, le=100)
    rag_sparse_candidate_limit: int = Field(default=100, ge=1, le=2_000)
    rag_rrf_k: int = Field(default=60, ge=1, le=1_000)
    rag_dense_weight: float = Field(default=1.0, ge=0, le=10)
    rag_sparse_weight: float = Field(default=1.0, ge=0, le=10)
    rag_min_dense_score: float = Field(default=0.15, ge=0, le=1)
    rag_strong_dense_score: float = Field(default=0.50, ge=0, le=1)
    rag_min_sparse_score: float = Field(default=0.10, ge=0, le=100)
    rag_strong_sparse_score: float = Field(default=1.0, ge=0, le=100)
    rag_min_sparse_coverage: float = Field(default=0.30, ge=0, le=1)
    rag_mmr_lambda: float = Field(default=0.7, ge=0, le=1)
    rag_duplicate_similarity_threshold: float = Field(default=0.94, ge=0, le=1)
    rag_reranker_enabled: bool = False
    rag_reranker_url: str = ""
    rag_reranker_api_key: str = ""
    rag_reranker_model: str = ""
    rag_reranker_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    rag_reranker_top_n: int = Field(default=30, ge=1, le=500)
    rag_context_token_budget: int = Field(default=4_000, ge=100, le=32_000)
    rag_max_document_bytes: int = Field(default=2_000_000, ge=1_024, le=20_000_000)
    rag_max_chunk_chars: int = Field(default=2_000, ge=200, le=20_000)
    rag_chunk_overlap_chars: int = Field(default=200, ge=0, le=2_000)
    rag_max_parent_chars: int = Field(default=8_000, ge=500, le=64_000)

    session_cookie_name: str = "ds_session"
    session_ttl_hours: int = Field(default=24, ge=1, le=720)
    session_cookie_secure: bool = False

    worker_enabled: bool = True
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)
    job_max_attempts: int = Field(default=3, ge=1, le=100)
    job_retry_backoff_seconds: float = Field(default=5.0, ge=0, le=3_600)
    job_lease_seconds: int = Field(default=60, ge=1, le=3_600)

    @model_validator(mode="after")
    def production_cookie_requires_tls(self) -> "Settings":
        if self.app_env.casefold() == "production" and not self.session_cookie_secure:
            raise ValueError("SESSION_COOKIE_SECURE must be true in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
