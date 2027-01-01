"""Edge-case tests for retrieval evaluation metric correctness."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.rag.evaluation.loader import load_retrieval_dataset
from app.rag.evaluation.metrics import (
    average_precision,
    hit_rate_at_k,
    ndcg_at_k,
    percentile,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)

ROOT = Path(__file__).resolve().parents[2]
V1_DATASET = ROOT / "backend/app/rag/evaluation/datasets/v1/retrieval.json"
V3_DATASET = ROOT / "backend/app/rag/evaluation/datasets/v3/retrieval.json"
V4_DATASET = ROOT / "backend/app/rag/evaluation/datasets/v4/retrieval.json"


def test_ndcg_deduplicates_repeated_ids_and_never_exceeds_one() -> None:
    grades = {"a": 3, "b": 2}
    retrieved = ["a", "a", "b"]
    score = ndcg_at_k(retrieved, grades, 3)
    dcg = (2**3 - 1) + (2**2 - 1) / math.log2(4)  # duplicate "a" gains zero
    idcg = (2**3 - 1) + (2**2 - 1) / math.log2(3)
    assert score < 1.0
    assert score == pytest.approx(dcg / idcg, rel=1e-6)
    assert ndcg_at_k(["a", "a", "b"], grades, 3) == pytest.approx(
        ndcg_at_k(["a", "missing", "b"], grades, 3)
    )


def test_ndcg_zero_relevant_empty_result_and_k_validation() -> None:
    assert ndcg_at_k(["a", "b"], {}, 5) == 0.0
    assert ndcg_at_k([], {"a": 3}, 5) == 0.0
    assert ndcg_at_k(["a"], {"a": 1}, 1) == pytest.approx(1.0)
    with pytest.raises(ValueError, match="k must be positive"):
        ndcg_at_k(["a"], {"a": 1}, 0)


def test_precision_recall_hit_mrr_and_map_edge_cases() -> None:
    relevant = {"a", "c"}
    retrieved = ["x", "a", "a", "c"]
    assert precision_at_k(retrieved, relevant, 5) == pytest.approx(2 / 5)
    assert recall_at_k(retrieved, relevant, 5) == pytest.approx(1.0)
    assert recall_at_k(retrieved, relevant, 1) == 0.0
    assert recall_at_k(["a"], set(), 5) == 0.0
    assert hit_rate_at_k(["a"], relevant, 5) == 1.0
    assert hit_rate_at_k([], relevant, 5) == 0.0
    assert reciprocal_rank(["x", "c", "a"], relevant) == pytest.approx(0.5)
    assert reciprocal_rank(["x"], relevant) == 0.0
    assert average_precision(retrieved, relevant) == pytest.approx((1 / 2 + 2 / 4) / 2)
    assert average_precision(retrieved, set()) == 0.0


def test_percentile_uses_nearest_rank_and_handles_empty_sample() -> None:
    assert percentile([], 95) is None
    assert percentile([5.0], 95) == 5.0
    values = [float(value) for value in range(1, 21)]
    assert percentile(values, 95) == 19.0
    assert percentile(values, 50) == 10.0
    assert percentile(values, 100) == 20.0
    with pytest.raises(ValueError, match="percentile"):
        percentile(values, 101)


def test_retrieval_dataset_split_is_optional_and_reported() -> None:
    dataset = load_retrieval_dataset(V1_DATASET)
    assert all(query.split is None for query in dataset.queries)

    from app.rag.evaluation.runner import evaluate_dataset

    report = asyncio.run(
        evaluate_dataset(
            dataset,
            top_k=3,
            evaluated_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    assert all(strategy.p95_retrieval_latency_ms is None for strategy in report.strategies)
    assert all(
        query.split is None for strategy in report.strategies for query in strategy.per_query
    )
    timed = asyncio.run(
        evaluate_dataset(
            dataset,
            top_k=3,
            evaluated_at=datetime(2026, 1, 1, tzinfo=UTC),
            measure_latency=True,
        )
    )
    for strategy in timed.strategies:
        assert strategy.p95_retrieval_latency_ms is not None
        assert strategy.p95_retrieval_latency_ms >= 0
        if strategy.mean_retrieval_latency_ms is not None:
            assert strategy.p95_retrieval_latency_ms >= strategy.mean_retrieval_latency_ms


def test_heldout_v3_dataset_is_valid_and_uses_supported_source_types() -> None:
    from typing import get_args

    from app.rag.schemas import DocumentSourceType

    dataset = load_retrieval_dataset(V3_DATASET)
    assert dataset.dataset_version == "rag-v3"
    assert len(dataset.queries) == 13
    assert all(query.split == "heldout" for query in dataset.queries)
    allowed = set(get_args(DocumentSourceType))
    assert {document.source_type for document in dataset.documents} <= allowed
    assert {document.tenant_key for document in dataset.documents} == {"org-a", "org-b"}


def test_v4_dataset_has_100_labelled_queries_with_clear_splits() -> None:
    from typing import get_args

    from app.rag.schemas import DocumentSourceType

    dataset = load_retrieval_dataset(V4_DATASET)
    assert dataset.dataset_version == "rag-v4"
    assert len(dataset.documents) == 99
    assert len(dataset.queries) == 100
    assert len({query.query_id for query in dataset.queries}) == 100
    assert len({query.query for query in dataset.queries}) == 100
    assert sum(query.split == "dev" for query in dataset.queries) == 70
    assert sum(query.split == "heldout" for query in dataset.queries) == 30
    assert all(query.split in {"dev", "heldout"} for query in dataset.queries)

    allowed = set(get_args(DocumentSourceType))
    assert {document.source_type for document in dataset.documents} <= allowed
    document_ids = {document.document_id for document in dataset.documents}
    chunk_ids = {document.chunk_id for document in dataset.documents}
    assert len(document_ids) == len(dataset.documents)
    assert len(chunk_ids) == len(dataset.documents)
    expected_categories = {
        "sql_database": 15,
        "pipeline_execution": 12,
        "data_quality": 12,
        "infrastructure_connectivity": 12,
        "schema_migration": 10,
        "worker_job": 10,
        "auth_permissions": 8,
        "configuration_environment": 8,
        "performance_timeout": 7,
        "ambiguous_insufficient": 6,
    }
    for split in ("dev", "heldout"):
        split_queries = [query for query in dataset.queries if query.split == split]
        assert {query.category for query in split_queries} == set(expected_categories)
    for category, expected in expected_categories.items():
        assert sum(query.category == category for query in dataset.queries) == expected

    for query in dataset.queries:
        if query.insufficient_knowledge:
            assert query.relevant_chunks == []
        for label in query.relevant_chunks:
            assert label.document_id in document_ids
            assert label.chunk_id in chunk_ids
            assert label.relevance_grade in {1, 2, 3}
            assert label.rationale.strip()
    assert [query.query_id for query in dataset.queries if query.insufficient_knowledge] == [
        "v4-amb-04",
        "v4-amb-06",
    ]


def test_v4_dev_and_heldout_have_no_near_duplicate_queries() -> None:
    import re

    dataset = load_retrieval_dataset(V4_DATASET)
    pattern = re.compile(r"[a-z0-9_]+")

    def tokens(text: str) -> set[str]:
        return set(pattern.findall(text.casefold()))

    dev = [query for query in dataset.queries if query.split == "dev"]
    heldout = [query for query in dataset.queries if query.split == "heldout"]
    for left in dev:
        left_tokens = tokens(left.query)
        for right in heldout:
            right_tokens = tokens(right.query)
            union = left_tokens | right_tokens
            assert len(left_tokens & right_tokens) / len(union) < 0.45, (
                left.query_id,
                right.query_id,
            )


def test_v4_split_results_are_reported_for_all_strategies() -> None:
    from app.rag.evaluation.runner import STRATEGIES, evaluate_dataset

    dataset = load_retrieval_dataset(V4_DATASET)
    report = asyncio.run(
        evaluate_dataset(dataset, top_k=5, evaluated_at=datetime(2026, 1, 1, tzinfo=UTC))
    )
    assert [item.strategy for item in report.strategies] == list(STRATEGIES)
    # Dense and hybrid now share the same unanswerable false-positive set
    # because hybrid no longer rejects dense-only semantic candidates.
    assert len(report.weak_query_ids) == 20
    assert "v4-amb-01" in report.weak_query_ids
    assert len(report.split_results) == len(STRATEGIES) * 2
    for split, expected_count in (("dev", 70), ("heldout", 30)):
        rows = [item for item in report.split_results if item.split == split]
        assert [item.strategy for item in rows] == list(STRATEGIES)
        assert all(item.query_count == expected_count for item in rows)
        assert all(0.0 <= item.recall_at_k <= 1.0 for item in rows)
        assert all(0.0 <= item.ndcg_at_k <= 1.0 for item in rows)


@pytest.mark.asyncio
async def test_v4_postgres_parent_expansion_and_tie_breaks_are_reproducible() -> None:
    from app.db.session import SessionLocal
    from app.rag.evaluation.runner import evaluate_postgres_dataset

    dataset = load_retrieval_dataset(V4_DATASET)
    keep_documents = {
        "sql-lock-guide-long",
        "sm-migration-lock",
        "sql-unique-violation",
        "wj-lease-expired",
    }
    keep_queries = {"v4-sql-10", "v4-schema-01"}
    mini = dataset.model_copy(
        update={
            "documents": [
                document for document in dataset.documents if document.chunk_id in keep_documents
            ],
            "queries": [query for query in dataset.queries if query.query_id in keep_queries],
        }
    )
    long_document = next(
        document for document in mini.documents if document.chunk_id == "sql-lock-guide-long"
    )
    assert len(long_document.content) > 2000
    assert long_document.content.index("SQLSTATE 55P03") > 2000

    async with SessionLocal() as session:
        first = await evaluate_postgres_dataset(
            mini, session, top_k=5, evaluated_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
    async with SessionLocal() as session:
        second = await evaluate_postgres_dataset(
            mini, session, top_k=5, evaluated_at=datetime(2026, 1, 1, tzinfo=UTC)
        )
    for strategy in first.strategies:
        for query in strategy.per_query:
            assert "sql-lock-guide-long" in query.retrieved_chunk_ids
    first_rankings = {
        (strategy.strategy, query.query_id): query.retrieved_chunk_ids
        for strategy in first.strategies
        for query in strategy.per_query
    }
    second_rankings = {
        (strategy.strategy, query.query_id): query.retrieved_chunk_ids
        for strategy in second.strategies
        for query in strategy.per_query
    }
    assert first_rankings == second_rankings
