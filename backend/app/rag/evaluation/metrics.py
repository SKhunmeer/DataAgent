"""Deterministic graded-relevance retrieval metrics, separate from diagnosis scoring."""

from __future__ import annotations

import math
from collections.abc import Sequence


def precision_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if k < 1:
        raise ValueError("k must be positive")
    return len(set(retrieved[:k]) & relevant) / k


def recall_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if k < 1:
        raise ValueError("k must be positive")
    return len(set(retrieved[:k]) & relevant) / len(relevant) if relevant else 0.0


def reciprocal_rank(retrieved: Sequence[str], relevant: set[str]) -> float:
    return next((1.0 / rank for rank, item in enumerate(retrieved, 1) if item in relevant), 0.0)


def ndcg_at_k(retrieved: Sequence[str], grades: dict[str, int], k: int) -> float:
    """Normalized DCG using the first occurrence of each retrieved ID only.

    Duplicate IDs in a ranking must not gain relevance more than once. Repeated
    items keep their original rank positions and are counted as zero gain.
    """
    if k < 1:
        raise ValueError("k must be positive")
    seen: set[str] = set()
    dcg = 0.0
    for rank, item in enumerate(retrieved[:k], 1):
        if item in seen:
            continue
        seen.add(item)
        grade = grades.get(item, 0)
        if grade:
            dcg += (2**grade - 1) / math.log2(rank + 1)
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum((2**grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(ideal, 1))
    return dcg / idcg if idcg else 0.0


def hit_rate_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    return float(bool(set(retrieved[:k]) & relevant))


def percentile(values: Sequence[float], percentile_value: float) -> float | None:
    """Return the nearest-rank percentile, or None for an empty sample."""
    if not values:
        return None
    if not 0 <= percentile_value <= 100:
        raise ValueError("percentile must be between 0 and 100")
    ordered = sorted(values)
    if percentile_value == 0:
        return ordered[0]
    rank = math.ceil(percentile_value / 100 * len(ordered))
    return ordered[min(len(ordered), max(1, rank)) - 1]


def average_precision(retrieved: Sequence[str], relevant: set[str]) -> float:
    if not relevant:
        return 0.0
    hits = 0
    total = 0.0
    seen: set[str] = set()
    for rank, item in enumerate(retrieved, 1):
        if item in seen:
            continue
        seen.add(item)
        if item in relevant:
            hits += 1
            total += hits / rank
    return total / len(relevant)
