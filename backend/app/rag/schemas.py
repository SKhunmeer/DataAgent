"""Strict contracts for ingestion, indexing, retrieval, and provenance."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DocumentSourceType = Literal[
    "runbook",
    "architecture",
    "historical_incident",
    "historical_resolution",
    "schema_documentation",
    "data_contract",
    "transformation_documentation",
    "lineage_documentation",
    "troubleshooting_guide",
]


class RAGModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class KnowledgeDocumentInput(RAGModel):
    organization_id: UUID
    source_type: DocumentSourceType
    source_reference: str = Field(min_length=1, max_length=1_000)
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1)
    media_type: str = Field(default="text/plain", max_length=200)
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_updated_at: datetime | None = None
    access_roles: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("content")
    @classmethod
    def content_has_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("document content must not be blank")
        return value

    @field_validator("metadata")
    @classmethod
    def metadata_is_bounded(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 100:
            raise ValueError("document metadata has too many fields")
        return value


class KnowledgeDocumentCreate(RAGModel):
    source_type: DocumentSourceType
    source_reference: str = Field(min_length=1, max_length=1_000)
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=4_000_000)
    media_type: str = Field(default="text/plain", max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_updated_at: datetime | None = None
    access_roles: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("media_type")
    @classmethod
    def supported_media_type(cls, value: str) -> str:
        accepted = {
            "text/plain",
            "text/markdown",
            "text/html",
            "application/xhtml+xml",
            "application/sql",
            "text/x-sql",
            "application/json",
            "application/schema+json",
        }
        normalized = value.casefold().split(";", 1)[0].strip()
        if normalized not in accepted:
            raise ValueError("media_type is not supported for text-based RAG ingestion")
        return normalized

    @field_validator("access_roles")
    @classmethod
    def valid_access_roles(cls, value: list[str]) -> list[str]:
        allowed = {"owner", "admin", "member", "viewer"}
        if len(value) != len(set(value)) or set(value) - allowed:
            raise ValueError("access_roles must contain unique DataSentinel roles")
        return value

    @field_validator("metadata")
    @classmethod
    def bounded_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 100:
            raise ValueError("document metadata has too many fields")
        return value


class KnowledgeDocumentSummary(RAGModel):
    id: UUID
    source_type: DocumentSourceType
    source_reference: str
    title: str
    media_type: str
    version: int
    status: Literal["ready", "failed"]
    content_hash: str
    metadata: dict[str, Any]
    access_roles: list[str]
    source_updated_at: datetime | None
    ingested_at: datetime
    last_error_category: str | None
    created_at: datetime
    updated_at: datetime
    chunk_count: int = Field(ge=0)


class KnowledgeChunkInspection(RAGModel):
    id: UUID
    parent_id: UUID | None
    sequence: int
    is_parent: bool
    content: str
    section_path: list[str]
    location: str | None
    content_kind: Literal["prose", "code", "sql", "schema", "structured"]
    content_hash: str


class KnowledgeDocumentInspection(RAGModel):
    document: KnowledgeDocumentSummary
    chunks: list[KnowledgeChunkInspection]
    total_chunks: int
    limit: int
    offset: int


class KnowledgeDocumentPage(RAGModel):
    items: list[KnowledgeDocumentSummary]
    total: int
    limit: int
    offset: int


class DocumentSection(RAGModel):
    heading_path: list[str] = Field(default_factory=list)
    text: str = Field(min_length=1)
    location: str | None = None
    content_kind: Literal["prose", "code", "sql", "schema", "structured"] = "prose"


class ParsedDocument(RAGModel):
    title: str
    normalized_text: str
    sections: list[DocumentSection]
    media_type: str
    content_hash: str
    metadata: dict[str, Any]


class ChunkDraft(RAGModel):
    parent_key: str
    child_key: str
    sequence: int = Field(ge=0)
    text: str = Field(min_length=1)
    heading_path: list[str] = Field(default_factory=list)
    location: str | None = None
    content_kind: Literal["prose", "code", "sql", "schema", "structured"] = "prose"
    metadata: dict[str, Any] = Field(default_factory=dict)
    is_parent: bool = False


class IngestionOutcome(RAGModel):
    status: Literal["ingested", "unchanged", "failed", "deleted"]
    document_id: UUID | None = None
    document_version: int | None = None
    chunk_count: int = 0
    content_hash: str | None = None
    metadata_hash: str | None = None
    embedding_model: str | None = None
    error_category: str | None = None


class EmbeddingBatch(RAGModel):
    model: str
    dimensions: int = Field(ge=1)
    vectors: list[list[float]]

    @model_validator(mode="after")
    def dimensions_match(self) -> "EmbeddingBatch":
        if any(len(vector) != self.dimensions for vector in self.vectors):
            raise ValueError("embedding vector dimension does not match configured dimension")
        return self


class KnowledgeChunk(RAGModel):
    id: UUID
    organization_id: UUID
    document_id: UUID
    document_version: int
    source_type: DocumentSourceType
    source_reference: str
    title: str
    sequence: int
    parent_id: UUID | None = None
    content: str
    section_path: list[str] = Field(default_factory=list)
    location: str | None = None
    content_kind: Literal["prose", "code", "sql", "schema", "structured"]
    metadata: dict[str, Any] = Field(default_factory=dict)
    content_hash: str
    embedding: list[float] | None = None
    embedding_model: str | None = None
    embedding_dimensions: int | None = None
    access_roles: list[str] = Field(default_factory=list)
    created_at: datetime

    @model_validator(mode="after")
    def embedding_contract(self) -> "KnowledgeChunk":
        if self.embedding is not None:
            if self.embedding_dimensions != len(self.embedding):
                raise ValueError("embedding_dimensions must match embedding length")
            if self.embedding_model is None:
                raise ValueError("embedded chunk must identify its model")
        return self


class RetrievalCandidate(RAGModel):
    chunk: KnowledgeChunk
    retrieval_method: Literal["dense", "sparse", "hybrid", "reranked", "mmr"]
    dense_rank: int | None = None
    sparse_rank: int | None = None
    dense_score: float | None = None
    sparse_score: float | None = None
    sparse_coverage: float | None = Field(default=None, ge=0, le=1)
    reranker_score: float | None = None
    fusion_score: float | None = None
    final_rank: int = Field(ge=1)


class RetrievedKnowledge(RAGModel):
    evidence_handle: str = Field(pattern=r"^rk_[0-9a-f]{24}$")
    document_id: UUID
    document_version: int
    chunk_id: UUID
    parent_chunk_id: UUID | None = None
    source_type: DocumentSourceType
    source_reference: str
    title: str
    section_path: list[str]
    location: str | None
    content: str
    retrieval_method: Literal["dense", "sparse", "hybrid", "reranked", "mmr"]
    dense_rank: int | None = None
    sparse_rank: int | None = None
    dense_score: float | None = None
    sparse_score: float | None = None
    reranker_score: float | None = None
    final_rank: int = Field(ge=1)
    retrieved_at: datetime
    distinction: Literal["historical_knowledge"] = "historical_knowledge"


RetrievalStrategy = Literal[
    "dense",
    "sparse",
    "hybrid",
    "hybrid_reranked",
    "hybrid_mmr",
    "hybrid_reranked_mmr",
]


class RetrievalTrace(RAGModel):
    original_query: str
    transformed_queries: list[str]
    strategy: RetrievalStrategy
    tenant_id: UUID
    candidate_count: int
    final_count: int
    dense_latency_ms: float | None = None
    sparse_latency_ms: float | None = None
    rerank_latency_ms: float | None = None
    total_latency_ms: float
    empty: bool
    rerank_failed: bool = False
    relevance_filtered_count: int = Field(default=0, ge=0)
    error_categories: list[str] = Field(default_factory=list)
    executed_components: list[str] = Field(default_factory=list)


class RetrievalResponse(RAGModel):
    records: list[RetrievedKnowledge]
    trace: RetrievalTrace


class RetrievalFilter(RAGModel):
    source_types: list[DocumentSourceType] = Field(default_factory=list)
    pipeline_identifier: str | None = None
    dataset_identifier: str | None = None
    schema_identifier: str | None = None
    allowed_roles: list[str] = Field(default_factory=list)


class RAGClaimScore(RAGModel):
    claim_id: str
    cited_evidence_handles: list[str]
    supported_relevant: bool
