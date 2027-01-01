"""Reciprocal Rank Fusion with independently weighted dense and sparse inputs."""

from app.rag.schemas import KnowledgeChunk, RetrievalCandidate


def passes_relevance_threshold(
    candidate: RetrievalCandidate,
    *,
    min_dense_score: float,
    strong_dense_score: float,
    min_sparse_score: float,
    strong_sparse_score: float = 1.0,
    min_sparse_coverage: float = 0.0,
    dense_only_min: bool = True,
) -> bool:
    """Apply configurable floors to each independent retrieval signal.

    A candidate is relevant when either signal clears its calibrated floor.
    Hybrid retrieval must not discard a semantic-only candidate that dense
    retrieval accepts, and sparse-only candidates remain valid when dense
    retrieval has no matching vector.

    PostgreSQL ts_rank_cd gives about 0.1 per matched query term, so the sparse
    floor is low. Ordinary natural-language sparse candidates must also cover a
    minimum fraction of the query terms. Exact technical-identifier boosts (or
    unusually high lexical scores) pass at strong_sparse_score without the
    coverage check. The strong score thresholds are retained for configuration
    compatibility and diagnostics; the minimum floors gate acceptance.

    ``dense_only_min`` is kept for backward-compatible callers and no longer
    changes the policy: dense acceptance is identical in dense and hybrid runs.
    """
    del dense_only_min, strong_dense_score
    dense = candidate.dense_score
    sparse = candidate.sparse_score
    dense_ok = dense is not None and dense >= min_dense_score
    sparse_ok = False
    if sparse is not None and sparse >= min_sparse_score:
        sparse_ok = (
            sparse >= strong_sparse_score
            or candidate.sparse_coverage is None
            or candidate.sparse_coverage >= min_sparse_coverage
        )
    return dense_ok or sparse_ok


def reciprocal_rank_fusion(
    dense: list[RetrievalCandidate],
    sparse: list[RetrievalCandidate],
    *,
    k: int = 60,
    dense_weight: float = 1.0,
    sparse_weight: float = 1.0,
    top_k: int = 20,
) -> list[RetrievalCandidate]:
    if k < 1 or dense_weight < 0 or sparse_weight < 0:
        raise ValueError("RRF k must be positive and weights must be nonnegative")
    candidates: dict[str, dict[str, object]] = {}
    for method, rows, weight in (("dense", dense, dense_weight), ("sparse", sparse, sparse_weight)):
        for row in rows:
            key = str(row.chunk.id)
            item = candidates.setdefault(key, {"chunk": row.chunk, "score": 0.0})
            item["score"] = float(item["score"]) + weight / (k + row.final_rank)
            item[f"{method}_rank"] = row.final_rank
            item[f"{method}_score"] = getattr(row, f"{method}_score")
            if method == "sparse" and row.sparse_coverage is not None:
                item["sparse_coverage"] = row.sparse_coverage
    ordered = sorted(
        candidates.values(),
        key=lambda item: (
            -float(item["score"]),
            -float(item.get("sparse_score") or 0.0),
            -float(item.get("dense_score") or 0.0),
            str(item["chunk"].id),
        ),
    )
    result: list[RetrievalCandidate] = []
    for rank, item in enumerate(ordered[:top_k], start=1):
        chunk = item["chunk"]
        if not isinstance(chunk, KnowledgeChunk):
            continue
        result.append(
            RetrievalCandidate(
                chunk=chunk,
                retrieval_method="hybrid",
                dense_rank=item.get("dense_rank"),
                sparse_rank=item.get("sparse_rank"),
                dense_score=item.get("dense_score"),
                sparse_score=item.get("sparse_score"),
                sparse_coverage=item.get("sparse_coverage"),
                fusion_score=float(item["score"]),
                final_rank=rank,
            )
        )
    return result
