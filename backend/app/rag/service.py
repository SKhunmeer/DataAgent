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


def build_reranker(config: RAGConfig) -> CompatibleHttpReranker | None:
    """Build the configured reranker adapter or return None when disabled."""
    if not config.reranker_enabled:
        return None
    if not (config.reranker_url and config.reranker_api_key and config.reranker_model):
        raise RetrievalError("reranker_configuration_missing")
    return CompatibleHttpReranker(
        config.reranker_url,
        config.reranker_api_key,
        config.reranker_model,
        config.reranker_timeout_seconds,
    )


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
    return RetrievalService(
        KnowledgeRepository(session),
        config=config,
        embedder=embedder,
        reranker=build_reranker(config),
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


MAX_INVESTIGATION_QUERY_CHARS = 512
MAX_INVESTIGATION_QUERY_TERMS = 48
_UNINFORMATIVE_ERROR_TYPES = frozenset(
    {"", "error", "error_message", "exception", "failure", "unknown"}
)


def _deduplicate_query_terms(parts: list[str], *, max_terms: int) -> str:
    """Keep first occurrence of each case-insensitive token, preserving identifiers."""
    seen: set[str] = set()
    tokens: list[str] = []
    for part in parts:
        for token in part.split():
            key = token.casefold()
            if key in seen:
                continue
            seen.add(key)
            tokens.append(token)
            if len(tokens) >= max_terms:
                return " ".join(tokens)[:MAX_INVESTIGATION_QUERY_CHARS].rstrip()
    return " ".join(tokens)[:MAX_INVESTIGATION_QUERY_CHARS].rstrip()


def investigation_retrieval_query(context: InvestigationContext) -> str:
    """Build a short, focused retrieval query from observed failure facts.

    The original InvestigationContext stays unchanged and is preserved
    separately as the investigation context. Only error types, actual error
    messages, failed task and pipeline names, and technical identifiers from
    those messages are used for retrieval. Titles, descriptions, task IDs,
    status labels, and other metadata are excluded unless no structured error
    fact exists.
    """
    projected = project_investigation_context(context).model_input
    parts: list[str] = []
    has_failure_detail = False
    for item in projected.errors.items[:8]:
        error_type = str(item.get("error_type", "")).strip()
        if error_type and error_type.casefold() not in _UNINFORMATIVE_ERROR_TYPES:
            parts.append(error_type)
            has_failure_detail = True
        message = str(item.get("message", "")).strip()
        if message:
            parts.append(message)
            has_failure_detail = True
        classification = str(item.get("classification", "")).strip()
        if classification and message:
            parts.append(classification)
    for item in projected.failed_tasks.items[:8]:
        if item.get("failed") is False or item.get("status") == "success":
            continue
        task_name = str(item.get("task_name", "")).strip()
        if task_name:
            parts.append(task_name)
            has_failure_detail = True
    for item in projected.pipeline.items[:3]:
        name = str(item.get("name", "")).strip()
        if name:
            parts.append(name)
            has_failure_detail = True
    if not has_failure_detail:
        parts = []
        fallback = str(projected.incident.get("description", "")).strip()
        if fallback:
            parts.append(fallback)
    deduplicated = list(dict.fromkeys(part for part in parts if part))
    return _deduplicate_query_terms(deduplicated, max_terms=MAX_INVESTIGATION_QUERY_TERMS)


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
