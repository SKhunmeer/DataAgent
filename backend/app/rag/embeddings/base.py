"""Typed embedding provider boundary with strict dimensionality validation."""

import math
from collections.abc import Sequence
from typing import Protocol

from app.rag.schemas import EmbeddingBatch


class EmbeddingProviderError(RuntimeError):
    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


class EmbeddingProvider(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch: ...

    async def embed_query(self, text: str) -> list[float]: ...


def validate_embedding_batch(
    vectors: Sequence[Sequence[float]], *, model: str, dimensions: int, expected_count: int
) -> EmbeddingBatch:
    if len(vectors) != expected_count:
        raise EmbeddingProviderError("response_count_mismatch")
    if any(len(vector) != dimensions for vector in vectors):
        raise EmbeddingProviderError("dimension_mismatch")
    normalized: list[list[float]] = []
    for vector in vectors:
        values = [float(value) for value in vector]
        if any(not math.isfinite(value) for value in values):
            raise EmbeddingProviderError("non_finite_vector")
        if not any(values):
            raise EmbeddingProviderError("zero_vector")
        normalized.append(values)
    return EmbeddingBatch(model=model, dimensions=dimensions, vectors=normalized)
