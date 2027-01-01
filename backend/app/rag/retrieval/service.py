"""Tenant-scoped retrieval orchestration, provenance, reranking, and bounded selection."""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import UTC, datetime
from uuid import UUID

from app.observability.metrics import metrics
from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProvider
from app.rag.indexing.repository import KnowledgeRepository
from app.rag.retrieval.dense import dense_rank, merge_dense_candidates
from app.rag.retrieval.hybrid import passes_relevance_threshold, reciprocal_rank_fusion
from app.rag.retrieval.mmr import content_similarity, select_mmr
from app.rag.retrieval.query import ConservativeQueryTransformer
from app.rag.retrieval.reranking import Reranker
from app.rag.retrieval.tokens import clamp_text_to_tokens, estimate_tokens
from app.rag.schemas import (
    KnowledgeChunk,
    RetrievalCandidate,
    RetrievalFilter,
    RetrievalResponse,
    RetrievalTrace,
    RetrievedKnowledge,
)
from app.security.redaction import redact_text

logger = logging.getLogger("datasentinel.rag.retrieval")


class RetrievalError(RuntimeError):
    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(category)


class RetrievalService:
    def __init__(
        self,
        repository: KnowledgeRepository,
        *,
        config: RAGConfig | None = None,
        embedder: EmbeddingProvider | None = None,
        reranker: Reranker | None = None,
    ) -> None:
        self.repository = repository
        self.config = config or RAGConfig()
        self.embedder = embedder
        self.reranker = reranker
        self.query_transformer = ConservativeQueryTransformer()

    async def retrieve(
        self,
        organization_id: UUID,
        query: str,
        *,
        strategy: str = "hybrid",
        filters: RetrievalFilter | None = None,
        top_k: int | None = None,
    ) -> RetrievalResponse:
        if strategy == "mmr":
            # Backward-compatible alias: MMR always operates on hybrid results.
            strategy = "hybrid_mmr"
        if strategy not in {
            "dense",
            "sparse",
            "hybrid",
            "hybrid_reranked",
            "hybrid_mmr",
            "hybrid_reranked_mmr",
        }:
            raise ValueError("unsupported retrieval strategy")
        limit = top_k or self.config.retrieval_top_k
        if not 1 <= limit <= 100:
            raise ValueError("top_k must be between 1 and 100")
        transformed = self.query_transformer.transform(query)
        safe_filters = filters or RetrievalFilter()
        started = time.perf_counter()
        errors: list[str] = []
        dense_candidates: list[RetrievalCandidate] = []
        sparse_candidates: list[RetrievalCandidate] = []
        dense_latency: float | None = None
        sparse_latency: float | None = None
        rerank_latency: float | None = None

        if strategy in {
            "dense",
            "hybrid",
            "hybrid_reranked",
            "hybrid_mmr",
            "hybrid_reranked_mmr",
        }:
            if self.embedder is None:
                dense_error = "embedding_provider_unavailable"
            else:
                dense_error = None
                dense_started = time.perf_counter()
                try:
                    vector = await self.embedder.embed_query(transformed.normalized)
                    candidate_k = max(limit, self.config.sparse_candidate_limit)
                    async for batch in self.repository.iter_dense_candidate_batches(
                        organization_id,
                        model_name=self.embedder.model_name,
                        dimensions=self.embedder.dimensions,
                        filters=safe_filters,
                        batch_size=self.config.dense_batch_size,
                    ):
                        dense_candidates = merge_dense_candidates(
                            dense_candidates,
                            dense_rank(batch, vector, top_k=candidate_k),
                            top_k=candidate_k,
                        )
                    dense_latency = max(0.0, (time.perf_counter() - dense_started) * 1_000)
                    metrics.incr("datasentinel_rag_dense_latency_ms_total", dense_latency)
                except Exception as exc:
                    dense_latency = max(0.0, (time.perf_counter() - dense_started) * 1_000)
                    dense_error = "dense_retrieval_failed"
                    logger.warning(
                        "Dense retrieval failed",
                        extra={
                            "event": "rag.retrieval.dense_failed",
                            "exception_type": type(exc).__name__,
                        },
                    )
            if dense_error:
                metrics.incr("datasentinel_rag_dense_failures_total", category=dense_error)
                if strategy == "dense":
                    raise RetrievalError(dense_error)
                errors.append(dense_error)

        if strategy in {
            "sparse",
            "hybrid",
            "hybrid_reranked",
            "hybrid_mmr",
            "hybrid_reranked_mmr",
        }:
            sparse_started = time.perf_counter()
            merged_sparse: dict[UUID, tuple[KnowledgeChunk, float]] = {}
            sparse_coverage: dict[UUID, float] = {}
            try:
                for variant in transformed.variants:
                    found = await self.repository.sparse_candidates_scored(
                        organization_id,
                        query=variant,
                        filters=safe_filters,
                        limit=self.config.sparse_candidate_limit,
                    )
                    for rank, (chunk, score, coverage) in enumerate(found, start=1):
                        prior = merged_sparse.get(chunk.id)
                        fused = score + self.config.sparse_weight / (
                            self.config.hybrid_rrf_k + rank
                        )
                        if prior is None or fused > prior[1]:
                            merged_sparse[chunk.id] = (chunk, fused)
                            sparse_coverage[chunk.id] = coverage
                ordered = sorted(
                    merged_sparse.values(), key=lambda item: (-item[1], str(item[0].id))
                )[: self.config.sparse_candidate_limit]
                sparse_candidates = [
                    RetrievalCandidate(
                        chunk=chunk,
                        retrieval_method="sparse",
                        sparse_rank=rank,
                        sparse_score=score,
                        sparse_coverage=sparse_coverage.get(chunk.id),
                        final_rank=rank,
                    )
                    for rank, (chunk, score) in enumerate(ordered, start=1)
                ]
            except Exception as exc:
                logger.warning(
                    "Sparse retrieval failed",
                    extra={
                        "event": "rag.retrieval.sparse_failed",
                        "exception_type": type(exc).__name__,
                    },
                )
                if strategy == "sparse":
                    raise RetrievalError("sparse_retrieval_failed") from exc
                errors.append("sparse_retrieval_failed")
            sparse_latency = max(0.0, (time.perf_counter() - sparse_started) * 1_000)
            metrics.incr("datasentinel_rag_sparse_latency_ms_total", sparse_latency)

        if strategy == "dense":
            ranked = dense_candidates
        elif strategy == "sparse":
            ranked = sparse_candidates[:limit]
        else:
            ranked = reciprocal_rank_fusion(
                dense_candidates,
                sparse_candidates,
                k=self.config.hybrid_rrf_k,
                dense_weight=self.config.dense_weight,
                sparse_weight=self.config.sparse_weight,
                top_k=max(limit, self.config.reranker_top_n),
            )

        before_threshold = len(ranked)
        ranked = [
            candidate
            for candidate in ranked
            if passes_relevance_threshold(
                candidate,
                min_dense_score=self.config.min_dense_score,
                strong_dense_score=self.config.strong_dense_score,
                min_sparse_score=self.config.min_sparse_score,
                strong_sparse_score=self.config.strong_sparse_score,
                min_sparse_coverage=self.config.min_sparse_coverage,
                dense_only_min=strategy == "dense",
            )
        ]
        if strategy == "dense":
            ranked = [
                candidate.model_copy(update={"dense_rank": index, "final_rank": index})
                for index, candidate in enumerate(ranked, start=1)
            ]
        elif strategy == "sparse":
            ranked = [
                candidate.model_copy(update={"sparse_rank": index, "final_rank": index})
                for index, candidate in enumerate(ranked, start=1)
            ]
        relevance_filtered_count = before_threshold - len(ranked)
        if relevance_filtered_count:
            metrics.incr(
                "datasentinel_rag_threshold_filtered_total",
                relevance_filtered_count,
                strategy=strategy,
            )

        executed_components: list[str] = [strategy]
        if strategy in {"dense", "sparse"}:
            executed_components = [strategy]
        elif strategy in {"hybrid", "hybrid_reranked", "hybrid_mmr", "hybrid_reranked_mmr"}:
            executed_components = ["dense", "sparse", "rrf"]
        rerank_requested = strategy in {"hybrid_reranked", "hybrid_reranked_mmr"}
        mmr_requested = strategy in {"hybrid_mmr", "hybrid_reranked_mmr"}
        rerank_failed = False
        if rerank_requested and self.config.reranker_enabled:
            if self.reranker is None:
                errors.append("reranker_provider_unavailable")
                rerank_failed = True
            elif ranked:
                rerank_started = time.perf_counter()
                try:
                    reranked = await self.reranker.rerank(
                        transformed.normalized,
                        ranked[: self.config.reranker_top_n],
                        top_n=limit,
                    )
                    ranked = [
                        candidate.model_copy(
                            update={
                                "retrieval_method": "reranked",
                                "reranker_score": score,
                                "final_rank": index,
                            }
                        )
                        for index, (candidate, score) in enumerate(reranked, start=1)
                    ]
                    executed_components.append("reranker")
                except Exception as exc:
                    rerank_failed = True
                    errors.append("reranking_provider_failure")
                    logger.warning(
                        "RAG reranking fell back to hybrid order",
                        extra={
                            "event": "rag.retrieval.reranker_fallback",
                            "exception_type": type(exc).__name__,
                        },
                    )
                rerank_latency = max(0.0, (time.perf_counter() - rerank_started) * 1_000)
            elif not ranked:
                executed_components.append("reranker")
        elif rerank_requested and not self.config.reranker_enabled:
            errors.append("reranker_disabled")
        if mmr_requested:
            ranked = select_mmr(
                ranked,
                top_k=max(limit, self.config.reranker_top_n),
                lambda_mult=self.config.mmr_lambda,
                duplicate_similarity_threshold=self.config.duplicate_similarity_threshold,
            )
            executed_components.append("mmr")
        selected = self._suppress_duplicates(ranked, limit)
        context_started = time.perf_counter()
        selected = await self._expand_and_budget(selected, self.config.context_token_budget)
        context_latency = max(0.0, (time.perf_counter() - context_started) * 1_000)
        metrics.incr("datasentinel_rag_context_build_latency_ms_total", context_latency)
        retrieved_at = datetime.now(UTC)
        records = [
            self._provenance(item, index, retrieved_at)
            for index, item in enumerate(selected, start=1)
        ]
        elapsed = max(0.0, (time.perf_counter() - started) * 1_000)
        metrics.incr("datasentinel_rag_retrieval_requests_total", strategy=strategy)
        metrics.incr(
            "datasentinel_rag_retrieved_candidates_total",
            len(dense_candidates) + len(sparse_candidates),
        )
        metrics.incr("datasentinel_rag_final_context_chunks_total", len(records))
        if not records:
            metrics.incr("datasentinel_rag_empty_retrievals_total")
        trace = RetrievalTrace(
            original_query=transformed.original,
            transformed_queries=list(transformed.variants),
            strategy=strategy,  # type: ignore[arg-type]
            tenant_id=organization_id,
            candidate_count=len(dense_candidates) + len(sparse_candidates),
            final_count=len(records),
            dense_latency_ms=dense_latency,
            sparse_latency_ms=sparse_latency,
            rerank_latency_ms=rerank_latency,
            total_latency_ms=elapsed,
            empty=not records,
            rerank_failed=rerank_failed,
            relevance_filtered_count=relevance_filtered_count,
            error_categories=errors,
            executed_components=executed_components,
        )
        return RetrievalResponse(records=records, trace=trace)

    def _suppress_duplicates(
        self, ranked: list[RetrievalCandidate], top_k: int
    ) -> list[RetrievalCandidate]:
        selected: list[RetrievalCandidate] = []
        hashes: set[str] = set()
        for candidate in ranked:
            if candidate.chunk.content_hash in hashes:
                continue
            if any(self._is_near_duplicate(candidate.chunk, kept.chunk) for kept in selected):
                continue
            hashes.add(candidate.chunk.content_hash)
            selected.append(candidate)
            if len(selected) >= top_k:
                break
        return selected

    def _text_similarity_threshold(self) -> float:
        return min(self.config.duplicate_similarity_threshold, 0.85)

    def _is_near_duplicate(self, left: KnowledgeChunk, right: KnowledgeChunk) -> bool:
        if left.content_hash == right.content_hash:
            return True
        return content_similarity(left.content, right.content) >= self._text_similarity_threshold()

    async def _expand_and_budget(
        self, candidates: list[RetrievalCandidate], token_budget: int
    ) -> list[RetrievalCandidate]:
        remaining = token_budget
        selected: list[RetrievalCandidate] = []
        seen_context_ids: set[UUID] = set()
        parent_map = await self.repository.get_parents([item.chunk for item in candidates])
        for item in candidates:
            chunk = item.chunk
            parent = parent_map.get(chunk.parent_id) if chunk.parent_id is not None else None
            context_id = parent.id if parent is not None else chunk.id
            if context_id in seen_context_ids:
                continue
            content = parent.content if parent is not None else chunk.content
            estimated_tokens = estimate_tokens(content, self.config.tokenizer_model)
            if estimated_tokens > remaining:
                if remaining <= 0:
                    break
                content = clamp_text_to_tokens(content, remaining, self.config.tokenizer_model)
                if not content.strip():
                    break
                estimated_tokens = estimate_tokens(content, self.config.tokenizer_model)
            safe_content = redact_text(content, max_length=len(content) + 1)
            if any(
                content_similarity(safe_content, kept.chunk.content)
                >= self._text_similarity_threshold()
                for kept in selected
            ):
                continue
            expanded = chunk.model_copy(update={"content": safe_content})
            selected.append(item.model_copy(update={"chunk": expanded}))
            seen_context_ids.add(context_id)
            remaining -= estimated_tokens
            metrics.incr("datasentinel_rag_context_estimated_tokens_total", estimated_tokens)
        return selected

    @staticmethod
    def _provenance(
        candidate: RetrievalCandidate, rank: int, retrieved_at: datetime
    ) -> RetrievedKnowledge:
        chunk = candidate.chunk
        handle_digest = hashlib.sha256(
            f"datasentinel-rag-v1:{chunk.organization_id}:{chunk.id}:{chunk.document_version}".encode()
        ).hexdigest()[:24]
        return RetrievedKnowledge(
            evidence_handle=f"rk_{handle_digest}",
            document_id=chunk.document_id,
            document_version=chunk.document_version,
            chunk_id=chunk.id,
            parent_chunk_id=chunk.parent_id,
            source_type=chunk.source_type,
            source_reference=redact_text(chunk.source_reference, 1_000),
            title=redact_text(chunk.title, 500),
            section_path=[redact_text(item, 500) for item in chunk.section_path],
            location=redact_text(chunk.location, 200) if chunk.location else None,
            content=chunk.content,
            retrieval_method=candidate.retrieval_method,
            dense_rank=candidate.dense_rank,
            sparse_rank=candidate.sparse_rank,
            dense_score=candidate.dense_score,
            sparse_score=candidate.sparse_score,
            reranker_score=candidate.reranker_score,
            final_rank=rank,
            retrieved_at=retrieved_at,
        )
