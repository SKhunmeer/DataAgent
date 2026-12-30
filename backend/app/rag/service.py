"""RAG construction and safe retrieval boundary for authorized incident contexts."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.observability.metrics import metrics
from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProviderError
from app.rag.embeddings.providers.openai_compatible import OpenAICompatibleEmbeddingProvider
from app.rag.indexing.repository import KnowledgeRepository
from app.rag.ingestion.pipeline import IngestionService
from app.rag.retrieval.reranking import CompatibleHttpReranker
from app.rag.retrieval.service import RetrievalError, RetrievalService
from app.rag.schemas import RetrievalFilter, RetrievedKnowledge
from app.schemas.investigation import InvestigationContext
from app.schemas.investigation_model_input import project_investigation_context

logger = logging.getLogger("datasentinel.rag.service")

RetrievalStatus = Literal["not_requested", "available", "empty", "failed"]


@dataclass(frozen=True)
class InvestigationKnowledgeRetrieval:
    records: list[RetrievedKnowledge]
    status: RetrievalStatus
    error_category: str | None = None


def rag_config_from_settings(settings: Settings) -> RAGConfig:
    return RAGConfig(
        enabled=settings.rag_enabled,
        embedding_model=settings.rag_embedding_model,
        embedding_dimensions=settings.rag_embedding_dimensions,
        embedding_batch_size=settings.rag_embedding_batch_size,
        embedding_timeout_seconds=settings.rag_embedding_timeout_seconds,
        embedding_max_retries=settings.rag_embedding_max_retries,
        embedding_retry_backoff_seconds=settings.rag_embedding_retry_backoff_seconds,
        dense_batch_size=settings.rag_dense_batch_size,
        vector_backend=settings.rag_vector_backend,
        retrieval_top_k=settings.rag_retrieval_top_k,
        sparse_candidate_limit=settings.rag_sparse_candidate_limit,
        hybrid_rrf_k=settings.rag_rrf_k,
        dense_weight=settings.rag_dense_weight,
        sparse_weight=settings.rag_sparse_weight,
        min_dense_score=settings.rag_min_dense_score,
        strong_dense_score=settings.rag_strong_dense_score,
        min_sparse_score=settings.rag_min_sparse_score,
        strong_sparse_score=settings.rag_strong_sparse_score,
        min_sparse_coverage=settings.rag_min_sparse_coverage,
        mmr_lambda=settings.rag_mmr_lambda,
        duplicate_similarity_threshold=settings.rag_duplicate_similarity_threshold,
        reranker_enabled=settings.rag_reranker_enabled,
        reranker_url=settings.rag_reranker_url,
        reranker_api_key=settings.rag_reranker_api_key,
        reranker_model=settings.rag_reranker_model,
        reranker_timeout_seconds=settings.rag_reranker_timeout_seconds,
        reranker_top_n=settings.rag_reranker_top_n,
        context_token_budget=settings.rag_context_token_budget,
        tokenizer_model=settings.openai_model,
        max_document_bytes=settings.rag_max_document_bytes,
        max_chunk_chars=settings.rag_max_chunk_chars,
        chunk_overlap_chars=settings.rag_chunk_overlap_chars,
        max_parent_chars=settings.rag_max_parent_chars,
    )


def build_embedding_provider(settings: Settings | None = None):
    """Build the configured embedding adapter; missing credentials fail explicitly."""
    current = settings or get_settings()
    return OpenAICompatibleEmbeddingProvider(current)


def build_retrieval_service(
    session: AsyncSession, settings: Settings | None = None
) -> RetrievalService:
    current = settings or get_settings()
    config = rag_config_from_settings(current)
    if not config.enabled:
        raise RetrievalError("rag_disabled")
    embedder = (
        OpenAICompatibleEmbeddingProvider(current)
        if current.openai_api_key.strip() and config.embedding_model.strip()
        else None
    )
    reranker = None
    if config.reranker_enabled:
        if not (config.reranker_url and config.reranker_api_key and config.reranker_model):
            raise RetrievalError("reranker_configuration_missing")
        reranker = CompatibleHttpReranker(
            config.reranker_url,
            config.reranker_api_key,
            config.reranker_model,
            config.reranker_timeout_seconds,
        )
    return RetrievalService(
        KnowledgeRepository(session),
        config=config,
        embedder=embedder,
        reranker=reranker,
    )


def build_ingestion_service(
    session: AsyncSession, settings: Settings | None = None
) -> IngestionService:
    current = settings or get_settings()
    config = rag_config_from_settings(current)
    embedder = (
        OpenAICompatibleEmbeddingProvider(current)
        if current.openai_api_key.strip() and config.embedding_model.strip()
        else None
    )
    return IngestionService(KnowledgeRepository(session), config=config, embedder=embedder)


def investigation_retrieval_query(context: InvestigationContext) -> str:
    projected = project_investigation_context(context).model_input
    parts = [
        str(projected.incident.get("title", "")),
        str(projected.incident.get("description", "")),
    ]
    for item in projected.errors.items[:8]:
        parts.extend(str(item.get(key, "")) for key in ("error_type", "message", "classification"))
    for item in projected.failed_tasks.items[:8]:
        parts.extend(str(item.get(key, "")) for key in ("task_name", "task_id", "status"))
    for item in projected.pipeline.items[:3]:
        parts.extend(str(item.get(key, "")) for key in ("name", "orchestrator"))
    query = " ".join(part.strip() for part in parts if part and part.strip())
    return query[:4_000]


async def retrieve_for_investigation_detailed(
    session: AsyncSession,
    organization_id: UUID,
    context: InvestigationContext,
    *,
    allowed_roles: list[str],
    settings: Settings | None = None,
) -> InvestigationKnowledgeRetrieval:
    current = settings or get_settings()
    if not current.rag_enabled:
        return InvestigationKnowledgeRetrieval(records=[], status="not_requested")
    try:
        service = build_retrieval_service(session, current)
        result = await service.retrieve(
            organization_id,
            investigation_retrieval_query(context),
            strategy=(
                "hybrid_reranked"
                if service.embedder is not None and current.rag_reranker_enabled
                else "hybrid"
                if service.embedder is not None
                else "sparse"
            ),
            filters=RetrievalFilter(allowed_roles=allowed_roles),
        )
        return InvestigationKnowledgeRetrieval(
            records=result.records,
            status="available" if result.records else "empty",
        )
    except (RetrievalError, EmbeddingProviderError) as exc:
        metrics.incr("datasentinel_rag_integration_failures_total", category=exc.category)
        logger.warning(
            "Historical knowledge retrieval was unavailable; continuing without it",
            extra={"event": "rag.integration.unavailable", "category": exc.category},
        )
        return InvestigationKnowledgeRetrieval(
            records=[], status="failed", error_category=exc.category
        )
    except Exception as exc:
        metrics.incr("datasentinel_rag_integration_failures_total", category="internal_error")
        logger.warning(
            "Historical knowledge retrieval failed; continuing without it",
            extra={
                "event": "rag.integration.unavailable",
                "category": "internal_error",
                "exception_type": type(exc).__name__,
            },
        )
        return InvestigationKnowledgeRetrieval(
            records=[], status="failed", error_category="internal_error"
        )


async def retrieve_for_investigation(
    session: AsyncSession,
    organization_id: UUID,
    context: InvestigationContext,
    *,
    allowed_roles: list[str],
    settings: Settings | None = None,
) -> list[RetrievedKnowledge]:
    result = await retrieve_for_investigation_detailed(
        session,
        organization_id,
        context,
        allowed_roles=allowed_roles,
        settings=settings,
    )
    return result.records
