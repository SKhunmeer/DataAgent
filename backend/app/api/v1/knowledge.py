"""Authenticated tenant-scoped knowledge document ingestion and inspection."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from app.auth.dependencies import CurrentContext, SessionDep, require_roles
from app.errors import NotFoundError
from app.rag.schemas import (
    IngestionOutcome,
    KnowledgeDocumentCreate,
    KnowledgeDocumentInspection,
    KnowledgeDocumentPage,
)
from app.services import incidents as incident_service
from app.services.auth import SessionContext
from app.services.knowledge import WRITE_ROLES, KnowledgeDocumentService

router = APIRouter(prefix="/knowledge-documents", tags=["knowledge"])
WriteContext = Annotated[SessionContext, Depends(require_roles(*sorted(WRITE_ROLES)))]


@router.post("", response_model=IngestionOutcome, status_code=status.HTTP_200_OK)
async def ingest_document(
    payload: KnowledgeDocumentCreate,
    context: WriteContext,
    session: SessionDep,
) -> IngestionOutcome:
    organization_id = context.organization.id
    actor_id = context.user.id
    outcome = await KnowledgeDocumentService(session).ingest(context, payload)
    await incident_service.record_audit(
        session,
        organization_id,
        action=f"knowledge.document.{outcome.status}",
        entity_type="knowledge_document",
        entity_id=outcome.document_id,
        actor_id=actor_id,
        payload={
            "status": outcome.status,
            "document_version": outcome.document_version,
            "chunk_count": outcome.chunk_count,
            "error_category": outcome.error_category,
        },
    )
    await session.commit()
    return outcome


@router.get("", response_model=KnowledgeDocumentPage)
async def list_documents(
    context: CurrentContext,
    session: SessionDep,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> KnowledgeDocumentPage:
    items, total = await KnowledgeDocumentService(session).list(context, limit=limit, offset=offset)
    return KnowledgeDocumentPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/{document_id}", response_model=KnowledgeDocumentInspection)
async def inspect_document(
    document_id: UUID,
    context: CurrentContext,
    session: SessionDep,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> KnowledgeDocumentInspection:
    return await KnowledgeDocumentService(session).inspect(
        context,
        document_id,
        limit=limit,
        offset=offset,
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: UUID,
    context: WriteContext,
    session: SessionDep,
) -> Response:
    organization_id = context.organization.id
    actor_id = context.user.id
    service = KnowledgeDocumentService(session)
    row = await service.repository.get_document(organization_id, document_id, allowed_roles=None)
    if row is None:
        raise NotFoundError("Knowledge document not found.", code="resource_not_found")
    deleted = await service.delete(context, document_id)
    await incident_service.record_audit(
        session,
        organization_id,
        action="knowledge.document.deleted" if deleted else "knowledge.document.delete_missing",
        entity_type="knowledge_document",
        entity_id=document_id,
        actor_id=actor_id,
        payload={"source_type": row.source_type, "document_version": row.version},
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
