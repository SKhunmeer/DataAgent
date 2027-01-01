"""Versioned, separate contracts for retrieval benchmark data and reports."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.rag.evaluation import RAG_EVALUATOR_VERSION


class StrictRAGModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RetrievalDocument(StrictRAGModel):
    chunk_id: str = Field(min_length=1, max_length=160)
    document_id: str = Field(min_length=1, max_length=160)
    tenant_key: str = Field(min_length=1, max_length=100)
    source_type: str
    title: str
    content: str = Field(min_length=1, max_length=20_000)
    metadata: dict[str, str] = Field(default_factory=dict)


class RelevantChunk(StrictRAGModel):
    chunk_id: str
    document_id: str | None = Field(default=None, max_length=160)
    relevance_grade: int = Field(ge=1, le=3)
    rationale: str | None = Field(default=None, max_length=500)


class RetrievalQuery(StrictRAGModel):
    query_id: str
    category: str
    tenant_key: str
    query: str = Field(min_length=1, max_length=2_000)
    relevant_chunks: list[RelevantChunk] = Field(default_factory=list, max_length=30)
    insufficient_knowledge: bool = False
    technical_identifiers: list[str] = Field(default_factory=list)
    split: Literal["dev", "heldout"] | None = None

    @model_validator(mode="after")
    def insufficient_is_consistent(self) -> "RetrievalQuery":
        if self.insufficient_knowledge and self.relevant_chunks:
            raise ValueError("insufficient-knowledge query cannot have labelled relevant chunks")
        return self


class RetrievalDataset(StrictRAGModel):
    dataset_version: Literal["rag-v1", "rag-v2", "rag-v3", "rag-v4", "rag-v5"]
    documents: list[RetrievalDocument] = Field(min_length=1, max_length=10_000)
    queries: list[RetrievalQuery] = Field(min_length=10, max_length=1_000)


class QueryMetrics(StrictRAGModel):
    query_id: str
    split: Literal["dev", "heldout"] | None = None
    precision_at_k: float
    recall_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float
    hit_rate_at_k: float
    average_precision: float
    context_relevance: float
    context_coverage: float
    duplicate_retrieval_rate: float
    source_diversity: float
    retrieval_failed: bool
    insufficient_knowledge_expected: bool
    insufficient_knowledge_detected: bool
    insufficient_knowledge_correct: bool
    tenant_filter_correct: bool
    retrieved_chunk_ids: list[str]
    missing_relevant_chunk_ids: list[str]
    executed_components: list[str] = Field(default_factory=list)


RetrievalStrategyName = Literal[
    "dense",
    "sparse",
    "hybrid",
    "hybrid_reranked",
    "hybrid_mmr",
    "hybrid_reranked_mmr",
]


class StrategyMetrics(StrictRAGModel):
    strategy: RetrievalStrategyName
    query_count: int
    precision_at_k: float | None
    recall_at_k: float | None
    mrr: float | None
    ndcg_at_k: float | None
    hit_rate_at_k: float | None
    mean_average_precision: float | None
    context_relevance: float | None
    context_coverage: float | None
    duplicate_retrieval_rate: float | None
    source_diversity: float | None
    retrieval_failure_rate: float | None
    insufficient_knowledge_accuracy: float | None
    tenant_filter_correctness: float | None
    mean_retrieval_latency_ms: float | None = None
    p95_retrieval_latency_ms: float | None = None
    executed_components: list[str] = Field(default_factory=list)
    per_query: list[QueryMetrics]


class SplitStrategyMetrics(StrictRAGModel):
    split: Literal["dev", "heldout"]
    strategy: RetrievalStrategyName
    query_count: int
    precision_at_k: float | None
    recall_at_k: float | None
    mrr: float | None
    ndcg_at_k: float | None
    hit_rate_at_k: float | None
    mean_average_precision: float | None
    context_relevance: float | None
    context_coverage: float | None
    duplicate_retrieval_rate: float | None
    source_diversity: float | None
    retrieval_failure_rate: float | None
    insufficient_knowledge_accuracy: float | None
    tenant_filter_correctness: float | None
    mean_retrieval_latency_ms: float | None = None
    p95_retrieval_latency_ms: float | None = None


class RAGEvaluationReport(StrictRAGModel):
    report_version: Literal["rag-evaluation-report-v1"] = "rag-evaluation-report-v1"
    evaluation_mode: Literal[
        "deterministic_test_double",
        "postgres_production_path_test_double",
        "postgres_production_path_live_embedding_provider",
        "live_embedding_provider",
    ] = "deterministic_test_double"
    embedding_provider_kind: Literal["synthetic_test_double", "configured_provider"] = (
        "synthetic_test_double"
    )
    embedding_is_synthetic: bool = True
    dataset_version: str
    evaluator_version: str = RAG_EVALUATOR_VERSION
    evaluated_at: datetime
    top_k: int
    embedding_model: str
    reranker_model: str | None = None
    retrieval_configuration: dict[str, str | int | float | bool]
    execution_environment: dict[str, str] = Field(default_factory=dict)
    query_count: int
    failed_query_ids: list[str]
    weak_query_ids: list[str] = Field(default_factory=list)
    strategies: list[StrategyMetrics]
    split_results: list[SplitStrategyMetrics] = Field(default_factory=list)
    semantic_entailment_evaluated: bool = False
