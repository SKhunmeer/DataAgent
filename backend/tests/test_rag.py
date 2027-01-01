from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.db.session import SessionLocal
from app.models.identity import Organization
from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProviderError, validate_embedding_batch
from app.rag.embeddings.providers.deterministic_test import DeterministicTestEmbeddingProvider
from app.rag.evaluation.loader import load_retrieval_dataset
from app.rag.indexing.repository import KnowledgeRepository
from app.rag.ingestion.chunking.structure import StructureAwareChunker, deduplicate_chunks
from app.rag.ingestion.parsers.text import parse_document
from app.rag.ingestion.pipeline import IngestionService
from app.rag.retrieval.dense import cosine_similarity
from app.rag.retrieval.hybrid import reciprocal_rank_fusion
from app.rag.retrieval.query import ConservativeQueryTransformer
from app.rag.retrieval.service import RetrievalService
from app.rag.retrieval.sparse import lexical_score
from app.rag.schemas import KnowledgeDocumentInput, RetrievalFilter
from app.security.redaction import redact_text

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
RAG_DATASET = ROOT / "backend/app/rag/evaluation/datasets/v1/retrieval.json"


def test_parser_normalizes_redacts_and_preserves_markdown_sql_and_schema_structure() -> None:
    markdown = KnowledgeDocumentInput(
        organization_id=uuid.uuid4(),
        source_type="runbook",
        source_reference="repo://docs/runbook.md",
        title="Pipeline runbook",
        content=(
            "# Database\r\nConnection troubleshooting.\r\n\r\n"
            "```sql\r\nSELECT customer_id FROM analytics.customer;\r\n```\r\n"
            "password=local-not-a-real-secret"
        ),
        media_type="text/markdown",
    )
    parsed = parse_document(markdown)
    assert parsed.normalized_text.startswith("# Database\n")
    assert "local-not-a-real-secret" not in parsed.normalized_text
    assert parsed.sections[0].heading_path == ["Database"]
    assert any(item.content_kind == "sql" for item in parsed.sections)
    assert len(parsed.content_hash) == 64

    schema = parse_document(
        markdown.model_copy(
            update={
                "media_type": "application/schema+json",
                "content": '{"properties":{"customer_id":{"type":"string"}}}',
            }
        )
    )
    assert schema.sections[0].content_kind == "schema"
    assert '"customer_id"' in schema.sections[0].text


def test_structure_chunker_produces_parent_child_links_and_deduplicates() -> None:
    source = KnowledgeDocumentInput(
        organization_id=uuid.uuid4(),
        source_type="troubleshooting_guide",
        source_reference="doc://structure",
        title="A guide",
        content="# First\n" + "Check SQLSTATE 08001 and connection refused. " * 20,
    )
    parsed = parse_document(source)
    chunks = StructureAwareChunker(
        RAGConfig(max_chunk_chars=220, chunk_overlap_chars=20, max_parent_chars=500)
    ).chunk(parsed)
    assert any(item.is_parent for item in chunks)
    parents = {item.parent_key for item in chunks if item.is_parent}
    children = [item for item in chunks if not item.is_parent]
    assert children and all(item.parent_key in parents for item in children)
    unique = deduplicate_chunks(chunks)
    assert all(item.is_parent or item in unique for item in children)


def test_embedding_contract_and_dense_sparse_identifier_helpers() -> None:
    vector = validate_embedding_batch([[1.0, 0.0]], model="fixture", dimensions=2, expected_count=1)
    assert vector.vectors == [[1.0, 0.0]]
    with pytest.raises(EmbeddingProviderError, match="dimension_mismatch"):
        validate_embedding_batch([[1.0]], model="fixture", dimensions=2, expected_count=1)
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert lexical_score("customer_tier", "customer_tier is required") > 0
    transformed = ConservativeQueryTransformer().transform(
        "  SQLSTATE   08001 for finance.daily_load  "
    )
    assert transformed.normalized == "SQLSTATE 08001 for finance.daily_load"
    assert "finance.daily_load" in transformed.technical_identifiers
    assert any('"finance.daily_load"' == item for item in transformed.variants)
    assert '"SQLSTATE 08001"' in transformed.variants


def test_redaction_handles_json_like_fields_api_keys_connection_strings_and_free_text() -> None:
    original = (
        '{"password": "phrase with spaces", "api_key":"sk-proj-'
        + "a" * 32
        + '"} Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret '
        "postgresql://operator:db-password@warehouse.example/db"
    )
    redacted = redact_text(original, max_length=2_000)
    for secret in (
        "phrase with spaces",
        "sk-proj-" + "a" * 32,
        "eyJhbGciOiJIUzI1NiJ9.secret",
        "db-password",
    ):
        assert secret not in redacted


def test_reciprocal_rank_fusion_prefers_consensus() -> None:
    from app.rag.schemas import KnowledgeChunk, RetrievalCandidate

    now = datetime.now(UTC)
    org = uuid.uuid4()

    def chunk(number: int) -> KnowledgeChunk:
        return KnowledgeChunk(
            id=uuid.UUID(int=number + 1),
            organization_id=org,
            document_id=uuid.UUID(int=100 + number),
            document_version=1,
            source_type="runbook",
            source_reference=f"doc-{number}",
            title=f"Doc {number}",
            sequence=0,
            content=f"text {number}",
            content_kind="prose",
            content_hash=str(number),
            created_at=now,
        )

    first, second, third = chunk(0), chunk(1), chunk(2)
    dense = [
        RetrievalCandidate(chunk=first, retrieval_method="dense", final_rank=1, dense_score=0.9),
        RetrievalCandidate(chunk=second, retrieval_method="dense", final_rank=2, dense_score=0.8),
    ]
    sparse = [
        RetrievalCandidate(chunk=third, retrieval_method="sparse", final_rank=1, sparse_score=2),
        RetrievalCandidate(chunk=first, retrieval_method="sparse", final_rank=2, sparse_score=1),
    ]
    fused = reciprocal_rank_fusion(dense, sparse, top_k=3)
    assert fused[0].chunk.id == first.id
    assert fused[0].dense_rank == 1 and fused[0].sparse_rank == 2


def test_rag_evaluation_cli_core_is_deterministic_and_compares_five_strategies() -> None:
    dataset = load_retrieval_dataset(RAG_DATASET)
    fixed = datetime(2026, 12, 27, tzinfo=UTC)
    first = pytest.importorskip("app.rag.evaluation.runner").evaluate_dataset
    report_a = __import__("asyncio").run(first(dataset, top_k=3, evaluated_at=fixed))
    report_b = __import__("asyncio").run(first(dataset, top_k=3, evaluated_at=fixed))
    assert report_a.model_dump(mode="json") == report_b.model_dump(mode="json")
    assert report_a.evaluation_mode == "deterministic_test_double"
    assert report_a.query_count == 11
    assert [item.strategy for item in report_a.strategies] == [
        "dense",
        "sparse",
        "hybrid",
        "hybrid_reranked",
        "hybrid_mmr",
        "hybrid_reranked_mmr",
    ]
    assert all(item.tenant_filter_correctness == 1 for item in report_a.strategies)


@pytest.mark.asyncio
async def test_postgres_evaluator_uses_production_ingestion_and_retrieval_path() -> None:
    from app.rag.evaluation.runner import evaluate_postgres_dataset

    dataset = load_retrieval_dataset(RAG_DATASET)
    async with SessionLocal() as session:
        report = await evaluate_postgres_dataset(
            dataset,
            session,
            top_k=3,
            evaluated_at=datetime(2026, 1, 1, tzinfo=UTC),
        )

    assert report.evaluation_mode == "postgres_production_path_test_double"
    assert report.query_count == len(dataset.queries)
    assert [item.strategy for item in report.strategies] == [
        "dense",
        "sparse",
        "hybrid",
        "hybrid_reranked",
        "hybrid_mmr",
        "hybrid_reranked_mmr",
    ]
    assert all(item.query_count == len(dataset.queries) for item in report.strategies)
    by_strategy = {item.strategy: item for item in report.strategies}
    assert by_strategy["hybrid"].insufficient_knowledge_accuracy == (
        by_strategy["dense"].insufficient_knowledge_accuracy
    )
    assert by_strategy["sparse"].insufficient_knowledge_accuracy == 1.0
    assert by_strategy["hybrid"].mrr >= 0.9
    assert report.embedding_is_synthetic is True
    assert report.execution_environment["python_version"]
    assert report.execution_environment["system"]
    assert all(
        tuple(query.executed_components) == tuple(strategy.executed_components)
        for strategy in report.strategies
        for query in strategy.per_query
    )
    assert by_strategy["hybrid_reranked"].executed_components == [
        "dense",
        "sparse",
        "rrf",
        "reranker",
    ]
    assert by_strategy["hybrid_mmr"].executed_components == [
        "dense",
        "sparse",
        "rrf",
        "mmr",
    ]
    assert by_strategy["hybrid_reranked_mmr"].executed_components == [
        "dense",
        "sparse",
        "rrf",
        "reranker",
        "mmr",
    ]


@pytest.mark.asyncio
async def test_postgres_ingestion_is_idempotent_versioned_and_tenant_scoped() -> None:
    organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add(
            Organization(id=organization_id, name="RAG Test", slug=f"rag-{organization_id.hex}")
        )
        await session.commit()
        provider = DeterministicTestEmbeddingProvider(dimensions=16)
        service = IngestionService(
            KnowledgeRepository(session),
            config=RAGConfig(max_chunk_chars=300, chunk_overlap_chars=30),
            embedder=provider,
        )
        document = KnowledgeDocumentInput(
            organization_id=organization_id,
            source_type="runbook",
            source_reference="synthetic://db-connectivity",
            title="SQLSTATE 08001 connectivity guide",
            content="SQLSTATE 08001 connection refused. " * 20,
        )
        first = await service.ingest(document)
        assert first.status == "ingested"
        assert first.document_version == 1
        second = await service.ingest(document)
        assert second.status == "unchanged"
        assert second.document_version == 1

        changed = await service.ingest(
            document.model_copy(
                update={"content": "SQLSTATE 08001 listener unavailable after failover. " * 15}
            )
        )
        assert changed.status == "ingested"
        assert changed.document_version == 2
        repository = KnowledgeRepository(session)
        rows = await repository.sparse_candidates(
            organization_id,
            query="SQLSTATE 08001 listener unavailable",
            filters=RetrievalFilter(),
            limit=20,
        )
        assert rows
        assert all(chunk.document_version == 2 for chunk, _ in rows)
        assert all(chunk.organization_id == organization_id for chunk, _ in rows)
        foreign_rows = await repository.sparse_candidates(
            uuid.uuid4(),
            query="SQLSTATE 08001",
            filters=RetrievalFilter(),
            limit=20,
        )
        assert foreign_rows == []
        assert await service.delete(organization_id, document.source_reference)
        assert not await service.delete(organization_id, document.source_reference)


@pytest.mark.asyncio
async def test_failed_document_update_preserves_last_known_good_search_version() -> None:
    from app.rag.schemas import EmbeddingBatch

    class SwitchableEmbeddingProvider:
        model_name = "failure-test-v1"
        dimensions = 4
        fail = False

        async def embed_documents(self, texts):
            if self.fail:
                raise EmbeddingProviderError("provider_timeout")
            return EmbeddingBatch(
                model=self.model_name,
                dimensions=self.dimensions,
                vectors=[[1.0, 0.0, 0.0, 0.0] for _ in texts],
            )

        async def embed_query(self, _text):
            return [1.0, 0.0, 0.0, 0.0]

    organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add(
            Organization(
                id=organization_id,
                name="RAG Failure Preservation",
                slug=f"rag-{organization_id.hex}",
            )
        )
        await session.commit()
        embedder = SwitchableEmbeddingProvider()
        service = IngestionService(KnowledgeRepository(session), embedder=embedder)
        original = KnowledgeDocumentInput(
            organization_id=organization_id,
            source_type="runbook",
            source_reference="synthetic://known-good",
            title="Last known good database runbook",
            content="SQLSTATE 08001 connection refused listener old-version marker.",
        )
        ingested = await service.ingest(original)
        assert ingested.status == "ingested"
        embedder.fail = True
        failed = await service.ingest(
            original.model_copy(update={"content": "SQLSTATE 08001 changed replacement content."})
        )
        assert failed.status == "failed"
        state = await KnowledgeRepository(session).document_state(
            organization_id, original.source_reference
        )
        assert state is not None and state.status == "ready" and state.version == 1
        found = await KnowledgeRepository(session).sparse_candidates(
            organization_id,
            query="old-version marker",
            filters=RetrievalFilter(),
            limit=5,
        )
        assert len(found) == 1
        assert found[0][0].document_version == 1


@pytest.mark.asyncio
async def test_hybrid_retrieval_falls_back_to_postgres_sparse_when_embedding_fails() -> None:
    organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add(
            Organization(
                id=organization_id,
                name="RAG Hybrid Fallback",
                slug=f"rag-{organization_id.hex}",
            )
        )
        await session.commit()
        await IngestionService(KnowledgeRepository(session)).ingest(
            KnowledgeDocumentInput(
                organization_id=organization_id,
                source_type="runbook",
                source_reference="synthetic://sparse-fallback",
                title="SQLSTATE 42501 permission guide",
                content="A warehouse SELECT grant failure can report permission denied.",
            )
        )

        class BrokenEmbedder:
            model_name = "broken-fixture"
            dimensions = 4

            async def embed_query(self, _text):
                raise EmbeddingProviderError("provider_timeout")

        retrieval = RetrievalService(
            KnowledgeRepository(session), config=RAGConfig(), embedder=BrokenEmbedder()
        )
        response = await retrieval.retrieve(
            organization_id,
            "investigation query: upstream scheduler symptom SQLSTATE 42501",
            strategy="hybrid",
            filters=RetrievalFilter(),
        )
        assert len(response.records) == 1
        assert response.records[0].retrieval_method == "hybrid"
        assert "dense_retrieval_failed" in response.trace.error_categories


@pytest.mark.asyncio
async def test_dense_retrieval_streams_beyond_a_single_batch() -> None:
    organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add(
            Organization(
                id=organization_id,
                name="RAG Dense Paging",
                slug=f"rag-{organization_id.hex}",
            )
        )
        await session.commit()
        embedder = DeterministicTestEmbeddingProvider(dimensions=8)
        ingestion = IngestionService(
            KnowledgeRepository(session),
            config=RAGConfig(max_chunk_chars=240, chunk_overlap_chars=20),
            embedder=embedder,
        )
        for index in range(3):
            outcome = await ingestion.ingest(
                KnowledgeDocumentInput(
                    organization_id=organization_id,
                    source_type="runbook",
                    source_reference=f"synthetic://dense-page-{index}",
                    title=f"Listener diagnosis {index}",
                    content=f"SQLSTATE 08001 listener issue marker-{index}",
                )
            )
            assert outcome.status == "ingested"
        retrieval = RetrievalService(
            KnowledgeRepository(session),
            config=RAGConfig(dense_batch_size=1),
            embedder=embedder,
        )
        response = await retrieval.retrieve(
            organization_id,
            "listener SQLSTATE 08001",
            strategy="dense",
            top_k=2,
        )
        assert len(response.records) == 2
        assert [item.dense_rank for item in response.records] == [1, 2]


@pytest.mark.asyncio
async def test_postgres_retrieval_returns_versioned_provenance_and_respects_roles() -> None:
    organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add(
            Organization(
                id=organization_id,
                name="RAG Retrieval",
                slug=f"rag-{organization_id.hex}",
            )
        )
        await session.commit()
        service = IngestionService(
            KnowledgeRepository(session),
            config=RAGConfig(max_chunk_chars=220, max_parent_chars=500, chunk_overlap_chars=20),
        )
        await service.ingest(
            KnowledgeDocumentInput(
                organization_id=organization_id,
                source_type="runbook",
                source_reference="synthetic://roles",
                title="Warehouse permission runbook",
                content=("SQLSTATE 42501 permission denied for SELECT role finance_reader. " * 20),
                access_roles=["admin"],
            )
        )
        retrieval = RetrievalService(KnowledgeRepository(session), config=RAGConfig())
        hidden = await retrieval.retrieve(
            organization_id,
            "SQLSTATE 42501 permission denied finance_reader",
            strategy="sparse",
            filters=RetrievalFilter(allowed_roles=["member"]),
        )
        visible = await retrieval.retrieve(
            organization_id,
            "SQLSTATE 42501 permission denied finance_reader",
            strategy="sparse",
            filters=RetrievalFilter(allowed_roles=["admin"]),
        )
        assert hidden.records == []
        assert visible.records
        assert len({item.parent_chunk_id or item.chunk_id for item in visible.records}) == len(
            visible.records
        )
        item = visible.records[0]
        assert item.evidence_handle.startswith("rk_")
        assert item.document_version == 1
        assert item.source_type == "runbook"
        assert item.distinction == "historical_knowledge"
        assert visible.trace.tenant_id == organization_id


def test_recursive_split_never_exceeds_chunk_limit_with_overlap() -> None:
    from app.rag.ingestion.chunking.structure import recursive_split

    text = " ".join(f"word{index}" for index in range(400))
    chunks = recursive_split(text, max_chars=120, overlap=60, kind="prose")
    assert chunks
    assert all(len(chunk) <= 120 for chunk in chunks)
    with pytest.raises(ValueError, match="chunk size must exceed overlap"):
        recursive_split(text, max_chars=100, overlap=100, kind="prose")
    with pytest.raises(ValueError, match="chunk_overlap_chars"):
        RAGConfig(max_chunk_chars=200, chunk_overlap_chars=200)


def test_parser_rejects_empty_content_and_tolerates_malformed_json() -> None:
    from pydantic import ValidationError

    from app.rag.ingestion.parsers.text import normalize_text

    with pytest.raises(ValidationError):
        KnowledgeDocumentInput(
            organization_id=uuid.uuid4(),
            source_type="data_contract",
            source_reference="doc://empty",
            title="Empty doc",
            content="   ",
        )
    source = KnowledgeDocumentInput(
        organization_id=uuid.uuid4(),
        source_type="data_contract",
        source_reference="doc://empty",
        title="Empty doc",
        content="\ufeff",
    )
    with pytest.raises(ValueError, match="empty"):
        parse_document(source)
    assert normalize_text(" \n \t ") == ""
    malformed = source.model_copy(update={"content": "{not-json", "media_type": "application/json"})
    parsed = parse_document(malformed)
    assert parsed.sections[0].content_kind == "structured"
    assert parsed.sections[0].text == "{not-json"


def test_metadata_identifiers_contribute_to_lexical_relevance() -> None:
    base = lexical_score("inventory_snapshot cron parse", "cron parse error", "Schedule")
    boosted = lexical_score(
        "inventory_snapshot cron parse",
        "cron parse error",
        "Schedule",
        metadata={"pipeline_identifier": "inventory_snapshot"},
    )
    assert boosted > base


def test_relevance_thresholds_preserve_either_relevant_signal() -> None:
    from app.rag.retrieval.hybrid import passes_relevance_threshold
    from app.rag.schemas import KnowledgeChunk, RetrievalCandidate

    chunk = KnowledgeChunk(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_version=1,
        source_type="runbook",
        source_reference="doc://threshold",
        title="Threshold",
        sequence=0,
        content="threshold content",
        content_kind="prose",
        content_hash="threshold",
        created_at=datetime.now(UTC),
    )

    def candidate(dense: float | None, sparse: float | None) -> RetrievalCandidate:
        return RetrievalCandidate(
            chunk=chunk,
            retrieval_method="hybrid",
            dense_score=dense,
            sparse_score=sparse,
            final_rank=1,
        )

    config = {
        "min_dense_score": 0.15,
        "strong_dense_score": 0.5,
        "min_sparse_score": 0.55,
        "strong_sparse_score": 1.0,
        "min_sparse_coverage": 0.0,
    }
    assert passes_relevance_threshold(candidate(0.9, 0.2), **config)
    assert passes_relevance_threshold(candidate(0.3, 0.8), **config)
    # Dense above its floor is accepted even when sparse has no matching signal.
    assert passes_relevance_threshold(candidate(0.3, 0.2), **config)
    assert passes_relevance_threshold(candidate(0.45, None), **config)
    assert passes_relevance_threshold(candidate(0.15, None), **config)
    assert not passes_relevance_threshold(candidate(0.05, 0.1), **config)
    assert not passes_relevance_threshold(candidate(0.14, None), **config)
    assert passes_relevance_threshold(candidate(None, 0.8), **config)
    assert not passes_relevance_threshold(candidate(None, 0.2), **config)


def test_sparse_coverage_gate_preserves_identifier_and_natural_language_matches() -> None:
    from app.rag.retrieval.hybrid import passes_relevance_threshold
    from app.rag.schemas import KnowledgeChunk, RetrievalCandidate

    chunk = KnowledgeChunk(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        document_version=1,
        source_type="runbook",
        source_reference="doc://coverage",
        title="Coverage",
        sequence=0,
        content="coverage content",
        content_kind="prose",
        content_hash="coverage",
        created_at=datetime.now(UTC),
    )
    config = {
        "min_dense_score": 0.15,
        "strong_dense_score": 0.5,
        "min_sparse_score": 0.10,
        "strong_sparse_score": 1.0,
        "min_sparse_coverage": 0.30,
    }

    def sparse(score: float, coverage: float | None) -> RetrievalCandidate:
        return RetrievalCandidate(
            chunk=chunk,
            retrieval_method="sparse",
            sparse_score=score,
            sparse_coverage=coverage,
            final_rank=1,
        )

    # Natural-language match: 2 of 3 query terms matched (ts_rank_cd 0.3).
    assert passes_relevance_threshold(sparse(0.32, 0.67), **config)
    # One matching term in a four-term query is noise despite a nonzero rank.
    assert not passes_relevance_threshold(sparse(0.12, 0.25), **config)
    # Exact technical identifier boost passes even for a short coverage fraction.
    assert passes_relevance_threshold(sparse(1.1, 0.20), **config)
    assert passes_relevance_threshold(sparse(1.0, None), **config)
    assert not passes_relevance_threshold(sparse(0.10, 0.0), **config)


@pytest.mark.asyncio
async def test_sparse_retrieval_recalibrated_for_natural_language_identifiers_and_noise() -> None:
    organization_id = uuid.uuid4()
    other_organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add_all(
            [
                Organization(
                    id=organization_id,
                    name="RAG Sparse Calibration",
                    slug=f"rag-cal-{organization_id.hex}",
                ),
                Organization(
                    id=other_organization_id,
                    name="RAG Sparse Other",
                    slug=f"rag-cal-other-{other_organization_id.hex}",
                ),
            ]
        )
        await session.commit()
        ingestion = IngestionService(KnowledgeRepository(session), config=RAGConfig())
        await ingestion.ingest(
            KnowledgeDocumentInput(
                organization_id=organization_id,
                source_type="runbook",
                source_reference="synthetic://connection-guide",
                title="Warehouse connection guide",
                content=(
                    "Connection refused indicates the warehouse listener is unavailable. "
                    "Check the network path before rotating unrelated credentials."
                ),
            )
        )
        await ingestion.ingest(
            KnowledgeDocumentInput(
                organization_id=organization_id,
                source_type="runbook",
                source_reference="synthetic://finance-grants",
                title="Warehouse SELECT grants",
                content="Check role membership and grant history for permission denied errors.",
                metadata={"pipeline_identifier": "finance_load"},
            )
        )
        retrieval = RetrievalService(KnowledgeRepository(session), config=RAGConfig())

        natural = await retrieval.retrieve(
            organization_id, "connection refused latency", strategy="sparse"
        )
        assert natural.records
        assert any(
            item.source_reference == "synthetic://connection-guide" for item in natural.records
        )
        # The previous 0.55 floor dropped this legitimate 0.1-0.3 ts_rank_cd score.
        assert natural.records[0].sparse_score is not None
        assert natural.records[0].sparse_score < 0.55

        identifier = await retrieval.retrieve(organization_id, "finance_load", strategy="sparse")
        assert identifier.records
        assert identifier.records[0].source_reference == "synthetic://finance-grants"
        assert identifier.records[0].sparse_score is not None
        assert identifier.records[0].sparse_score >= 1.0

        noise = await retrieval.retrieve(
            organization_id, "unrelated quartet xylophone banana", strategy="sparse"
        )
        assert noise.records == []
        assert noise.trace.relevance_filtered_count >= 1

        no_overlap = await retrieval.retrieve(organization_id, "quantum zebra", strategy="sparse")
        assert no_overlap.records == []

        isolated = await retrieval.retrieve(
            other_organization_id, "connection refused listener", strategy="sparse"
        )
        assert isolated.records == []


@pytest.mark.asyncio
async def test_retrieval_gate_returns_empty_when_no_candidate_passes_threshold() -> None:
    from app.rag.schemas import EmbeddingBatch

    class OrthogonalEmbedder:
        model_name = "orthogonal-test"
        dimensions = 2

        async def embed_documents(self, texts):
            return EmbeddingBatch(
                model=self.model_name,
                dimensions=self.dimensions,
                vectors=[[1.0, 0.0] for _ in texts],
            )

        async def embed_query(self, _text):
            return [0.0, 1.0]

    organization_id = uuid.uuid4()
    async with SessionLocal() as session:
        session.add(
            Organization(
                id=organization_id,
                name="RAG Threshold",
                slug=f"rag-threshold-{organization_id.hex}",
            )
        )
        await session.commit()
        embedder = OrthogonalEmbedder()
        await IngestionService(
            KnowledgeRepository(session),
            config=RAGConfig(),
            embedder=embedder,
        ).ingest(
            KnowledgeDocumentInput(
                organization_id=organization_id,
                source_type="runbook",
                source_reference="synthetic://threshold",
                title="Database runbook",
                content="SQLSTATE 08001 listener health check.",
            )
        )
        response = await RetrievalService(
            KnowledgeRepository(session), config=RAGConfig(), embedder=embedder
        ).retrieve(
            organization_id,
            "unrelated zzz token",
            strategy="hybrid",
            filters=RetrievalFilter(),
        )
        assert response.records == []
        assert response.trace.empty is True
        assert response.trace.relevance_filtered_count >= 0


@pytest.mark.asyncio
async def test_retrieval_enforces_two_tenant_boundaries_and_suppresses_near_duplicates() -> None:
    from app.rag.schemas import KnowledgeDocumentInput

    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    async with SessionLocal() as session:
        session.add_all(
            [
                Organization(id=org_a, name="Org A", slug=f"org-a-{org_a.hex}"),
                Organization(id=org_b, name="Org B", slug=f"org-b-{org_b.hex}"),
            ]
        )
        await session.commit()
        ingestion = IngestionService(KnowledgeRepository(session), config=RAGConfig())
        base_content = (
            "SQLSTATE 42501 permission denied for warehouse role finance_reader "
            "after grant change. Check role membership and grant history. "
            "Do not rotate unrelated credentials for this failure."
        )
        await ingestion.ingest(
            KnowledgeDocumentInput(
                organization_id=org_a,
                source_type="runbook",
                source_reference="synthetic://org-a/guide",
                title="Permission guide",
                content=base_content,
                access_roles=["admin"],
            )
        )
        await ingestion.ingest(
            KnowledgeDocumentInput(
                organization_id=org_a,
                source_type="runbook",
                source_reference="synthetic://org-a/guide-copy",
                title="Permission guide copy",
                content=base_content + " Extra duplicate sentence.",
                access_roles=[],
            )
        )
        await ingestion.ingest(
            KnowledgeDocumentInput(
                organization_id=org_b,
                source_type="runbook",
                source_reference="synthetic://org-b/guide",
                title="Permission guide",
                content="SQLSTATE 42501 finance_reader role membership org-b-only secret.",
                access_roles=[],
            )
        )
        retrieval = RetrievalService(KnowledgeRepository(session), config=RAGConfig())
        owner_result = await retrieval.retrieve(
            org_a,
            "SQLSTATE 42501 finance_reader grant history",
            strategy="sparse",
            filters=RetrievalFilter(allowed_roles=["owner"]),
        )
        assert owner_result.records
        assert len({item.source_reference for item in owner_result.records}) == 1
        assert all("org-b-only" not in item.content for item in owner_result.records)
        member_result = await retrieval.retrieve(
            org_a,
            "SQLSTATE 42501 finance_reader grant history",
            strategy="sparse",
            filters=RetrievalFilter(allowed_roles=["member"]),
        )
        assert member_result.records
        assert all(
            item.source_reference == "synthetic://org-a/guide-copy"
            for item in member_result.records
        )


def test_rag_evaluation_can_measure_latency_without_changing_default_contract() -> None:
    import asyncio

    from app.rag.evaluation.runner import evaluate_dataset

    dataset = load_retrieval_dataset(RAG_DATASET)
    fixed = datetime(2026, 12, 27, tzinfo=UTC)
    default_report = asyncio.run(evaluate_dataset(dataset, top_k=3, evaluated_at=fixed))
    timed_report = asyncio.run(
        evaluate_dataset(dataset, top_k=3, evaluated_at=fixed, measure_latency=True)
    )
    assert all(item.mean_retrieval_latency_ms is None for item in default_report.strategies)
    assert all(
        item.mean_retrieval_latency_ms is not None and item.mean_retrieval_latency_ms >= 0
        for item in timed_report.strategies
    )
