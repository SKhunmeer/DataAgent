"""SQLAlchemy repository with tenant predicates at every retrieval boundary."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge import KnowledgeChunk as KnowledgeChunkRow
from app.models.knowledge import KnowledgeDocument as KnowledgeDocumentRow
from app.rag.schemas import (
    ChunkDraft,
    KnowledgeChunk,
    KnowledgeDocumentInput,
    RetrievalFilter,
)


@dataclass(frozen=True)
class DocumentIndexState:
    document_id: uuid.UUID
    version: int
    content_hash: str
    metadata_hash: str
    status: str
    embedding_model: str | None
    embedding_dimensions: int | None


class KnowledgeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def document_state(
        self, organization_id: uuid.UUID, source_reference: str
    ) -> DocumentIndexState | None:
        row = await self.session.scalar(
            select(KnowledgeDocumentRow).where(
                KnowledgeDocumentRow.organization_id == organization_id,
                KnowledgeDocumentRow.source_reference == source_reference,
            )
        )
        if row is None:
            return None
        return DocumentIndexState(
            document_id=row.id,
            version=row.version,
            content_hash=row.content_hash,
            metadata_hash=row.metadata_hash,
            status=row.status,
            embedding_model=row.embedding_model,
            embedding_dimensions=row.embedding_dimensions,
        )

    async def _lock_source(self, organization_id: uuid.UUID, source_reference: str) -> None:
        lock_key = f"datasentinel-rag:{organization_id}:{source_reference}"
        await self.session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0)))
        )

    async def replace_document(
        self,
        document: KnowledgeDocumentInput,
        *,
        title: str,
        content_hash: str,
        metadata_hash: str,
        metadata: dict[str, Any],
        chunks: list[ChunkDraft],
        embeddings_by_child_key: dict[str, list[float]],
        embedding_model: str | None,
        embedding_dimensions: int | None,
    ) -> DocumentIndexState:
        await self._lock_source(document.organization_id, document.source_reference)
        row = await self.session.scalar(
            select(KnowledgeDocumentRow)
            .where(
                KnowledgeDocumentRow.organization_id == document.organization_id,
                KnowledgeDocumentRow.source_reference == document.source_reference,
            )
            .with_for_update()
        )
        now = datetime.now(UTC)
        if row is None:
            row = KnowledgeDocumentRow(
                id=uuid.uuid4(),
                organization_id=document.organization_id,
                source_type=document.source_type,
                source_reference=document.source_reference,
                title=title,
                media_type=document.media_type,
                version=1,
                status="ready",
                content_hash=content_hash,
                metadata_hash=metadata_hash,
                metadata_=metadata,
                access_roles=document.access_roles,
                embedding_model=embedding_model,
                embedding_dimensions=embedding_dimensions,
                source_updated_at=document.source_updated_at,
                ingested_at=now,
                last_error_category=None,
            )
            self.session.add(row)
            await self.session.flush()
        else:
            row.version += 1
            row.source_type = document.source_type
            row.title = title
            row.media_type = document.media_type
            row.status = "ready"
            row.content_hash = content_hash
            row.metadata_hash = metadata_hash
            row.metadata_ = metadata
            row.access_roles = document.access_roles
            row.embedding_model = embedding_model
            row.embedding_dimensions = embedding_dimensions
            row.source_updated_at = document.source_updated_at
            row.ingested_at = now
            row.last_error_category = None
            await self.session.execute(
                delete(KnowledgeChunkRow).where(
                    KnowledgeChunkRow.organization_id == document.organization_id,
                    KnowledgeChunkRow.document_id == row.id,
                )
            )
            await self.session.flush()

        parent_rows: dict[str, KnowledgeChunkRow] = {}
        parents = [chunk for chunk in chunks if chunk.is_parent]
        children = [chunk for chunk in chunks if not chunk.is_parent]
        for chunk in parents:
            parent = self._chunk_row(
                document=document,
                doc_id=row.id,
                version=row.version,
                draft=chunk,
                parent_id=None,
                embedding=None,
                embedding_model=None,
                embedding_dimensions=None,
            )
            self.session.add(parent)
            parent_rows[chunk.parent_key] = parent
        await self.session.flush()
        for chunk in children:
            parent = parent_rows.get(chunk.parent_key)
            self.session.add(
                self._chunk_row(
                    document=document,
                    doc_id=row.id,
                    version=row.version,
                    draft=chunk,
                    parent_id=parent.id if parent else None,
                    embedding=embeddings_by_child_key.get(chunk.child_key),
                    embedding_model=embedding_model,
                    embedding_dimensions=embedding_dimensions,
                )
            )
        await self.session.flush()
        return DocumentIndexState(
            document_id=row.id,
            version=row.version,
            content_hash=content_hash,
            metadata_hash=metadata_hash,
            status="ready",
            embedding_model=embedding_model,
            embedding_dimensions=embedding_dimensions,
        )

    @staticmethod
    def _chunk_row(
        *,
        document: KnowledgeDocumentInput,
        doc_id: uuid.UUID,
        version: int,
        draft: ChunkDraft,
        parent_id: uuid.UUID | None,
        embedding: list[float] | None,
        embedding_model: str | None,
        embedding_dimensions: int | None,
    ) -> KnowledgeChunkRow:
        return KnowledgeChunkRow(
            id=uuid.uuid4(),
            organization_id=document.organization_id,
            document_id=doc_id,
            document_version=version,
            parent_id=parent_id,
            sequence=draft.sequence,
            is_parent=draft.is_parent,
            content=draft.text,
            content_hash=hashlib.sha256(draft.text.encode()).hexdigest(),
            section_path=draft.heading_path,
            location=draft.location,
            content_kind=draft.content_kind,
            metadata_=draft.metadata,
            embedding=embedding,
            embedding_model=embedding_model if embedding is not None else None,
            embedding_dimensions=embedding_dimensions if embedding is not None else None,
            search_vector=func.to_tsvector("simple", f"{document.title} {draft.text}"),
        )

    async def mark_failed(
        self, organization_id: uuid.UUID, source_reference: str, category: str
    ) -> None:
        await self._lock_source(organization_id, source_reference)
        row = await self.session.scalar(
            select(KnowledgeDocumentRow).where(
                KnowledgeDocumentRow.organization_id == organization_id,
                KnowledgeDocumentRow.source_reference == source_reference,
            )
        )
        if row is not None:
            row.status = "failed"
            row.last_error_category = category[:100]
            await self.session.execute(
                delete(KnowledgeChunkRow).where(
                    KnowledgeChunkRow.organization_id == organization_id,
                    KnowledgeChunkRow.document_id == row.id,
                )
            )
            await self.session.flush()

    async def delete_document(self, organization_id: uuid.UUID, source_reference: str) -> bool:
        result = await self.session.execute(
            delete(KnowledgeDocumentRow).where(
                KnowledgeDocumentRow.organization_id == organization_id,
                KnowledgeDocumentRow.source_reference == source_reference,
            )
        )
        await self.session.flush()
        return bool(result.rowcount)

    def _base_chunk_statement(self, organization_id: uuid.UUID, filters: RetrievalFilter):
        conditions = [
            KnowledgeChunkRow.organization_id == organization_id,
            KnowledgeDocumentRow.organization_id == organization_id,
            KnowledgeDocumentRow.status == "ready",
            KnowledgeChunkRow.document_version == KnowledgeDocumentRow.version,
            KnowledgeChunkRow.is_parent.is_(False),
        ]
        if filters.source_types:
            conditions.append(KnowledgeDocumentRow.source_type.in_(filters.source_types))
        for key, value in (
            ("pipeline_identifier", filters.pipeline_identifier),
            ("dataset_identifier", filters.dataset_identifier),
            ("schema_identifier", filters.schema_identifier),
        ):
            if value is not None:
                conditions.append(KnowledgeDocumentRow.metadata_[key].as_string() == value)
        roles = filters.allowed_roles
        if roles:
            conditions.append(
                or_(
                    KnowledgeDocumentRow.access_roles == [],
                    *(KnowledgeDocumentRow.access_roles.contains([role]) for role in roles),
                )
            )
        else:
            conditions.append(KnowledgeDocumentRow.access_roles == [])
        return (
            select(KnowledgeChunkRow, KnowledgeDocumentRow)
            .join(
                KnowledgeDocumentRow,
                and_(
                    KnowledgeDocumentRow.id == KnowledgeChunkRow.document_id,
                    KnowledgeDocumentRow.organization_id == KnowledgeChunkRow.organization_id,
                ),
            )
            .where(*conditions)
        )

    async def dense_candidates(
        self,
        organization_id: uuid.UUID,
        *,
        model_name: str,
        dimensions: int,
        filters: RetrievalFilter,
        limit: int,
    ) -> list[KnowledgeChunk]:
        statement = (
            self._base_chunk_statement(organization_id, filters)
            .where(
                KnowledgeChunkRow.embedding_model == model_name,
                KnowledgeChunkRow.embedding_dimensions == dimensions,
                KnowledgeChunkRow.embedding.is_not(None),
            )
            .limit(limit)
        )
        rows = (await self.session.execute(statement)).all()
        return [self._to_contract(chunk, document) for chunk, document in rows]

    async def sparse_candidates(
        self,
        organization_id: uuid.UUID,
        *,
        query: str,
        filters: RetrievalFilter,
        limit: int,
    ) -> list[tuple[KnowledgeChunk, float]]:
        tsquery = func.websearch_to_tsquery("simple", query)
        rank = func.ts_rank(KnowledgeChunkRow.search_vector, tsquery)
        statement = (
            self._base_chunk_statement(organization_id, filters)
            .where(KnowledgeChunkRow.search_vector.op("@@")(tsquery))
            .order_by(rank.desc(), KnowledgeChunkRow.id)
            .limit(limit)
        )
        rows = (await self.session.execute(statement.add_columns(rank))).all()
        return [
            (self._to_contract(chunk, document), float(score)) for chunk, document, score in rows
        ]

    async def get_parent(self, chunk: KnowledgeChunk) -> KnowledgeChunk | None:
        if chunk.parent_id is None:
            return None
        row = await self.session.scalar(
            select(KnowledgeChunkRow).where(
                KnowledgeChunkRow.id == chunk.parent_id,
                KnowledgeChunkRow.organization_id == chunk.organization_id,
                KnowledgeChunkRow.document_id == chunk.document_id,
                KnowledgeChunkRow.is_parent.is_(True),
            )
        )
        if row is None:
            return None
        doc = await self.session.scalar(
            select(KnowledgeDocumentRow).where(
                KnowledgeDocumentRow.id == row.document_id,
                KnowledgeDocumentRow.organization_id == row.organization_id,
                KnowledgeDocumentRow.version == row.document_version,
                KnowledgeDocumentRow.status == "ready",
            )
        )
        return self._to_contract(row, doc) if doc else None

    async def get_parents(self, chunks: list[KnowledgeChunk]) -> dict[uuid.UUID, KnowledgeChunk]:
        parent_ids = {item.parent_id for item in chunks if item.parent_id is not None}
        if not parent_ids:
            return {}
        rows = (
            await self.session.execute(
                select(KnowledgeChunkRow, KnowledgeDocumentRow)
                .join(
                    KnowledgeDocumentRow,
                    and_(
                        KnowledgeDocumentRow.id == KnowledgeChunkRow.document_id,
                        KnowledgeDocumentRow.organization_id == KnowledgeChunkRow.organization_id,
                    ),
                )
                .where(
                    KnowledgeChunkRow.id.in_(parent_ids),
                    KnowledgeChunkRow.organization_id.in_(
                        {item.organization_id for item in chunks}
                    ),
                    KnowledgeChunkRow.is_parent.is_(True),
                    KnowledgeDocumentRow.status == "ready",
                    KnowledgeChunkRow.document_version == KnowledgeDocumentRow.version,
                )
            )
        ).all()
        return {
            chunk.parent_id: self._to_contract(chunk, document)
            for chunk, document in rows
            if chunk.parent_id is not None
        }

    @staticmethod
    def _to_contract(chunk: KnowledgeChunkRow, document: KnowledgeDocumentRow) -> KnowledgeChunk:
        return KnowledgeChunk(
            id=chunk.id,
            organization_id=chunk.organization_id,
            document_id=document.id,
            document_version=document.version,
            source_type=document.source_type,
            source_reference=document.source_reference,
            title=document.title,
            sequence=chunk.sequence,
            parent_id=chunk.parent_id,
            content=chunk.content,
            section_path=chunk.section_path,
            location=chunk.location,
            content_kind=chunk.content_kind,
            metadata=chunk.metadata_,
            content_hash=chunk.content_hash,
            embedding=chunk.embedding,
            embedding_model=chunk.embedding_model,
            embedding_dimensions=chunk.embedding_dimensions,
            access_roles=document.access_roles,
            created_at=chunk.created_at,
        )
