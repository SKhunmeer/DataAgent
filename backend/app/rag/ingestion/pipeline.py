"""Retry-safe ingestion orchestration with version replacement and idempotent skips."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Protocol

from app.observability.metrics import metrics
from app.rag.config import RAGConfig
from app.rag.embeddings.base import EmbeddingProvider, EmbeddingProviderError
from app.rag.indexing.repository import KnowledgeRepository
from app.rag.ingestion.chunking.structure import StructureAwareChunker, deduplicate_chunks
from app.rag.ingestion.parsers.text import parse_document
from app.rag.schemas import IngestionOutcome, KnowledgeDocumentInput
from app.security.redaction import redact_json, redact_text

logger = logging.getLogger("datasentinel.rag.ingestion")


class DocumentSource(Protocol):
    async def iter_documents(self) -> AsyncIterator[KnowledgeDocumentInput]: ...


class IngestionService:
    def __init__(
        self,
        repository: KnowledgeRepository,
        *,
        config: RAGConfig | None = None,
        embedder: EmbeddingProvider | None = None,
        chunker: StructureAwareChunker | None = None,
    ) -> None:
        self.repository = repository
        self.config = config or RAGConfig()
        self.embedder = embedder
        self.chunker = chunker or StructureAwareChunker(self.config)

    async def ingest(self, document: KnowledgeDocumentInput) -> IngestionOutcome:
        metrics.incr("datasentinel_rag_ingestions_total", outcome="attempt")
        safe_reference = redact_text(document.source_reference, 1_000)
        sanitized = document.model_copy(
            update={
                "source_reference": safe_reference,
                "title": redact_text(document.title, 500),
                "metadata": redact_json(document.metadata),
            }
        )
        try:
            parsed = parse_document(sanitized, max_bytes=self.config.max_document_bytes)
            metadata_hash = hashlib.sha256(
                json.dumps(
                    {
                        "source_type": sanitized.source_type,
                        "title": parsed.title,
                        "media_type": sanitized.media_type,
                        "metadata": parsed.metadata,
                        "access_roles": sorted(sanitized.access_roles),
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            drafts = deduplicate_chunks(
                self.chunker.chunk(parsed),
                overlap_threshold=self.config.duplicate_similarity_threshold,
            )
            indexed_drafts = [item for item in drafts if not item.is_parent]
            embedding_model = self.embedder.model_name if self.embedder else None
            embedding_dimensions = self.embedder.dimensions if self.embedder else None
            existing = await self.repository.document_state(
                sanitized.organization_id, sanitized.source_reference
            )
            if (
                existing is not None
                and existing.status == "ready"
                and existing.content_hash == parsed.content_hash
                and existing.metadata_hash == metadata_hash
                and existing.embedding_model == embedding_model
                and existing.embedding_dimensions == embedding_dimensions
            ):
                await self.repository.session.rollback()
                metrics.incr("datasentinel_rag_ingestions_total", outcome="unchanged")
                metrics.incr("datasentinel_rag_duplicate_documents_total")
                return IngestionOutcome(
                    status="unchanged",
                    document_id=existing.document_id,
                    document_version=existing.version,
                    chunk_count=0,
                    content_hash=parsed.content_hash,
                    metadata_hash=metadata_hash,
                    embedding_model=embedding_model,
                )
            await self.repository.session.rollback()

            vectors: dict[str, list[float]] = {}
            if self.embedder is not None and indexed_drafts:
                batch = await self.embedder.embed_documents([item.text for item in indexed_drafts])
                if batch.model != embedding_model or batch.dimensions != embedding_dimensions:
                    raise EmbeddingProviderError("embedding_contract_mismatch")
                if len(batch.vectors) != len(indexed_drafts):
                    raise EmbeddingProviderError("response_count_mismatch")
                vectors = {
                    item.child_key: vector
                    for item, vector in zip(indexed_drafts, batch.vectors, strict=True)
                }
            stored = await self.repository.replace_document(
                sanitized,
                title=parsed.title,
                content_hash=parsed.content_hash,
                metadata_hash=metadata_hash,
                metadata=parsed.metadata,
                chunks=drafts,
                embeddings_by_child_key=vectors,
                embedding_model=embedding_model,
                embedding_dimensions=embedding_dimensions,
            )
            await self.repository.session.commit()
            metrics.incr("datasentinel_rag_ingestions_total", outcome="success")
            metrics.incr("datasentinel_rag_documents_processed_total")
            metrics.incr("datasentinel_rag_chunks_processed_total", len(drafts))
            return IngestionOutcome(
                status="ingested",
                document_id=stored.document_id,
                document_version=stored.version,
                chunk_count=len(drafts),
                content_hash=parsed.content_hash,
                metadata_hash=metadata_hash,
                embedding_model=embedding_model,
            )
        except asyncio.CancelledError:
            await self.repository.session.rollback()
            raise
        except (ValueError, EmbeddingProviderError) as exc:
            await self._record_failure(
                sanitized,
                "embedding_failure"
                if isinstance(exc, EmbeddingProviderError)
                else "validation_failure",
            )
            return IngestionOutcome(
                status="failed",
                error_category=(
                    exc.category
                    if isinstance(exc, EmbeddingProviderError)
                    else "validation_failure"
                ),
            )
        except Exception as exc:
            await self._record_failure(sanitized, "storage_failure")
            logger.error(
                "RAG ingestion failed (database code %s, constraint %s)",
                getattr(getattr(exc, "orig", None), "sqlstate", None),
                getattr(getattr(exc, "orig", None), "constraint_name", None),
                extra={
                    "event": "rag.ingestion.failed",
                    "source_type": sanitized.source_type,
                    "exception_type": type(exc).__name__,
                    "database_error_code": getattr(getattr(exc, "orig", None), "sqlstate", None),
                    "database_constraint": getattr(
                        getattr(exc, "orig", None), "constraint_name", None
                    ),
                },
            )
            return IngestionOutcome(status="failed", error_category="storage_failure")

    async def _record_failure(self, document: KnowledgeDocumentInput, category: str) -> None:
        await self.repository.session.rollback()
        try:
            await self.repository.mark_failed(document, category)
            await self.repository.session.commit()
        except Exception:
            await self.repository.session.rollback()
            logger.error(
                "RAG ingestion failure status could not be persisted",
                extra={
                    "event": "rag.ingestion.failure_record_failed",
                    "source_type": document.source_type,
                    "category": category,
                },
            )
        metrics.incr("datasentinel_rag_ingestions_total", outcome="failure")

    async def delete(self, organization_id, source_reference: str) -> bool:
        deleted = await self.repository.delete_document(
            organization_id, redact_text(source_reference, 1_000)
        )
        await self.repository.session.commit()
        if deleted:
            metrics.incr("datasentinel_rag_documents_deleted_total")
        return deleted


async def ingest_source(
    service: IngestionService, source: DocumentSource
) -> list[IngestionOutcome]:
    outcomes: list[IngestionOutcome] = []
    async for document in source.iter_documents():
        outcomes.append(await service.ingest(document))
    return outcomes
