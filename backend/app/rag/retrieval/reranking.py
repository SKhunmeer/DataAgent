"""Reranker interface and optional credential-gated compatible HTTP implementation."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Protocol

import httpx

from app.observability.metrics import metrics
from app.rag.schemas import RetrievalCandidate

logger = logging.getLogger("datasentinel.rag.reranking")


class Reranker(Protocol):
    async def rerank(
        self, query: str, candidates: list[RetrievalCandidate], *, top_n: int
    ) -> list[tuple[RetrievalCandidate, float]]: ...


class CompatibleHttpReranker:
    """Cohere-shaped `/rerank` adapter; construction never sends a request."""

    def __init__(self, url: str, api_key: str, model: str, timeout: float = 10) -> None:
        if not url.strip() or not api_key.strip() or not model.strip():
            raise ValueError("reranker URL, key, and model must be configured")
        self.url = url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def rerank(
        self, query: str, candidates: list[RetrievalCandidate], *, top_n: int
    ) -> list[tuple[RetrievalCandidate, float]]:
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.url,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={
                        "model": self.model,
                        "query": query,
                        "documents": [item.chunk.content for item in candidates],
                        "top_n": min(top_n, len(candidates)),
                        "return_documents": False,
                    },
                )
                response.raise_for_status()
                payload = response.json()
            entries = payload.get("results")
            if not isinstance(entries, list):
                raise ValueError("reranker response has no results list")
            result: list[tuple[RetrievalCandidate, float]] = []
            used: set[int] = set()
            for entry in entries:
                index = entry.get("index") if isinstance(entry, dict) else None
                score = entry.get("relevance_score") if isinstance(entry, dict) else None
                if (
                    not isinstance(index, int)
                    or index < 0
                    or index >= len(candidates)
                    or index in used
                    or not isinstance(score, int | float)
                ):
                    raise ValueError("reranker response contains an invalid result")
                used.add(index)
                result.append((candidates[index], float(score)))
            result.sort(key=lambda item: (-item[1], str(item[0].chunk.id)))
            return result[:top_n]
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            metrics.incr("datasentinel_rag_reranker_failures_total")
            logger.warning(
                "RAG reranking failed",
                extra={"event": "rag.reranker.failed", "exception_type": type(exc).__name__},
            )
            raise RuntimeError("reranking_provider_failure") from exc
        finally:
            metrics.incr(
                "datasentinel_rag_reranker_duration_ms_total",
                max(0.0, (time.perf_counter() - started) * 1_000),
            )
