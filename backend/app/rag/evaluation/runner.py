"""Deterministic retrieval strategy comparison using a test-only hash embedder."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid5

from sqlalchemy import delete

from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProvider, EmbeddingProviderError
from app.rag.embeddings.providers.deterministic_test import DeterministicTestEmbeddingProvider
from app.rag.evaluation.loader import RAGEvaluationDataError, load_retrieval_dataset
from app.rag.evaluation.metrics import (
    average_precision,
    hit_rate_at_k,
    ndcg_at_k,
    percentile,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from app.rag.evaluation.schemas import (
    QueryMetrics,
    RAGEvaluationReport,
    RetrievalDataset,
    RetrievalQuery,
    SplitStrategyMetrics,
    StrategyMetrics,
)
from app.rag.retrieval.dense import dense_rank
from app.rag.retrieval.hybrid import passes_relevance_threshold, reciprocal_rank_fusion
from app.rag.retrieval.mmr import select_mmr
from app.rag.retrieval.sparse import lexical_score, sparse_rank
from app.rag.schemas import KnowledgeChunk, RetrievalCandidate

_NAMESPACE = UUID("c4d389cc-03ae-47ee-b19f-2d1ad038d9a1")
STRATEGIES = (
    "dense",
    "sparse",
    "hybrid",
    "hybrid_reranked",
    "hybrid_mmr",
    "hybrid_reranked_mmr",
)


def _execution_environment() -> dict[str, str]:
    return {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "system": platform.system(),
        "machine": platform.machine(),
    }


def _fixture_components(strategy: str, *, reranker_enabled: bool) -> list[str]:
    if strategy in {"dense", "sparse"}:
        return [strategy]
    components = ["dense", "sparse", "rrf"]
    if strategy in {"hybrid_reranked", "hybrid_reranked_mmr"} and reranker_enabled:
        components.append("reranker")
    if strategy in {"hybrid_mmr", "hybrid_reranked_mmr"}:
        components.append("mmr")
    return components


class _DeterministicReranker:
    async def rerank(self, query, candidates, *, top_n):
        scored = [
            (
                candidate,
                lexical_score(query, candidate.chunk.content, candidate.chunk.title)
                + (candidate.dense_score or 0.0),
            )
            for candidate in candidates
        ]
        scored.sort(key=lambda item: (-item[1], str(item[0].chunk.id)))
        return scored[:top_n]


def _id(value: str) -> UUID:
    return uuid5(_NAMESPACE, value)


def _build_chunks(
    dataset: RetrievalDataset,
    vectors: list[list[float]],
    model_name: str,
    dimensions: int,
) -> tuple[list[KnowledgeChunk], dict[UUID, str]]:
    org_ids = {_id(f"tenant:{item.tenant_key}") for item in dataset.queries}
    documents = dataset.documents
    chunks: list[KnowledgeChunk] = []
    id_lookup: dict[UUID, str] = {}
    timestamp = datetime(2025, 1, 1, tzinfo=UTC)
    for document, vector in zip(documents, vectors, strict=True):
        chunk_uuid = _id(f"chunk:{document.chunk_id}")
        id_lookup[chunk_uuid] = document.chunk_id
        chunks.append(
            KnowledgeChunk(
                id=chunk_uuid,
                organization_id=_id(f"tenant:{document.tenant_key}"),
                document_id=_id(f"document:{document.document_id}"),
                document_version=1,
                source_type=document.source_type,
                source_reference=document.document_id,
                title=document.title,
                sequence=0,
                content=document.content,
                content_kind="prose",
                metadata=document.metadata,
                content_hash=hashlib.sha256(document.content.encode()).hexdigest(),
                embedding=vector,
                embedding_model=model_name,
                embedding_dimensions=dimensions,
                created_at=timestamp,
            )
        )
    if not chunks or not org_ids:
        raise ValueError("retrieval dataset requires documents and tenant queries")
    return chunks, id_lookup


def _fixture_rerank(query: str, candidates: list[RetrievalCandidate], top_k: int):
    scored = [
        (
            candidate,
            lexical_score(
                query,
                candidate.chunk.content,
                candidate.chunk.title,
                metadata=candidate.chunk.metadata,
            )
            + (candidate.dense_score or 0.0),
        )
        for candidate in candidates
    ]
    scored.sort(key=lambda item: (-item[1], str(item[0].chunk.id)))
    return [
        candidate.model_copy(
            update={"retrieval_method": "reranked", "reranker_score": score, "final_rank": rank}
        )
        for rank, (candidate, score) in enumerate(scored[:top_k], 1)
    ]


def _relevant_candidates(
    candidates: list[RetrievalCandidate], config: RAGConfig, *, dense_only_min: bool = False
) -> list[RetrievalCandidate]:
    return [
        candidate
        for candidate in candidates
        if passes_relevance_threshold(
            candidate,
            min_dense_score=config.min_dense_score,
            strong_dense_score=config.strong_dense_score,
            min_sparse_score=config.min_sparse_score,
            strong_sparse_score=config.strong_sparse_score,
            min_sparse_coverage=config.min_sparse_coverage,
            dense_only_min=dense_only_min,
        )
    ]


def _strategy_candidates(
    strategy: str,
    query: RetrievalQuery,
    chunks: list[KnowledgeChunk],
    query_vector: list[float],
    top_k: int,
    config: RAGConfig | None = None,
) -> list[RetrievalCandidate]:
    effective_config = config or RAGConfig()
    tenant_chunks = [
        item for item in chunks if item.organization_id == _id(f"tenant:{query.tenant_key}")
    ]
    dense = dense_rank(tenant_chunks, query_vector, top_k=max(top_k, 30))
    sparse = sparse_rank(tenant_chunks, query.query, top_k=max(top_k, 30))
    if strategy == "dense":
        ranked = _relevant_candidates(dense, effective_config, dense_only_min=True)
    elif strategy == "sparse":
        ranked = _relevant_candidates(sparse, effective_config)
    else:
        ranked = _relevant_candidates(
            reciprocal_rank_fusion(dense, sparse, top_k=max(top_k, 30)),
            effective_config,
        )
        if strategy in {"hybrid_reranked", "hybrid_reranked_mmr"}:
            ranked = _fixture_rerank(query.query, ranked, max(top_k, 30))
        if strategy in {"hybrid_mmr", "hybrid_reranked_mmr"}:
            ranked = select_mmr(
                ranked,
                top_k=max(top_k, 30),
                lambda_mult=effective_config.mmr_lambda,
                duplicate_similarity_threshold=effective_config.duplicate_similarity_threshold,
            )
    return ranked[:top_k]


def _sufficient(strategy: str, ranked: list[RetrievalCandidate]) -> bool:
    del strategy
    return bool(ranked)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _summarize_queries(
    query_results: list[QueryMetrics],
    labelled: list[QueryMetrics],
    latencies_ms: list[float],
    *,
    measure_latency: bool,
) -> dict[str, float | None]:
    return {
        "precision_at_k": _mean([item.precision_at_k for item in query_results]),
        "recall_at_k": _mean([item.recall_at_k for item in query_results]),
        "mrr": _mean([item.reciprocal_rank for item in query_results]),
        "ndcg_at_k": _mean([item.ndcg_at_k for item in query_results]),
        "hit_rate_at_k": _mean([item.hit_rate_at_k for item in query_results]),
        "mean_average_precision": _mean([item.average_precision for item in labelled]),
        "context_relevance": _mean([item.context_relevance for item in query_results]),
        "context_coverage": _mean([item.context_coverage for item in query_results]),
        "duplicate_retrieval_rate": _mean(
            [item.duplicate_retrieval_rate for item in query_results]
        ),
        "source_diversity": _mean([item.source_diversity for item in query_results]),
        "retrieval_failure_rate": _mean([float(item.retrieval_failed) for item in query_results]),
        "insufficient_knowledge_accuracy": _mean(
            [float(item.insufficient_knowledge_correct) for item in query_results]
        ),
        "tenant_filter_correctness": _mean(
            [float(item.tenant_filter_correct) for item in query_results]
        ),
        "mean_retrieval_latency_ms": _mean(latencies_ms) if measure_latency else None,
        "p95_retrieval_latency_ms": (percentile(latencies_ms, 95) if measure_latency else None),
    }


def _split_results(
    dataset: RetrievalDataset,
    strategy: str,
    query_results: list[QueryMetrics],
    latencies_ms: list[float],
    *,
    measure_latency: bool,
) -> list[SplitStrategyMetrics]:
    results: list[SplitStrategyMetrics] = []
    for split in ("dev", "heldout"):
        indices = [index for index, query in enumerate(dataset.queries) if query.split == split]
        if not indices:
            continue
        subset = [query_results[index] for index in indices]
        labelled = [
            query_results[index] for index in indices if dataset.queries[index].relevant_chunks
        ]
        subset_latencies = [latencies_ms[index] for index in indices]
        results.append(
            SplitStrategyMetrics(
                split=split,
                strategy=strategy,  # type: ignore[arg-type]
                query_count=len(subset),
                **_summarize_queries(
                    subset,
                    labelled,
                    subset_latencies,
                    measure_latency=measure_latency,
                ),
            )
        )
    return results


def _query_metrics(
    strategy: str,
    query: RetrievalQuery,
    ranked: list[RetrievalCandidate],
    id_lookup: dict[UUID, str],
    top_k: int,
    executed_components: list[str] | None = None,
) -> QueryMetrics:
    ids = [id_lookup[item.chunk.id] for item in ranked]
    grades = {item.chunk_id: item.relevance_grade for item in query.relevant_chunks}
    relevant = set(grades)
    detected = not _sufficient(strategy, ranked)
    duplicate_count = len(ids) - len({item.chunk.content_hash for item in ranked})
    return QueryMetrics(
        query_id=query.query_id,
        split=query.split,
        precision_at_k=precision_at_k(ids, relevant, top_k),
        recall_at_k=recall_at_k(ids, relevant, top_k),
        reciprocal_rank=reciprocal_rank(ids, relevant),
        ndcg_at_k=ndcg_at_k(ids, grades, top_k),
        hit_rate_at_k=hit_rate_at_k(ids, relevant, top_k),
        average_precision=average_precision(ids, relevant),
        context_relevance=sum(grades.get(item, 0) for item in ids) / (3 * top_k),
        context_coverage=recall_at_k(ids, relevant, top_k),
        duplicate_retrieval_rate=duplicate_count / len(ids) if ids else 0.0,
        source_diversity=(
            len({item.chunk.document_id for item in ranked}) / len(ranked) if ranked else 0.0
        ),
        retrieval_failed=not ranked and not query.insufficient_knowledge,
        insufficient_knowledge_expected=query.insufficient_knowledge,
        insufficient_knowledge_detected=detected,
        insufficient_knowledge_correct=detected == query.insufficient_knowledge,
        tenant_filter_correct=all(
            item.chunk.organization_id == _id(f"tenant:{query.tenant_key}") for item in ranked
        ),
        retrieved_chunk_ids=ids,
        missing_relevant_chunk_ids=sorted(relevant - set(ids)),
        executed_components=executed_components or [],
    )


async def evaluate_dataset(
    dataset: RetrievalDataset,
    *,
    top_k: int = 5,
    evaluated_at: datetime | None = None,
    measure_latency: bool = False,
    embedder: EmbeddingProvider | None = None,
) -> RAGEvaluationReport:
    """Run the synthetic in-memory fixture comparison.

    This function intentionally does not implement the production retrieval
    path. It is only for deterministic fixture analysis and is always labelled
    as a test-double evaluation. Live evaluation must use the PostgreSQL
    production path (``evaluate_live_dataset``), which calls RetrievalService.
    """
    if top_k < 1:
        raise ValueError("top_k must be positive")
    config = RAGConfig()
    if embedder is not None and not isinstance(embedder, DeterministicTestEmbeddingProvider):
        raise ValueError(
            "fixture evaluation only supports the deterministic test embedder; "
            "use evaluate_live_dataset for a configured embedding provider"
        )
    embedder = embedder or DeterministicTestEmbeddingProvider()
    vectors = (await embedder.embed_documents([item.content for item in dataset.documents])).vectors
    chunks, id_lookup = _build_chunks(dataset, vectors, embedder.model_name, embedder.dimensions)
    query_vectors = {
        item.query_id: await embedder.embed_query(item.query) for item in dataset.queries
    }
    strategy_results: list[StrategyMetrics] = []
    split_results: list[SplitStrategyMetrics] = []
    for strategy in STRATEGIES:
        query_results: list[QueryMetrics] = []
        latencies_ms: list[float] = []
        for query in dataset.queries:
            started = time.perf_counter()
            ranked = _strategy_candidates(
                strategy, query, chunks, query_vectors[query.query_id], top_k, config
            )
            latencies_ms.append(max(0.0, (time.perf_counter() - started) * 1_000))
            query_results.append(
                _query_metrics(
                    strategy,
                    query,
                    ranked,
                    id_lookup,
                    top_k,
                    _fixture_components(strategy, reranker_enabled=True),
                )
            )
        labelled = [
            item
            for item, query in zip(query_results, dataset.queries, strict=True)
            if query.relevant_chunks
        ]
        strategy_results.append(
            StrategyMetrics(
                strategy=strategy,
                query_count=len(query_results),
                **_summarize_queries(
                    query_results, labelled, latencies_ms, measure_latency=measure_latency
                ),
                executed_components=_fixture_components(strategy, reranker_enabled=True),
                per_query=query_results,
            )
        )
        split_results.extend(
            _split_results(
                dataset,
                strategy,
                query_results,
                latencies_ms,
                measure_latency=measure_latency,
            )
        )
    return RAGEvaluationReport(
        evaluation_mode="deterministic_test_double",
        embedding_provider_kind="synthetic_test_double",
        embedding_is_synthetic=True,
        dataset_version=dataset.dataset_version,
        evaluated_at=evaluated_at or datetime.now(UTC),
        top_k=top_k,
        embedding_model=embedder.model_name,
        reranker_model="deterministic-fixture-reranker-v1",
        retrieval_configuration={
            "embedding_provider": "deterministic_test",
            "path": "in_memory_fixture_not_production",
            "rrf_k": config.hybrid_rrf_k,
            "dense_weight": config.dense_weight,
            "sparse_weight": config.sparse_weight,
            "mmr_lambda": config.mmr_lambda,
            "min_dense_score": config.min_dense_score,
            "strong_dense_score": config.strong_dense_score,
            "min_sparse_score": config.min_sparse_score,
            "strong_sparse_score": config.strong_sparse_score,
            "min_sparse_coverage": config.min_sparse_coverage,
            "metadata_identifier_boost": True,
            "tenant_filter_before_retrieval": True,
        },
        execution_environment=_execution_environment(),
        query_count=len(dataset.queries),
        failed_query_ids=[
            item.query_id
            for strategy in strategy_results
            for item in strategy.per_query
            if item.retrieval_failed
        ],
        weak_query_ids=sorted(
            {
                item.query_id
                for strategy in strategy_results
                for item in strategy.per_query
                if item.missing_relevant_chunk_ids or not item.insufficient_knowledge_correct
            }
        ),
        strategies=strategy_results,
        split_results=split_results,
    )


async def _evaluate_production_dataset(
    dataset: RetrievalDataset,
    session,
    *,
    config: RAGConfig,
    embedder: EmbeddingProvider,
    reranker,
    reranker_model: str | None,
    evaluation_mode: str,
    embedding_provider_kind: str,
    top_k: int = 5,
    evaluated_at: datetime | None = None,
    measure_latency: bool = False,
) -> RAGEvaluationReport:
    """Evaluate through the real IngestionService, repository, and RetrievalService."""
    from app.models.identity import Organization
    from app.models.knowledge import KnowledgeDocument
    from app.rag.indexing.repository import KnowledgeRepository
    from app.rag.ingestion.pipeline import IngestionService
    from app.rag.retrieval.service import RetrievalService
    from app.rag.schemas import KnowledgeDocumentInput, RetrievalFilter

    if top_k < 1:
        raise ValueError("top_k must be positive")
    if config.embedding_model and embedder.model_name != config.embedding_model:
        raise ValueError("embedding provider model does not match production configuration")
    if config.embedding_model and embedder.dimensions != config.embedding_dimensions:
        raise ValueError("embedding provider dimensions do not match production configuration")
    run_key = uuid5(_NAMESPACE, f"postgres-eval:{datetime.now(UTC).isoformat()}:{id(session)}")
    tenant_keys = sorted({item.tenant_key for item in dataset.documents})
    organizations = {
        key: Organization(
            name=f"RAG evaluation {key} {run_key.hex[:8]}",
            slug=f"rag-eval-{run_key.hex[:12]}-{index}",
        )
        for index, key in enumerate(tenant_keys)
    }
    session.add_all(organizations.values())
    await session.flush()
    await session.commit()
    org_ids = {key: row.id for key, row in organizations.items()}
    id_state = {"prefix": "", "counter": 0}

    def _stable_id() -> UUID:
        id_state["counter"] += 1
        return uuid5(
            _NAMESPACE,
            f"postgres-eval:{dataset.dataset_version}:{id_state['prefix']}:{id_state['counter']}",
        )

    # Stable row IDs keep UUID tie-breaks identical across repeated benchmark runs.
    repository = KnowledgeRepository(session, id_factory=_stable_id)
    ingestion = IngestionService(repository, config=config, embedder=embedder)
    retrieval = RetrievalService(repository, config=config, embedder=embedder, reranker=reranker)
    source_to_chunk: dict[str, str] = {}
    org_to_key = {value: key for key, value in org_ids.items()}
    try:
        for document in dataset.documents:
            id_state["prefix"] = f"{document.tenant_key}:{document.chunk_id}"
            id_state["counter"] = 0
            source_reference = f"rag-eval:{run_key.hex}:{document.chunk_id}"
            outcome = await ingestion.ingest(
                KnowledgeDocumentInput(
                    organization_id=org_ids[document.tenant_key],
                    source_type=document.source_type,
                    source_reference=source_reference,
                    title=document.title,
                    content=document.content,
                    media_type="text/plain",
                    metadata=document.metadata,
                )
            )
            if outcome.status not in {"ingested", "unchanged"}:
                raise RuntimeError(f"evaluation document ingestion failed: {document.chunk_id}")
            source_to_chunk[source_reference] = document.chunk_id

        strategy_results: list[StrategyMetrics] = []
        split_results: list[SplitStrategyMetrics] = []
        for strategy in STRATEGIES:
            per_query: list[QueryMetrics] = []
            latencies_ms: list[float] = []
            observed_components: list[str] = []
            for query in dataset.queries:
                started = time.perf_counter()
                result = await retrieval.retrieve(
                    org_ids[query.tenant_key],
                    query.query,
                    strategy=strategy,
                    filters=RetrievalFilter(allowed_roles=["owner"]),
                    top_k=top_k,
                )
                latencies_ms.append(max(0.0, (time.perf_counter() - started) * 1_000))
                if not observed_components:
                    observed_components = list(result.trace.executed_components)
                mapped = [source_to_chunk[item.source_reference] for item in result.records]
                grades = {item.chunk_id: item.relevance_grade for item in query.relevant_chunks}
                relevant = set(grades)
                insufficient_detected = not bool(result.records)
                per_query.append(
                    QueryMetrics(
                        query_id=query.query_id,
                        split=query.split,
                        precision_at_k=precision_at_k(mapped, relevant, top_k),
                        recall_at_k=recall_at_k(mapped, relevant, top_k),
                        reciprocal_rank=reciprocal_rank(mapped, relevant),
                        ndcg_at_k=ndcg_at_k(mapped, grades, top_k),
                        hit_rate_at_k=hit_rate_at_k(mapped, relevant, top_k),
                        average_precision=average_precision(mapped, relevant),
                        context_relevance=sum(grades.get(item, 0) for item in mapped) / (3 * top_k),
                        context_coverage=recall_at_k(mapped, relevant, top_k),
                        duplicate_retrieval_rate=(
                            (len(mapped) - len(set(mapped))) / len(mapped) if mapped else 0.0
                        ),
                        source_diversity=(
                            len({item.document_id for item in result.records}) / len(result.records)
                            if result.records
                            else 0.0
                        ),
                        retrieval_failed=not result.records and not query.insufficient_knowledge,
                        insufficient_knowledge_expected=query.insufficient_knowledge,
                        insufficient_knowledge_detected=insufficient_detected,
                        insufficient_knowledge_correct=(
                            insufficient_detected == query.insufficient_knowledge
                        ),
                        tenant_filter_correct=all(
                            org_to_key[result.trace.tenant_id] == query.tenant_key
                            and item.source_reference in source_to_chunk
                            for item in result.records
                        ),
                        retrieved_chunk_ids=mapped,
                        missing_relevant_chunk_ids=sorted(relevant - set(mapped)),
                        executed_components=list(result.trace.executed_components),
                    )
                )
            labelled = [
                metrics
                for metrics, query in zip(per_query, dataset.queries, strict=True)
                if query.relevant_chunks
            ]
            strategy_results.append(
                StrategyMetrics(
                    strategy=strategy,  # type: ignore[arg-type]
                    query_count=len(per_query),
                    **_summarize_queries(
                        per_query, labelled, latencies_ms, measure_latency=measure_latency
                    ),
                    executed_components=observed_components,
                    per_query=per_query,
                )
            )
            split_results.extend(
                _split_results(
                    dataset,
                    strategy,
                    per_query,
                    latencies_ms,
                    measure_latency=measure_latency,
                )
            )
        return RAGEvaluationReport(
            evaluation_mode=evaluation_mode,  # type: ignore[arg-type]
            embedding_provider_kind=embedding_provider_kind,  # type: ignore[arg-type]
            embedding_is_synthetic=embedding_provider_kind == "synthetic_test_double",
            dataset_version=dataset.dataset_version,
            evaluated_at=evaluated_at or datetime.now(UTC),
            top_k=top_k,
            embedding_model=embedder.model_name,
            reranker_model=reranker_model,
            retrieval_configuration={
                "storage": "postgresql",
                "path": "IngestionService+KnowledgeRepository+RetrievalService",
                "embedding_provider": (
                    "deterministic_test"
                    if embedding_provider_kind == "synthetic_test_double"
                    else "configured"
                ),
                "dense_batch_size": config.dense_batch_size,
                "rrf_k": config.hybrid_rrf_k,
                "dense_weight": config.dense_weight,
                "sparse_weight": config.sparse_weight,
                "mmr_lambda": config.mmr_lambda,
                "min_dense_score": config.min_dense_score,
                "strong_dense_score": config.strong_dense_score,
                "min_sparse_score": config.min_sparse_score,
                "strong_sparse_score": config.strong_sparse_score,
                "min_sparse_coverage": config.min_sparse_coverage,
                "metadata_identifier_boost": True,
            },
            execution_environment=_execution_environment(),
            query_count=len(dataset.queries),
            failed_query_ids=[
                item.query_id
                for strategy in strategy_results
                for item in strategy.per_query
                if item.retrieval_failed
            ],
            weak_query_ids=sorted(
                {
                    item.query_id
                    for strategy in strategy_results
                    for item in strategy.per_query
                    if item.missing_relevant_chunk_ids or not item.insufficient_knowledge_correct
                }
            ),
            strategies=strategy_results,
            split_results=split_results,
        )
    finally:
        await session.rollback()
        await session.execute(
            delete(KnowledgeDocument).where(
                KnowledgeDocument.organization_id.in_(list(org_ids.values()))
            )
        )
        await session.execute(
            delete(Organization).where(Organization.id.in_(list(org_ids.values())))
        )
        await session.commit()


async def evaluate_postgres_dataset(
    dataset: RetrievalDataset,
    session,
    *,
    top_k: int = 5,
    evaluated_at: datetime | None = None,
    measure_latency: bool = False,
    embedder: EmbeddingProvider | None = None,
) -> RAGEvaluationReport:
    """Exercise PostgreSQL production retrieval path with deterministic test doubles."""
    if embedder is not None and not isinstance(embedder, DeterministicTestEmbeddingProvider):
        raise ValueError(
            "postgres test-double evaluation only supports the deterministic test embedder; "
            "use evaluate_live_dataset for a configured embedding provider"
        )
    active_embedder = embedder or DeterministicTestEmbeddingProvider()
    config = RAGConfig(
        enabled=True,
        embedding_model=active_embedder.model_name,
        embedding_dimensions=active_embedder.dimensions,
        dense_batch_size=128,
        sparse_candidate_limit=100,
        retrieval_top_k=top_k,
        reranker_enabled=True,
        reranker_top_n=max(top_k, 30),
    )
    return await _evaluate_production_dataset(
        dataset,
        session,
        config=config,
        embedder=active_embedder,
        reranker=_DeterministicReranker(),
        reranker_model="deterministic-test-reranker-v1",
        evaluation_mode="postgres_production_path_test_double",
        embedding_provider_kind="synthetic_test_double",
        top_k=top_k,
        evaluated_at=evaluated_at,
        measure_latency=measure_latency,
    )


async def evaluate_live_dataset(
    dataset: RetrievalDataset,
    session,
    *,
    settings=None,
    top_k: int = 5,
    evaluated_at: datetime | None = None,
    measure_latency: bool = False,
) -> RAGEvaluationReport:
    """Evaluate live retrieval through production configuration and RetrievalService."""
    from app.config import get_settings
    from app.rag.service import build_embedding_provider, build_reranker, rag_config_from_settings

    current = settings or get_settings()
    config = rag_config_from_settings(current)
    if not config.enabled:
        raise ValueError("RAG must be enabled for live evaluation")
    embedder = build_embedding_provider(current)
    reranker = build_reranker(config)
    return await _evaluate_production_dataset(
        dataset,
        session,
        config=config,
        embedder=embedder,
        reranker=reranker,
        reranker_model=config.reranker_model if config.reranker_enabled else None,
        evaluation_mode="postgres_production_path_live_embedding_provider",
        embedding_provider_kind="configured_provider",
        top_k=top_k,
        evaluated_at=evaluated_at,
        measure_latency=measure_latency,
    )


def _summary_row(item: StrategyMetrics | SplitStrategyMetrics) -> str:
    latency = (
        f"{item.mean_retrieval_latency_ms:.2f}"
        if item.mean_retrieval_latency_ms is not None
        else "n/a"
    )
    return (
        f"{item.strategy:<20} {item.precision_at_k:.3f}  {item.recall_at_k:.3f}  "
        f"{item.mrr:.3f}  {item.ndcg_at_k:.3f}  {item.hit_rate_at_k:.3f}  "
        f"{item.mean_average_precision:.3f}  {item.insufficient_knowledge_accuracy:.3f}  "
        f"{item.tenant_filter_correctness:.3f}  {latency}"
    )


def render_summary(report: RAGEvaluationReport) -> str:
    lines = [
        f"DataSentinel RAG evaluation {report.evaluator_version} / {report.dataset_version}",
        f"Mode: {report.evaluation_mode}; queries: {report.query_count}; top-k: {report.top_k}",
        f"Embedding: {report.embedding_model}; reranker: {report.reranker_model}",
        "strategy             P@k    R@k    MRR    nDCG   Hit    MAP    insuff  tenant  lat_ms",
    ]
    lines.extend(_summary_row(item) for item in report.strategies)
    for split in ("dev", "heldout"):
        rows = [item for item in report.split_results if item.split == split]
        if not rows:
            continue
        lines.extend(
            [
                "",
                f"split: {split}",
                (
                    "strategy             P@k    R@k    MRR    nDCG   Hit    MAP    insuff  "
                    "tenant  lat_ms"
                ),
            ]
        )
        lines.extend(_summary_row(item) for item in rows)
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    default_path = Path(__file__).resolve().parent / "datasets" / "v1" / "retrieval.json"
    parser = argparse.ArgumentParser(description="Compare deterministic RAG retrieval strategies.")
    parser.add_argument("--dataset", type=Path, default=default_path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--evaluated-at")
    parser.add_argument(
        "--measure-latency",
        action="store_true",
        help="record wall-clock retrieval latency (makes reports non-reproducible)",
    )
    parser.add_argument(
        "--mode",
        choices=("fixture", "postgres", "live"),
        default="fixture",
        help=(
            "fixture uses in-memory ranking (synthetic); postgres uses the production "
            "RetrievalService with test doubles; live uses production configuration "
            "and RetrievalService with configured embedding credentials"
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        dataset = load_retrieval_dataset(args.dataset)
        timestamp = datetime.fromisoformat(args.evaluated_at) if args.evaluated_at else None
        if args.mode == "postgres":
            from app.db.session import SessionLocal

            async def run_postgres() -> RAGEvaluationReport:
                async with SessionLocal() as session:
                    return await evaluate_postgres_dataset(
                        dataset,
                        session,
                        top_k=args.top_k,
                        evaluated_at=timestamp,
                        measure_latency=args.measure_latency,
                    )

            report = asyncio.run(run_postgres())
        elif args.mode == "live":
            from app.config import get_settings
            from app.db.session import SessionLocal

            settings = get_settings()

            async def run_live() -> RAGEvaluationReport:
                async with SessionLocal() as session:
                    return await evaluate_live_dataset(
                        dataset,
                        session,
                        settings=settings,
                        top_k=args.top_k,
                        evaluated_at=timestamp,
                        measure_latency=args.measure_latency,
                    )

            report = asyncio.run(run_live())
        else:
            report = asyncio.run(
                evaluate_dataset(
                    dataset,
                    top_k=args.top_k,
                    evaluated_at=timestamp,
                    measure_latency=args.measure_latency,
                )
            )
        serialized = json.dumps(report.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
        summary = render_summary(report)
        if args.summary:
            args.summary.parent.mkdir(parents=True, exist_ok=True)
            args.summary.write_text(summary + "\n", encoding="utf-8")
        print(summary)
        print(f"RAG evaluation report: {args.output}")
        return 0
    except (RAGEvaluationDataError, ValueError, OSError, EmbeddingProviderError) as exc:
        print(f"RAG evaluation failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
