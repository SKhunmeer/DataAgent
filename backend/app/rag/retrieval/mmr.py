"""MMR selection and duplicate suppression across chunks and source documents."""

import re

from app.rag.retrieval.dense import cosine_similarity
from app.rag.schemas import RetrievalCandidate


def _token_jaccard(left: str, right: str) -> float:
    a = set(re.findall(r"\w+", left.casefold()))
    b = set(re.findall(r"\w+", right.casefold()))
    return len(a & b) / len(a | b) if a or b else 0.0


def select_mmr(
    candidates: list[RetrievalCandidate],
    *,
    top_k: int,
    lambda_mult: float = 0.7,
    duplicate_similarity_threshold: float = 0.94,
) -> list[RetrievalCandidate]:
    if not 0 <= lambda_mult <= 1:
        raise ValueError("lambda_mult must be between 0 and 1")
    remaining = candidates.copy()
    selected: list[RetrievalCandidate] = []
    source_counts: dict[str, int] = {}
    while remaining and len(selected) < top_k:
        best: RetrievalCandidate | None = None
        best_score = float("-inf")
        for candidate in remaining:
            relevance = (
                candidate.fusion_score or candidate.dense_score or candidate.sparse_score or 0.0
            )
            relevance = relevance / (1.0 + relevance) if relevance > 0 else 0.0
            similarities: list[float] = []
            for item in selected:
                if candidate.chunk.embedding and item.chunk.embedding:
                    similarities.append(
                        cosine_similarity(candidate.chunk.embedding, item.chunk.embedding)
                    )
                else:
                    similarities.append(_token_jaccard(candidate.chunk.content, item.chunk.content))
            redundancy = max(similarities, default=0.0)
            if redundancy >= duplicate_similarity_threshold:
                continue
            source_penalty = source_counts.get(str(candidate.chunk.document_id), 0) * 0.05
            score = lambda_mult * relevance - (1 - lambda_mult) * redundancy - source_penalty
            if score > best_score or (
                score == best_score and best and str(candidate.chunk.id) < str(best.chunk.id)
            ):
                best, best_score = candidate, score
        if best is None:
            break
        selected.append(
            best.model_copy(update={"retrieval_method": "mmr", "final_rank": len(selected) + 1})
        )
        key = str(best.chunk.document_id)
        source_counts[key] = source_counts.get(key, 0) + 1
        remaining = [item for item in remaining if item.chunk.id != best.chunk.id]
    return selected
