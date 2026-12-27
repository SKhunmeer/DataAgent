"""Exact cosine dense ranking over a tenant- and model-filtered candidate set."""

import math
from uuid import UUID

from app.rag.schemas import KnowledgeChunk, RetrievalCandidate


class DenseCandidateLimitError(RuntimeError):
    pass


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(item * item for item in left))
    right_norm = math.sqrt(sum(item * item for item in right))
    return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0


def dense_rank(
    chunks: list[KnowledgeChunk], query_vector: list[float], *, top_k: int
) -> list[RetrievalCandidate]:
    scored = [
        (chunk, cosine_similarity(chunk.embedding, query_vector))
        for chunk in chunks
        if chunk.embedding is not None and len(chunk.embedding) == len(query_vector)
    ]
    scored.sort(key=lambda item: (-item[1], str(item[0].id)))
    return [
        RetrievalCandidate(
            chunk=chunk,
            retrieval_method="dense",
            dense_rank=rank,
            dense_score=score,
            final_rank=rank,
        )
        for rank, (chunk, score) in enumerate(scored[:top_k], start=1)
    ]


def merge_dense_candidates(
    current: list[RetrievalCandidate],
    batch: list[RetrievalCandidate],
    *,
    top_k: int,
) -> list[RetrievalCandidate]:
    """Keep a deterministic global top-K while scanning vector batches."""
    by_id: dict[UUID, RetrievalCandidate] = {item.chunk.id: item for item in current}
    by_id.update({item.chunk.id: item for item in batch})
    ordered = sorted(
        by_id.values(),
        key=lambda item: (-(item.dense_score or 0.0), str(item.chunk.id)),
    )[:top_k]
    return [
        item.model_copy(update={"dense_rank": rank, "final_rank": rank})
        for rank, item in enumerate(ordered, start=1)
    ]
