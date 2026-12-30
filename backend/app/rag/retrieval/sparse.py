"""Deterministic lexical baseline for exact technical identifiers and fixture evaluation."""

import re

from app.rag.schemas import KnowledgeChunk, RetrievalCandidate

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_.$-]*|\d+")


def _metadata_identifier_values(metadata: dict[str, object] | None) -> list[str]:
    if not metadata:
        return []
    return [
        value
        for key, value in sorted(metadata.items())
        if key.endswith("_identifier") and isinstance(value, str) and value.strip()
    ]


def lexical_score(
    query: str,
    content: str,
    title: str = "",
    *,
    metadata: dict[str, object] | None = None,
) -> float:
    query_tokens = [item.casefold() for item in _TOKEN.findall(query)]
    metadata_text = " ".join(_metadata_identifier_values(metadata))
    content_tokens = [
        item.casefold() for item in _TOKEN.findall(f"{title} {content} {metadata_text}")
    ]
    if not query_tokens or not content_tokens:
        return 0.0
    distinct = set(query_tokens)
    overlap = sum(1 for token in distinct if token in content_tokens)
    exact = sum(
        2.0
        for token in distinct
        if any(len(token) >= 3 and token in item for item in content_tokens)
    )
    phrase = 1.0 if query.casefold() in content.casefold() else 0.0
    return overlap / len(distinct) + exact / (2 * len(distinct)) + phrase


def lexical_coverage(
    query: str,
    content: str,
    title: str = "",
    *,
    metadata: dict[str, object] | None = None,
) -> float:
    query_tokens = {item.casefold() for item in _TOKEN.findall(query)}
    if not query_tokens:
        return 0.0
    metadata_text = " ".join(_metadata_identifier_values(metadata))
    content_tokens = {
        item.casefold() for item in _TOKEN.findall(f"{title} {content} {metadata_text}")
    }
    return len(query_tokens & content_tokens) / len(query_tokens)


def sparse_rank(
    chunks: list[KnowledgeChunk], query: str, *, top_k: int
) -> list[RetrievalCandidate]:
    ranked = [
        (
            chunk,
            lexical_score(query, chunk.content, chunk.title, metadata=chunk.metadata),
            lexical_coverage(query, chunk.content, chunk.title, metadata=chunk.metadata),
        )
        for chunk in chunks
    ]
    ranked = [item for item in ranked if item[1] > 0]
    ranked.sort(key=lambda item: (-item[1], str(item[0].id)))
    return [
        RetrievalCandidate(
            chunk=chunk,
            retrieval_method="sparse",
            sparse_rank=rank,
            sparse_score=score,
            sparse_coverage=coverage,
            final_rank=rank,
        )
        for rank, (chunk, score, coverage) in enumerate(ranked[:top_k], start=1)
    ]
