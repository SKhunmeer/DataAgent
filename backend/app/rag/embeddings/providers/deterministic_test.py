"""Deterministic lexical vectors for tests and fixture evaluation only."""

import hashlib
import math
import re
from collections.abc import Sequence

from app.rag.embeddings.base import validate_embedding_batch
from app.rag.schemas import EmbeddingBatch

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.$-]*|\d+")


class DeterministicTestEmbeddingProvider:
    """Stable feature-hash vectors; never use for production indexing or quality claims."""

    def __init__(self, dimensions: int = 128) -> None:
        if dimensions < 8:
            raise ValueError("test embedding dimensions must be at least 8")
        self._dimensions = dimensions
        self._name = f"deterministic-test-hash-v1-{dimensions}d"

    @property
    def model_name(self) -> str:
        return self._name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self._dimensions
        tokens = _TOKEN_RE.findall(text.casefold())
        for token in tokens:
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self._dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign
        norm = math.sqrt(sum(value * value for value in vector))
        if norm:
            vector = [value / norm for value in vector]
        return vector

    async def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch:
        if any(not text.strip() for text in texts):
            raise ValueError("test embedding input must not be blank")
        return validate_embedding_batch(
            [self._vector(text) for text in texts],
            model=self._name,
            dimensions=self._dimensions,
            expected_count=len(texts),
        )

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text])).vectors[0]
