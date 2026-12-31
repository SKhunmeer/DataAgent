"""SQLAlchemy repository with tenant predicates at every retrieval boundary."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, case, delete, func, literal, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.knowledge import KnowledgeChunk as KnowledgeChunkRow
from app.models.knowledge import KnowledgeDocument as KnowledgeDocumentRow
from app.rag.schemas import (
    ChunkDraft,
    KnowledgeChunk,
    KnowledgeDocumentInput,
    RetrievalFilter,
)

_SPARSE_TERM = re.compile(r"[A-Za-z0-9_]+(?:[.$/-][A-Za-z0-9_]+)*")
_SPARSE_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "is",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
    }
)
_TECHNICAL_EXACT = re.compile(
    r"(?i:\bSQLSTATE\s+\d{5}\b)|\b[A-Za-z_][A-Za-z0-9_$-]*"
    r"(?:\.[A-Za-z_][A-Za-z0-9_$-]*)+\b|\b[A-Za-z][A-Za-z0-9]*_"
    r"[A-Za-z0-9_]+\b|\b[A-Z][A-Z0-9_]{2,}\b"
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


def _metadata_identifier_text(metadata: dict[str, Any]) -> str:
    return " ".join(
        str(value)
        for key, value in sorted(metadata.items())
        if key.endswith("_identifier") and isinstance(value, str) and value.strip()
    )


class KnowledgeRepository:
    def __init__(
        self,
        session: AsyncSession,
        *,
        id_factory: Callable[[], uuid.UUID] = uuid.uuid4,
    ) -> None:
        self.session = session
        self._id_factory = id_factory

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
                id=self._id_factory(),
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

    def _chunk_row(
        self,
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
            id=self._id_factory(),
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
            search_vector=func.to_tsvector(
                "simple",
                f"{document.title} {draft.text} {_metadata_identifier_text(draft.metadata)}",
            ),
        )

    async def mark_failed(self, document: KnowledgeDocumentInput, category: str) -> None:
        """Record an ingest failure without invalidating the currently searchable version."""
        await self._lock_source(document.organization_id, document.source_reference)
        row = await self.session.scalar(
            select(KnowledgeDocumentRow)
            .where(
                KnowledgeDocumentRow.organization_id == document.organization_id,
                KnowledgeDocumentRow.source_reference == document.source_reference,
            )
            .with_for_update()
        )
        if row is not None:
            # A failed replacement must leave the last known-good version searchable.
            row.last_error_category = category[:100]
            return
        row = KnowledgeDocumentRow(
            organization_id=document.organization_id,
            source_type=document.source_type,
            source_reference=document.source_reference,
            title=document.title,
            media_type=document.media_type,
            version=1,
            status="failed",
            content_hash=hashlib.sha256(document.content.encode("utf-8")).hexdigest(),
            metadata_hash=hashlib.sha256(
                json.dumps(document.metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
            metadata_=document.metadata,
            access_roles=document.access_roles,
            source_updated_at=document.source_updated_at,
            last_error_category=category[:100],
        )
        self.session.add(row)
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

    async def list_documents(
        self,
        organization_id: uuid.UUID,
        *,
        allowed_roles: list[str],
        limit: int,
        offset: int,
    ) -> tuple[list[tuple[KnowledgeDocumentRow, int]], int]:
        access = self._document_access_condition(allowed_roles)
        total = int(
            await self.session.scalar(
                select(func.count())
                .select_from(KnowledgeDocumentRow)
                .where(
                    KnowledgeDocumentRow.organization_id == organization_id,
                    access,
                )
            )
            or 0
        )
        documents = list(
            (
                await self.session.scalars(
                    select(KnowledgeDocumentRow)
                    .where(
                        KnowledgeDocumentRow.organization_id == organization_id,
                        access,
                    )
                    .order_by(KnowledgeDocumentRow.updated_at.desc(), KnowledgeDocumentRow.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )
        if not documents:
            return [], total
        counts = dict(
            (
                await self.session.execute(
                    select(KnowledgeChunkRow.document_id, func.count())
                    .join(
                        KnowledgeDocumentRow,
                        KnowledgeDocumentRow.id == KnowledgeChunkRow.document_id,
                    )
                    .where(
                        KnowledgeChunkRow.organization_id == organization_id,
                        KnowledgeDocumentRow.organization_id == organization_id,
                        KnowledgeChunkRow.document_id.in_([item.id for item in documents]),
                        KnowledgeChunkRow.document_version == KnowledgeDocumentRow.version,
                    )
                    .group_by(KnowledgeChunkRow.document_id)
                )
            ).all()
        )
        return [(document, int(counts.get(document.id, 0))) for document in documents], total

    async def get_document(
        self,
        organization_id: uuid.UUID,
        document_id: uuid.UUID,
        *,
        allowed_roles: list[str] | None,
    ) -> KnowledgeDocumentRow | None:
        statement = select(KnowledgeDocumentRow).where(
            KnowledgeDocumentRow.id == document_id,
            KnowledgeDocumentRow.organization_id == organization_id,
        )
        if allowed_roles is not None:
            statement = statement.where(self._document_access_condition(allowed_roles))
        return await self.session.scalar(statement)

    async def inspect_chunks(
        self,
        organization_id: uuid.UUID,
        document_id: uuid.UUID,
        document_version: int,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[KnowledgeChunkRow], int]:
        condition = (
            KnowledgeChunkRow.organization_id == organization_id,
            KnowledgeChunkRow.document_id == document_id,
            KnowledgeChunkRow.document_version == document_version,
        )
        total = int(
            await self.session.scalar(
                select(func.count()).select_from(KnowledgeChunkRow).where(*condition)
            )
            or 0
        )
        rows = list(
            (
                await self.session.scalars(
                    select(KnowledgeChunkRow)
                    .where(*condition)
                    .order_by(KnowledgeChunkRow.sequence, KnowledgeChunkRow.id)
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
        )
        return rows, total

    @staticmethod
    def _document_access_condition(roles: list[str]):
        if not roles:
            return KnowledgeDocumentRow.access_roles == []
        if "owner" in roles:
            return true()
        return or_(
            KnowledgeDocumentRow.access_roles == [],
            *(KnowledgeDocumentRow.access_roles.contains([role]) for role in roles),
        )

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
        conditions.append(self._document_access_condition(filters.allowed_roles))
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

    async def iter_dense_candidate_batches(
        self,
        organization_id: uuid.UUID,
        *,
        model_name: str,
        dimensions: int,
        filters: RetrievalFilter,
        batch_size: int,
    ) -> AsyncIterator[list[KnowledgeChunk]]:
        """Stream tenant-scoped vectors in keyset pages for the no-pgvector fallback."""
        if not 1 <= batch_size <= 10_000:
            raise ValueError("dense batch size must be between 1 and 10000")
        last_id: uuid.UUID | None = None
        while True:
            statement = self._base_chunk_statement(organization_id, filters).where(
                KnowledgeChunkRow.embedding_model == model_name,
                KnowledgeChunkRow.embedding_dimensions == dimensions,
                KnowledgeChunkRow.embedding.is_not(None),
            )
            if last_id is not None:
                statement = statement.where(KnowledgeChunkRow.id > last_id)
            rows = (
                await self.session.execute(
                    statement.order_by(KnowledgeChunkRow.id).limit(batch_size)
                )
            ).all()
            if not rows:
                return
            last_id = rows[-1][0].id
            yield [self._to_contract(chunk, document) for chunk, document in rows]

    async def sparse_candidates(
        self,
        organization_id: uuid.UUID,
        *,
        query: str,
        filters: RetrievalFilter,
        limit: int,
    ) -> list[tuple[KnowledgeChunk, float]]:
        rows = await self.sparse_candidates_scored(
            organization_id, query=query, filters=filters, limit=limit
        )
        return [(chunk, score) for chunk, score, _ in rows]

    async def sparse_candidates_scored(
        self,
        organization_id: uuid.UUID,
        *,
        query: str,
        filters: RetrievalFilter,
        limit: int,
    ) -> list[tuple[KnowledgeChunk, float, float]]:
        """Return chunk, boosted ts_rank_cd score, and query-term coverage fraction."""
        terms = list(
            dict.fromkeys(
                token
                for token in _SPARSE_TERM.findall(query)
                if len(token) >= 2 or token.isdigit()
                if token.casefold() not in _SPARSE_STOP_WORDS
            )
        )
        if not terms:
            return []
        tsqueries = [func.plainto_tsquery("simple", item) for item in terms]
        tsquery = tsqueries[0]
        for term_query in tsqueries[1:]:
            tsquery = tsquery.op("||")(term_query)
        phrase = func.phraseto_tsquery("simple", query[:1_000])
        tsquery = phrase.op("||")(tsquery)
        rank = func.ts_rank_cd(KnowledgeChunkRow.search_vector, tsquery)
        matched_terms = sum(
            case(
                (KnowledgeChunkRow.search_vector.op("@@")(term_query), 1),
                else_=0,
            )
            for term_query in tsqueries
        )
        metadata_identifiers = func.concat_ws(
            " ",
            KnowledgeDocumentRow.metadata_["pipeline_identifier"].as_string(),
            KnowledgeDocumentRow.metadata_["dataset_identifier"].as_string(),
            KnowledgeDocumentRow.metadata_["schema_identifier"].as_string(),
        )
        full_text = func.lower(
            func.concat_ws(
                " ",
                KnowledgeDocumentRow.title,
                KnowledgeChunkRow.content,
                metadata_identifiers,
            )
        )
        for identifier in dict.fromkeys(_TECHNICAL_EXACT.findall(query)):
            rank = rank + case(
                (func.strpos(full_text, identifier.casefold()) > 0, literal(1.0)),
                else_=literal(0.0),
            )
        statement = (
            self._base_chunk_statement(organization_id, filters)
            .where(KnowledgeChunkRow.search_vector.op("@@")(tsquery))
            .order_by(rank.desc(), KnowledgeChunkRow.id)
            .limit(limit)
        )
        rows = (await self.session.execute(statement.add_columns(rank, matched_terms))).all()
        return [
            (
                self._to_contract(chunk, document),
                float(score),
                min(1.0, float(matched) / len(terms)),
            )
            for chunk, document, score, matched in rows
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
        return {chunk.id: self._to_contract(chunk, document) for chunk, document in rows}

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
