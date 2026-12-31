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
