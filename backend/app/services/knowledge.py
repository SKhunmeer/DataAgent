"""Tenant- and role-scoped knowledge document operations."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.errors import AppError, ForbiddenError, NotFoundError
from app.observability.metrics import metrics
from app.rag.config import RAGConfig
from app.rag.indexing.repository import KnowledgeRepository
from app.rag.schemas import (
    IngestionOutcome,
    KnowledgeChunkInspection,
    KnowledgeDocumentCreate,
    KnowledgeDocumentInput,
    KnowledgeDocumentInspection,
    KnowledgeDocumentSummary,
)
from app.rag.service import build_ingestion_service, rag_config_from_settings
from app.security.redaction import redact_json, redact_text
from app.services.auth import SessionContext

WRITE_ROLES = frozenset({"owner", "admin"})


def _summary(row, chunk_count: int) -> KnowledgeDocumentSummary:
    return KnowledgeDocumentSummary(
        id=row.id,
        source_type=row.source_type,
        source_reference=redact_text(row.source_reference, 1_000),
        title=redact_text(row.title, 500),
        media_type=row.media_type,
        version=row.version,
        status=row.status,
        content_hash=row.content_hash,
        metadata=redact_json(row.metadata_),
        access_roles=row.access_roles,
        source_updated_at=row.source_updated_at,
        ingested_at=row.ingested_at,
        last_error_category=row.last_error_category,
        created_at=row.created_at,
        updated_at=row.updated_at,
        chunk_count=chunk_count,
    )


class KnowledgeDocumentService:
    def __init__(self, session: AsyncSession, config: RAGConfig | None = None) -> None:
        self.session = session
        self.repository = KnowledgeRepository(session)
        settings = get_settings()
        self.config = config or rag_config_from_settings(settings)
        self.ingestion = build_ingestion_service(session, settings)

    async def ingest(
        self, context: SessionContext, payload: KnowledgeDocumentCreate
    ) -> IngestionOutcome:
        self._require_writer(context)
        size = len(payload.content.encode("utf-8"))
        if size > self.config.max_document_bytes:
            raise AppError(
                "Document exceeds the configured size limit.",
                code="document_too_large",
                status_code=413,
            )
        document = KnowledgeDocumentInput(
            organization_id=context.organization.id,
            **payload.model_dump(),
        )
        return await self.ingestion.ingest(document)

    async def list(
        self,
        context: SessionContext,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[KnowledgeDocumentSummary], int]:
        rows, total = await self.repository.list_documents(
            context.organization.id,
            allowed_roles=[context.membership.role],
            limit=limit,
            offset=offset,
        )
        return [_summary(row, count) for row, count in rows], total

    async def inspect(
        self,
        context: SessionContext,
        document_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> KnowledgeDocumentInspection:
        row = await self.repository.get_document(
            context.organization.id,
            document_id,
            allowed_roles=[context.membership.role],
        )
        if row is None:
            raise NotFoundError("Knowledge document not found.", code="resource_not_found")
        chunks, total = await self.repository.inspect_chunks(
            context.organization.id,
            row.id,
            row.version,
            limit=limit,
            offset=offset,
        )
        return KnowledgeDocumentInspection(
            document=_summary(row, total),
            chunks=[
                KnowledgeChunkInspection(
                    id=item.id,
                    parent_id=item.parent_id,
                    sequence=item.sequence,
                    is_parent=item.is_parent,
                    content=redact_text(item.content, 64_000),
                    section_path=[redact_text(value, 500) for value in item.section_path],
                    location=redact_text(item.location, 200) if item.location else None,
                    content_kind=item.content_kind,
                    content_hash=item.content_hash,
                )
                for item in chunks
            ],
            total_chunks=total,
            limit=limit,
            offset=offset,
        )

    async def delete(self, context: SessionContext, document_id: UUID) -> bool:
        self._require_writer(context)
        row = await self.repository.get_document(
            context.organization.id, document_id, allowed_roles=None
        )
        if row is None:
            raise NotFoundError("Knowledge document not found.", code="resource_not_found")
        deleted = await self.repository.delete_document(
            context.organization.id, row.source_reference
        )
        if deleted:
            metrics.incr("datasentinel_rag_document_api_operations_total", operation="delete")
        return deleted

    @staticmethod
    def _require_writer(context: SessionContext) -> None:
        if context.membership.role not in WRITE_ROLES:
            raise ForbiddenError(
                "You do not have permission to modify knowledge documents.",
                code="insufficient_role",
            )
