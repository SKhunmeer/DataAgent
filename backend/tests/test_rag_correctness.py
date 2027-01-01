"""Regression tests for RAG query focus, hybrid policy, strategy dispatch, and evaluation."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProviderError
from app.rag.evaluation.loader import load_retrieval_dataset
from app.rag.evaluation.runner import (
    STRATEGIES,
    evaluate_dataset,
    evaluate_live_dataset,
)
from app.rag.retrieval.hybrid import passes_relevance_threshold, reciprocal_rank_fusion
from app.rag.retrieval.mmr import select_mmr
from app.rag.retrieval.service import RetrievalService
from app.rag.retrieval.sparse import lexical_coverage, lexical_score
from app.rag.schemas import (
    EmbeddingBatch,
    KnowledgeChunk,
    RetrievalCandidate,
    RetrievalFilter,
)
from app.rag.service import MAX_INVESTIGATION_QUERY_CHARS, investigation_retrieval_query
from app.schemas.investigation import InvestigationContext

ROOT = Path(__file__).resolve().parents[2]
V1_DATASET = ROOT / "backend/app/rag/evaluation/datasets/v1/retrieval.json"
V5_DATASET = ROOT / "backend/app/rag/evaluation/datasets/v5/retrieval.json"


def _chunk(
    *,
    org: uuid.UUID,
    content: str,
    title: str = "Runbook",
    embedding: list[float] | None = None,
    model: str = "fake-v1",
    dims: int = 4,
    content_hash: str | None = None,
    access_roles: list[str] | None = None,
    metadata: dict[str, object] | None = None,
) -> KnowledgeChunk:
    return KnowledgeChunk(
        id=uuid.uuid4(),
        organization_id=org,
        document_id=uuid.uuid4(),
        document_version=1,
        source_type="runbook",
        source_reference=f"doc://{uuid.uuid4()}",
        title=title,
        sequence=0,
        content=content,
        content_kind="prose",
        metadata=metadata or {},
        content_hash=content_hash or str(uuid.uuid4()),
        embedding=embedding,
        embedding_model=model if embedding is not None else None,
        embedding_dimensions=dims if embedding is not None else None,
        access_roles=access_roles or [],
        created_at=datetime.now(UTC),
    )


class FakeEmbedder:
    model_name = "fake-v1"
    dimensions = 4

    def __init__(self, vector: list[float] | None = None) -> None:
        self.vector = vector or [1.0, 0.0, 0.0, 0.0]

    async def embed_documents(self, texts):
        return EmbeddingBatch(
            model=self.model_name,
            dimensions=self.dimensions,
            vectors=[self.vector for _ in texts],
        )

    async def embed_query(self, _text):
        return self.vector


class FakeRepository:
    def __init__(self, chunks: list[KnowledgeChunk]) -> None:
        self.chunks = chunks

    def _visible(self, chunk: KnowledgeChunk, organization_id: uuid.UUID, filters) -> bool:
        if chunk.organization_id != organization_id:
            return False
        if filters.source_types and chunk.source_type not in filters.source_types:
            return False
        if filters.allowed_roles and chunk.access_roles:
            if not set(chunk.access_roles) & set(filters.allowed_roles):
                return False
        return True

    async def iter_dense_candidate_batches(
        self, organization_id, *, model_name, dimensions, filters, batch_size
    ):
        rows = [
            chunk
            for chunk in self.chunks
            if self._visible(chunk, organization_id, filters)
            and chunk.embedding is not None
            and chunk.embedding_model == model_name
            and chunk.embedding_dimensions == dimensions
        ]
        yield rows

    async def sparse_candidates_scored(self, organization_id, *, query, filters, limit):
        rows = []
        for chunk in self.chunks:
            if not self._visible(chunk, organization_id, filters):
                continue
            score = lexical_score(query, chunk.content, chunk.title, metadata=chunk.metadata)
            if score <= 0:
                continue
            coverage = lexical_coverage(
                query, chunk.content, chunk.title, metadata=chunk.metadata
            )
            rows.append((chunk, score, coverage))
        rows.sort(key=lambda item: (-item[1], str(item[0].id)))
        return rows[:limit]

    async def get_parents(self, chunks):
        return {}


class RecordingReranker:
    def __init__(self) -> None:
        self.calls = 0

    async def rerank(self, query, candidates, *, top_n):
        self.calls += 1
        scored = [
            (candidate, 1.0 - index * 0.05) for index, candidate in enumerate(candidates)
        ]
        scored.sort(key=lambda item: (-item[1], str(item[0].chunk.id)))
        return scored[:top_n]


def _context(
    *,
    title: str,
    description: str,
    error_type: str,
    message: str,
    task_name: str = "warehouse_extract",
    task_id: str = "task_uuid_123",
    pipeline_name: str = "billing_daily",
) -> InvestigationContext:
    def section(items, status="available"):
        return {"status": status, "items": items, "reason": None}

    return InvestigationContext.model_validate(
        {
            "schema_version": "1.0",
            "incident": {"title": title, "description": description, "status": "open"},
            "pipeline": section([{"name": pipeline_name}]),
            "failed_run": section([{"status": "failed"}]),
            "failed_tasks": section(
                [
                    {
                        "task_name": task_name,
                        "task_id": task_id,
                        "status": "failed",
                        "failed": True,
                    }
                ]
            ),
            "errors": section(
                [{"error_type": error_type, "message": message, "classification": "database"}]
            ),
            "logs": section([]),
            "configuration": section([]),
            "historical_runs": section([], "unavailable"),
            "schema_context": section([], "unavailable"),
            "lineage_context": section([], "unavailable"),
            "evidence_summary": {"count": 1},
            "evidence_references": [],
            "missing_information": [],
            "collection_metadata": {},
        }
    )


def _candidate(dense: float | None, sparse: float | None, coverage: float | None = None):
    org = uuid.uuid4()
    chunk = _chunk(org=org, content="candidate content")
    return RetrievalCandidate(
        chunk=chunk,
        retrieval_method="hybrid",
        dense_score=dense,
        sparse_score=sparse,
        sparse_coverage=coverage,
        final_rank=1,
    )


def test_investigation_query_is_focused_deterministic_and_preserves_context() -> None:
    context = _context(
        title="Dashboard alert noisy incident title with distracting words",
        description="Loud unrelated description about office chatter and status labels success",
        error_type="DatabaseConnectionError",
        message="SQLSTATE 08001 connection refused connection refused for warehouse.internal",
        task_name="warehouse_extract",
        task_id="task_uuid_123",
    )
    before = context.model_dump(mode="json")
    first = investigation_retrieval_query(context)
    second = investigation_retrieval_query(context)
    assert first == second
    assert len(first) <= MAX_INVESTIGATION_QUERY_CHARS
    assert "DatabaseConnectionError" in first
    assert "SQLSTATE 08001" in first
    assert "warehouse.internal" in first
    assert "warehouse_extract" in first
    assert "billing_daily" in first
    assert "Dashboard" not in first
    assert "chatter" not in first
    assert "task_uuid_123" not in first
    assert "success" not in first
    assert first.casefold().split().count("connection") == 1
    assert context.model_dump(mode="json") == before


def test_investigation_query_falls_back_to_description_when_no_structured_error() -> None:
    context = _context(
        title="Noisy title",
        description="SQLSTATE 08001 connection refused listener",
        error_type="error_message",
        message="",
        task_name="",
        pipeline_name="",
    )
    query = investigation_retrieval_query(context)
    assert "SQLSTATE 08001" in query
    assert "connection refused" in query
    assert "Noisy" not in query


@pytest.mark.asyncio
async def test_long_incident_style_query_is_focused_and_retrieves_only_relevant_runbook() -> None:
    org = uuid.uuid4()
    relevant = _chunk(
        org=org,
        title="SQLSTATE 08001 connection refused",
        content=(
            "SQLSTATE 08001 with connection refused means the client could not reach the "
            "PostgreSQL listener. Check host, port, listener health and firewall rules."
        ),
    )
    noise = _chunk(
        org=org,
        title="Noisy dashboard incident guide",
        content=(
            "Dashboard status labels success and lots of unrelated description words "
            "office chatter and noisy task ids."
        ),
    )
    context = _context(
        title="Noisy dashboard incident guide status failed",
        description=(
            "Dashboard office chatter noisy words status labels success retry deployment "
            "region environment operator notes unrelated chatter " * 4
        ),
        error_type="DatabaseConnectionError",
        message="SQLSTATE 08001 connection refused",
        task_name="warehouse_extract",
        task_id="task_9f8c_7a6b",
    )
    focused = investigation_retrieval_query(context)
    old_style = " ".join(
        [
            context.incident["title"],
            context.incident["description"],
            "DatabaseConnectionError",
            "SQLSTATE 08001 connection refused cleanup",
            "warehouse_extract task_9f8c_7a6b failed",
            "billing_daily",
        ]
    )
    config = {
        "min_dense_score": 0.15,
        "strong_dense_score": 0.5,
        "min_sparse_score": 0.10,
        "strong_sparse_score": 1.0,
        "min_sparse_coverage": 0.30,
    }
    focused_candidate = RetrievalCandidate(
        chunk=relevant,
        retrieval_method="sparse",
        sparse_score=lexical_score(focused, relevant.content, relevant.title),
        sparse_coverage=lexical_coverage(focused, relevant.content, relevant.title),
        final_rank=1,
    )
    old_candidate = RetrievalCandidate(
        chunk=relevant,
        retrieval_method="sparse",
        sparse_score=lexical_score(old_style, relevant.content, relevant.title),
        sparse_coverage=lexical_coverage(old_style, relevant.content, relevant.title),
        final_rank=1,
    )
    assert passes_relevance_threshold(focused_candidate, **config)
    assert not passes_relevance_threshold(old_candidate, **config)

    service = RetrievalService(FakeRepository([relevant, noise]), config=RAGConfig())
    focused_result = await service.retrieve(org, focused, strategy="sparse")
    assert [item.source_reference for item in focused_result.records] == [
        relevant.source_reference
    ]
    old_result = await service.retrieve(org, old_style, strategy="sparse")
    old_sources = {item.source_reference for item in old_result.records}
    assert noise.source_reference in old_sources
    assert noise.source_reference not in {
        item.source_reference for item in focused_result.records
    }


def test_relevance_threshold_handles_each_signal_and_boundaries() -> None:
    config = {
        "min_dense_score": 0.15,
        "strong_dense_score": 0.5,
        "min_sparse_score": 0.10,
        "strong_sparse_score": 1.0,
        "min_sparse_coverage": 0.30,
    }
    # Sparse-only relevant match passes; weak coverage fails.
    assert passes_relevance_threshold(_candidate(None, 0.40, 0.5), **config)
    assert not passes_relevance_threshold(_candidate(None, 0.12, 0.25), **config)
    # Dense-only semantic match passes in both dense and hybrid policy.
    assert passes_relevance_threshold(_candidate(0.45, None), **config)
    assert passes_relevance_threshold(_candidate(0.45, None), **config, dense_only_min=True)
    assert passes_relevance_threshold(_candidate(0.15, None), **config)
    assert not passes_relevance_threshold(_candidate(0.1499, None), **config)
    # Both retrievers matching passes; irrelevant candidates fail.
    assert passes_relevance_threshold(_candidate(0.20, 0.50, 0.6), **config)
    assert not passes_relevance_threshold(_candidate(0.14, 0.09, 0.6), **config)
    # Exact sparse boundaries.
    assert passes_relevance_threshold(_candidate(None, 0.10, 0.30), **config)
    assert not passes_relevance_threshold(_candidate(None, 0.10, 0.29), **config)


@pytest.mark.asyncio
async def test_hybrid_retrieval_accepts_dense_only_semantic_match_like_dense() -> None:
    org = uuid.uuid4()
    cos = 0.45
    embedding = [cos, math.sqrt(1 - cos * cos), 0.0, 0.0]
    chunk = _chunk(
        org=org,
        title="Semantic runbook",
        content="alpha beta gamma unrelated to query words",
        embedding=embedding,
    )

    class NoSparseRepository(FakeRepository):
        async def sparse_candidates_scored(self, organization_id, *, query, filters, limit):
            return []

    embedder = FakeEmbedder([1.0, 0.0, 0.0, 0.0])
    service = RetrievalService(
        NoSparseRepository([chunk]), config=RAGConfig(), embedder=embedder
    )
    dense = await service.retrieve(org, "semantic meaning", strategy="dense")
    hybrid = await service.retrieve(org, "semantic meaning", strategy="hybrid")
    assert len(dense.records) == 1
    assert len(hybrid.records) == 1
    assert hybrid.records[0].dense_score == pytest.approx(cos)
    assert hybrid.records[0].sparse_score is None


@pytest.mark.asyncio
async def test_hybrid_retrieval_handles_sparse_only_relevant_and_empty_results() -> None:
    org = uuid.uuid4()
    chunk = _chunk(
        org=org,
        title="SQLSTATE 42501 permission denied",
        content="SQLSTATE 42501 permission denied for relation finance_daily_select",
        embedding=[0.0, 1.0, 0.0, 0.0],
    )
    embedder = FakeEmbedder([1.0, 0.0, 0.0, 0.0])
    service = RetrievalService(FakeRepository([chunk]), config=RAGConfig(), embedder=embedder)
    result = await service.retrieve(org, "SQLSTATE 42501 permission denied", strategy="hybrid")
    assert len(result.records) == 1
    assert result.records[0].sparse_score is not None
    assert result.records[0].dense_score == pytest.approx(0.0)
    empty = await service.retrieve(org, "quantum xylophone zebra", strategy="hybrid")
    assert empty.records == []
    assert reciprocal_rank_fusion([], []) == []
    assert select_mmr([], top_k=3) == []


@pytest.mark.asyncio
async def test_hybrid_strategy_threshold_rejects_irrelevant_candidates() -> None:
    org = uuid.uuid4()
    chunk = _chunk(
        org=org,
        title="Unrelated runbook",
        content="alpha beta gamma",
        embedding=[0.1, math.sqrt(1 - 0.01), 0.0, 0.0],
    )
    embedder = FakeEmbedder([1.0, 0.0, 0.0, 0.0])
    service = RetrievalService(FakeRepository([chunk]), config=RAGConfig(), embedder=embedder)
    dense = await service.retrieve(org, "quantum zebra", strategy="dense")
    hybrid = await service.retrieve(org, "quantum zebra", strategy="hybrid")
    assert dense.records == []
    assert hybrid.records == []
    assert hybrid.trace.relevance_filtered_count >= 1


@pytest.mark.asyncio
async def test_strategy_dispatch_runs_exactly_the_labelled_components() -> None:
    org = uuid.uuid4()
    chunks = [
        _chunk(
            org=org,
            title=f"Runbook {index}",
            content=f"SQLSTATE 42501 permission denied detail {index} unique content {index}",
            embedding=[1.0, 0.0, 0.0, 0.0],
            content_hash=f"hash-{index}",
        )
        for index in range(2)
    ]
    embedder = FakeEmbedder([1.0, 0.0, 0.0, 0.0])
    reranker = RecordingReranker()
    config = RAGConfig(reranker_enabled=True)
    service = RetrievalService(
        FakeRepository(chunks), config=config, embedder=embedder, reranker=reranker
    )
    expected = {
        "dense": (0, ["dense"]),
        "sparse": (0, ["sparse"]),
        "hybrid": (0, ["dense", "sparse", "rrf"]),
        "hybrid_reranked": (1, ["dense", "sparse", "rrf", "reranker"]),
        "hybrid_mmr": (0, ["dense", "sparse", "rrf", "mmr"]),
        "hybrid_reranked_mmr": (
            1,
            ["dense", "sparse", "rrf", "reranker", "mmr"],
        ),
    }
    for strategy, (rerank_calls, components) in expected.items():
        before = reranker.calls
        result = await service.retrieve(
            org,
            "SQLSTATE 42501 permission denied detail",
            strategy=strategy,
            top_k=2,
        )
        assert reranker.calls - before == rerank_calls, strategy
        assert result.trace.executed_components == components, strategy
        if strategy == "hybrid_mmr" or strategy == "hybrid_reranked_mmr":
            assert all(item.retrieval_method == "mmr" for item in result.records)
        elif strategy == "hybrid_reranked":
            assert all(item.retrieval_method == "reranked" for item in result.records)
    # Legacy alias maps to hybrid MMR and reports the actual strategy.
    legacy = await service.retrieve(
        org, "SQLSTATE 42501 permission denied detail", strategy="mmr", top_k=2
    )
    assert legacy.trace.strategy == "hybrid_mmr"
    assert legacy.trace.executed_components == ["dense", "sparse", "rrf", "mmr"]


@pytest.mark.asyncio
async def test_requested_reranker_component_is_reported_when_disabled() -> None:
    org = uuid.uuid4()
    chunk = _chunk(
        org=org,
        title="Runbook",
        content="SQLSTATE 42501 permission denied",
        embedding=[1.0, 0.0, 0.0, 0.0],
    )
    service = RetrievalService(
        FakeRepository([chunk]),
        config=RAGConfig(reranker_enabled=False),
        embedder=FakeEmbedder([1.0, 0.0, 0.0, 0.0]),
    )
    result = await service.retrieve(
        org, "SQLSTATE 42501 permission denied", strategy="hybrid_reranked"
    )
    assert "reranker" not in result.trace.executed_components
    assert "reranker_disabled" in result.trace.error_categories


@pytest.mark.asyncio
async def test_hybrid_retrieval_preserves_tenant_and_role_isolation() -> None:
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    visible = _chunk(
        org=org_a,
        content="SQLSTATE 42501 permission denied visible",
        embedding=[1.0, 0.0, 0.0, 0.0],
        content_hash="visible",
    )
    admin_only = _chunk(
        org=org_a,
        content="SQLSTATE 42501 permission denied admin",
        embedding=[1.0, 0.0, 0.0, 0.0],
        content_hash="admin",
        access_roles=["admin"],
    )
    foreign = _chunk(
        org=org_b,
        content="SQLSTATE 42501 permission denied foreign org",
        embedding=[1.0, 0.0, 0.0, 0.0],
        content_hash="foreign",
    )
    service = RetrievalService(
        FakeRepository([visible, admin_only, foreign]),
        config=RAGConfig(),
        embedder=FakeEmbedder([1.0, 0.0, 0.0, 0.0]),
    )
    result = await service.retrieve(
        org_a,
        "SQLSTATE 42501 permission denied",
        strategy="hybrid",
        filters=RetrievalFilter(allowed_roles=["member"]),
    )
    assert {item.chunk_id for item in result.records} == {visible.id}
    assert all(item.content != foreign.content for item in result.records)


@pytest.mark.asyncio
async def test_fixture_evaluation_rejects_non_test_embedder() -> None:
    dataset = load_retrieval_dataset(V1_DATASET)
    with pytest.raises(ValueError, match="deterministic test embedder"):
        await evaluate_dataset(dataset, top_k=3, embedder=FakeEmbedder())


@pytest.mark.asyncio
async def test_fixture_evaluation_reports_components_for_all_six_strategies() -> None:
    dataset = load_retrieval_dataset(V1_DATASET)
    report = await evaluate_dataset(
        dataset, top_k=3, evaluated_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    assert report.evaluation_mode == "deterministic_test_double"
    assert report.embedding_is_synthetic is True
    assert [item.strategy for item in report.strategies] == list(STRATEGIES)
    by_strategy = {item.strategy: item.executed_components for item in report.strategies}
    assert by_strategy["hybrid"] == ["dense", "sparse", "rrf"]
    assert by_strategy["hybrid_reranked"] == ["dense", "sparse", "rrf", "reranker"]
    assert by_strategy["hybrid_mmr"] == ["dense", "sparse", "rrf", "mmr"]
    assert by_strategy["hybrid_reranked_mmr"] == [
        "dense",
        "sparse",
        "rrf",
        "reranker",
        "mmr",
    ]


def test_v5_dataset_expands_coverage_with_required_categories_and_unanswerable_queries() -> None:
    dataset = load_retrieval_dataset(V5_DATASET)
    assert dataset.dataset_version == "rag-v5"
    assert len(dataset.documents) == 99
    assert len(dataset.queries) == 163
    categories = {query.category for query in dataset.queries}
    for required in (
        "long_incident_style",
        "noisy_context",
        "no_exact_error_code",
        "paraphrased_failure",
        "similar_but_incorrect",
        "unanswerable",
        "ambiguous",
        "identifier_heavy",
        "multi_document",
    ):
        assert required in categories
    assert sum(query.insufficient_knowledge for query in dataset.queries) == 10
    assert {query.split for query in dataset.queries} == {"dev", "heldout"}
    new_queries = [query for query in dataset.queries if query.query_id.startswith("v5-")]
    assert len(new_queries) == 63
    assert all(
        chunk.document_id and chunk.rationale
        for query in new_queries
        for chunk in query.relevant_chunks
    )
    assert all(
        query.relevant_chunks == []
        for query in new_queries
        if query.insufficient_knowledge
    )
    assert any(len(query.query) > 300 for query in new_queries)
    assert any(
        len(query.relevant_chunks) >= 2 for query in new_queries
    )
    dev_queries = {query.query for query in dataset.queries if query.split == "dev"}
    heldout_queries = {query.query for query in dataset.queries if query.split == "heldout"}
    assert not dev_queries & heldout_queries


@pytest.mark.asyncio
async def test_live_evaluation_requires_rag_enabled() -> None:
    from app.config import Settings

    dataset = load_retrieval_dataset(V1_DATASET)
    with pytest.raises(ValueError, match="RAG must be enabled"):
        await evaluate_live_dataset(
            dataset, None, settings=Settings(rag_enabled=False)
        )


def test_live_cli_routes_through_production_evaluator(monkeypatch, tmp_path) -> None:
    import app.config as app_config
    import app.db.session as db_session
    from app.config import Settings
    from app.rag.evaluation import runner

    class DummySession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def marker(*args, **kwargs):
        raise RuntimeError("production_live_evaluator_called")

    monkeypatch.setattr(db_session, "SessionLocal", lambda: DummySession())
    monkeypatch.setattr(app_config, "get_settings", lambda: Settings(rag_enabled=True))
    monkeypatch.setattr(runner, "evaluate_live_dataset", marker)
    with pytest.raises(RuntimeError, match="production_live_evaluator_called"):
        runner.main(
            [
                "--dataset",
                str(V1_DATASET),
                "--output",
                str(tmp_path / "report.json"),
                "--mode",
                "live",
            ]
        )


def test_embedding_provider_boundary_reports_typed_failure() -> None:
    assert issubclass(EmbeddingProviderError, RuntimeError)
    error = EmbeddingProviderError("timeout")
    assert error.category == "timeout"
