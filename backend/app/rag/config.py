"""RAG limits and strategy configuration; disabled unless explicitly enabled."""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RAGConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = False
    embedding_provider: str = "openai-compatible"
    embedding_model: str = ""
    embedding_dimensions: int = Field(default=1536, ge=1, le=8192)
    embedding_batch_size: int = Field(default=64, ge=1, le=512)
    embedding_timeout_seconds: float = Field(default=20, gt=0, le=120)
    embedding_max_retries: int = Field(default=1, ge=0, le=5)
    embedding_retry_backoff_seconds: float = Field(default=0.25, ge=0, le=10)
    dense_batch_size: int = Field(default=256, ge=1, le=10_000)
    vector_backend: str = Field(default="auto", pattern="^(auto|jsonb|pgvector)$")
    retrieval_top_k: int = Field(default=12, ge=1, le=100)
    sparse_candidate_limit: int = Field(default=100, ge=1, le=2_000)
    hybrid_rrf_k: int = Field(default=60, ge=1, le=1_000)
    dense_weight: float = Field(default=1, ge=0, le=10)
    sparse_weight: float = Field(default=1, ge=0, le=10)
    min_dense_score: float = Field(default=0.15, ge=0, le=1)
    strong_dense_score: float = Field(default=0.50, ge=0, le=1)
    min_sparse_score: float = Field(default=0.10, ge=0, le=100)
    strong_sparse_score: float = Field(default=1.0, ge=0, le=100)
    min_sparse_coverage: float = Field(default=0.30, ge=0, le=1)
    reranker_enabled: bool = False
    reranker_url: str = ""
    reranker_api_key: str = ""
    reranker_model: str = ""
    reranker_timeout_seconds: float = Field(default=10, gt=0, le=60)
    reranker_top_n: int = Field(default=30, ge=1, le=500)
    context_token_budget: int = Field(default=4_000, ge=100, le=32_000)
    tokenizer_model: str = "gpt-4o-mini"
    mmr_lambda: float = Field(default=0.7, ge=0, le=1)
    duplicate_similarity_threshold: float = Field(default=0.94, ge=0, le=1)
    max_document_bytes: int = Field(default=2_000_000, ge=1_024, le=20_000_000)
    max_chunk_chars: int = Field(default=2_000, ge=200, le=20_000)
    chunk_overlap_chars: int = Field(default=200, ge=0, le=2_000)
    max_parent_chars: int = Field(default=8_000, ge=500, le=64_000)

    @model_validator(mode="after")
    def chunk_overlap_is_bounded(self) -> "RAGConfig":
        if self.chunk_overlap_chars >= self.max_chunk_chars:
            raise ValueError("chunk_overlap_chars must be smaller than max_chunk_chars")
        if self.chunk_overlap_chars >= self.max_parent_chars:
            raise ValueError("chunk_overlap_chars must be smaller than max_parent_chars")
        return self
