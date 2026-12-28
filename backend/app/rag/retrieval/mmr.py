"""MMR selection and duplicate suppression across chunks and source documents."""

import re

from app.rag.retrieval.dense import cosine_similarity
from app.rag.schemas import RetrievalCandidate


def _token_jaccard(left: str, right: str) -> float:
    a = set(re.findall(r"\w+", left.casefold()))
    b = set(re.findall(r"\w+", right.casefold()))
    return len(a & b) / len(a | b) if a or b else 0.0


def content_similarity(left: str, right: str) -> float:
    return _token_jaccard(left, right)


def select_mmr(
    candidates: list[RetrievalCandidate],
    *,
    top_k: int,
    lambda_mult: float = 0.7,
    duplicate_similarity_threshold: float = 0.94,
) -> list[RetrievalCandidate]:
    if not 0 <= lambda_mult <= 1:
        raise ValueError("lambda_mult must be between 0 and 1")
    if top_k < 1:
        return []
    remaining = candidates.copy()
    selected: list[RetrievalCandidate] = []
    source_counts: dict[str, int] = {}
    if any(item.reranker_score is not None for item in candidates):
        raw_relevance = {item.chunk.id: item.reranker_score or 0.0 for item in candidates}
        minimum = min(raw_relevance.values(), default=0.0)
        maximum = max(raw_relevance.values(), default=0.0)
        relevance_scores = {
            key: (value - minimum) / (maximum - minimum) if maximum > minimum else 1.0
            for key, value in raw_relevance.items()
        }
    elif any(item.fusion_score is not None for item in candidates):
        maximum = max((item.fusion_score or 0.0 for item in candidates), default=0.0)
        relevance_scores = {
            item.chunk.id: (item.fusion_score or 0.0) / maximum if maximum > 0 else 0.0
            for item in candidates
        }
    elif any(item.dense_score is not None for item in candidates):
        relevance_scores = {
            item.chunk.id: max(
                0.0,
                min(
                    1.0, ((item.dense_score if item.dense_score is not None else -1.0) + 1.0) / 2.0
                ),
            )
            for item in candidates
        }
    else:
        maximum = max((item.sparse_score or 0.0 for item in candidates), default=0.0)
        relevance_scores = {
            item.chunk.id: (item.sparse_score or 0.0) / maximum if maximum > 0 else 0.0
            for item in candidates
        }
    while remaining and len(selected) < top_k:
        best: RetrievalCandidate | None = None
        best_score = float("-inf")
        for candidate in remaining:
            relevance = relevance_scores[candidate.chunk.id]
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
