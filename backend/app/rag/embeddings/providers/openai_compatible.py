"""Async OpenAI-compatible embeddings through the existing configured provider settings."""

import asyncio
import logging
from collections.abc import Sequence

from langchain_openai import OpenAIEmbeddings

from app.config import Settings, get_settings
from app.observability.metrics import metrics
from app.rag.embeddings.base import (
    EmbeddingProviderError,
    validate_embedding_batch,
)

logger = logging.getLogger("datasentinel.rag.embeddings")


class OpenAICompatibleEmbeddingProvider:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        if not self._settings.openai_api_key.strip():
            raise EmbeddingProviderError("provider_unavailable")
        if not self._settings.rag_embedding_model.strip():
            raise EmbeddingProviderError("embedding_model_unconfigured")
        self._name = self._settings.rag_embedding_model
        self._dimensions = self._settings.rag_embedding_dimensions
        self._client = OpenAIEmbeddings(
            model=self._name,
            api_key=self._settings.openai_api_key,
            base_url=self._settings.openai_base_url,
            dimensions=self._dimensions,
            request_timeout=self._settings.rag_embedding_timeout_seconds,
            max_retries=0,
        )

    @property
    def model_name(self) -> str:
        return self._name

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed_documents(self, texts: Sequence[str]):
        if not texts or any(not item.strip() for item in texts):
            raise EmbeddingProviderError("invalid_input")
        batch_size = self._settings.rag_embedding_batch_size
        combined: list[list[float]] = []
        for offset in range(0, len(texts), batch_size):
            batch = texts[offset : offset + batch_size]
            vectors = await self._embed_with_retry(batch)
            validated = validate_embedding_batch(
                vectors,
                model=self._name,
                dimensions=self._dimensions,
                expected_count=len(batch),
            )
            combined.extend(validated.vectors)
        metrics.incr("datasentinel_rag_embedding_documents_total", len(combined))
        from app.rag.schemas import EmbeddingBatch

        return EmbeddingBatch(model=self._name, dimensions=self._dimensions, vectors=combined)

    async def embed_query(self, text: str) -> list[float]:
        result = await self.embed_documents([text])
        return result.vectors[0]

    async def _embed_with_retry(self, texts: Sequence[str]) -> list[list[float]]:
        retries = self._settings.rag_embedding_max_retries
        for attempt in range(retries + 1):
            try:
                return await asyncio.wait_for(
                    self._client.aembed_documents(list(texts)),
                    timeout=self._settings.rag_embedding_timeout_seconds,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                category = _embedding_error_category(exc)
                if category in {"timeout", "rate_limit", "remote"} and attempt < retries:
                    metrics.incr("datasentinel_rag_embedding_retries_total")
                    await asyncio.sleep(
                        self._settings.rag_embedding_retry_backoff_seconds * (2**attempt)
                    )
                    continue
                metrics.incr("datasentinel_rag_embedding_failures_total", category=category)
                logger.warning(
                    "Embedding provider request failed",
                    extra={"event": "rag.embedding.failed", "category": category},
                )
                raise EmbeddingProviderError(category) from exc
        raise EmbeddingProviderError("provider_error")


def _embedding_error_category(exc: Exception) -> str:
    class_name = type(exc).__name__.casefold()
    status = getattr(exc, "status_code", None)
    if "auth" in class_name or status == 401:
        return "authentication"
    if "timeout" in class_name or isinstance(exc, TimeoutError):
        return "timeout"
    if "ratelimit" in class_name or status == 429:
        return "rate_limit"
    if "badrequest" in class_name or status in {400, 404, 422}:
        return "invalid_request"
    if isinstance(status, int) and status >= 500:
        return "remote"
    if any(part in class_name for part in ("connection", "serviceunavailable", "internalserver")):
        return "remote"
    return "provider_error"
