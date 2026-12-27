"""Reciprocal Rank Fusion with independently weighted dense and sparse inputs."""

from app.rag.schemas import KnowledgeChunk, RetrievalCandidate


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
    ordered = sorted(
        candidates.values(), key=lambda item: (-float(item["score"]), str(item["chunk"].id))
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
                fusion_score=float(item["score"]),
                final_rank=rank,
            )
        )
    return result
