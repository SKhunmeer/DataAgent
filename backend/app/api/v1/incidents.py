from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status

from app.ai.investigation.schemas import InvestigationResult
from app.ai.investigation.service import investigate_context
from app.auth.dependencies import CurrentContext, SessionDep, require_roles
from app.config import get_settings
from app.errors import AppError
from app.models.incident import INCIDENT_SEVERITIES, INCIDENT_STATUSES
from app.rag.service import retrieve_for_investigation_detailed
from app.schemas.incidents import (
    EvidenceCreateRequest,
    EvidenceOut,
    IncidentCreateRequest,
    IncidentDetailOut,
    IncidentOut,
    IncidentPage,
    IncidentStatusChangeRequest,
    IncidentUpdateRequest,
)
from app.schemas.investigation import InvestigationContext
from app.schemas.jobs import JobOut
from app.security.rate_limit import enforce_rate_limit, investigation_slot
from app.services import incidents as incident_service
from app.services import investigations as investigation_service
from app.services import jobs as job_service
from app.services.auth import SessionContext
from app.services.investigation_context import build_investigation_context
from app.workers.queue import enqueue_job_safely

router = APIRouter(prefix="/incidents", tags=["incidents"])

WriteContext = Annotated[SessionContext, Depends(require_roles("owner", "admin"))]


@router.post("", response_model=IncidentOut, status_code=status.HTTP_201_CREATED)
async def create_incident(
    payload: IncidentCreateRequest,
    context: WriteContext,
    session: SessionDep,
    response: Response,
) -> IncidentOut:
    incident, created = await incident_service.create_incident(
        session,
        context.organization.id,
        payload,
        actor_id=context.user.id,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return IncidentOut.from_model(incident)


@router.get("", response_model=IncidentPage)
async def list_incidents(
    context: CurrentContext,
    session: SessionDep,
    incident_status: str | None = Query(default=None, alias="status"),
    severity: str | None = None,
    pipeline_id: UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> IncidentPage:
    if incident_status is not None and incident_status not in INCIDENT_STATUSES:
        raise AppError("Invalid status filter.", code="invalid_status", status_code=422)
    if severity is not None and severity not in INCIDENT_SEVERITIES:
        raise AppError("Invalid severity filter.", code="invalid_severity", status_code=422)
    items, total = await incident_service.list_incidents(
        session,
        context.organization.id,
        status=incident_status,
        severity=severity,
        pipeline_id=pipeline_id,
        created_from=created_from,
        created_to=created_to,
        limit=limit,
        offset=offset,
    )
    return IncidentPage(
        items=[IncidentOut.from_model(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{incident_id}", response_model=IncidentDetailOut)
async def get_incident(
    incident_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> IncidentDetailOut:
    incident = await incident_service.get_incident(session, context.organization.id, incident_id)
    evidence = await incident_service.list_evidence(session, context.organization.id, incident_id)
    return IncidentDetailOut(
        **IncidentOut.from_model(incident).model_dump(),
        evidence=[EvidenceOut.model_validate(item) for item in evidence],
    )


@router.patch("/{incident_id}", response_model=IncidentOut)
async def update_incident(
    incident_id: UUID,
    payload: IncidentUpdateRequest,
    context: WriteContext,
    session: SessionDep,
) -> IncidentOut:
    incident = await incident_service.update_incident(
        session,
        context.organization.id,
        incident_id,
        payload,
        actor_id=context.user.id,
    )
    return IncidentOut.from_model(incident)


@router.post("/{incident_id}/status", response_model=IncidentOut)
async def change_status(
    incident_id: UUID,
    payload: IncidentStatusChangeRequest,
    context: WriteContext,
    session: SessionDep,
) -> IncidentOut:
    incident = await incident_service.change_incident_status(
        session,
        context.organization.id,
        incident_id,
        payload.status,
        actor_id=context.user.id,
        actor_role=context.membership.role,
    )
    return IncidentOut.from_model(incident)


@router.get("/{incident_id}/evidence", response_model=list[EvidenceOut])
async def list_evidence(
    incident_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> list[EvidenceOut]:
    items = await incident_service.list_evidence(session, context.organization.id, incident_id)
    return [EvidenceOut.model_validate(item) for item in items]


@router.get(
    "/{incident_id}/investigation-context",
    response_model=InvestigationContext,
)
async def get_investigation_context(
    incident_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> InvestigationContext:
    return await build_investigation_context(session, context.organization.id, incident_id)


@router.post(
    "/{incident_id}/investigate",
    response_model=InvestigationResult,
)
async def investigate_incident(
    incident_id: UUID,
    request: Request,
    context: CurrentContext,
    session: SessionDep,
) -> InvestigationResult:
    organization_id = context.organization.id
    actor_id = context.user.id
    settings = get_settings()
    await enforce_rate_limit(
        request,
        scope="investigation",
        limit=settings.investigation_rate_limit_requests,
        window_seconds=settings.investigation_rate_limit_window_seconds,
        subject=f"{organization_id}:{actor_id}",
    )
    investigation_context = await build_investigation_context(session, organization_id, incident_id)
    knowledge = await retrieve_for_investigation_detailed(
        session,
        organization_id,
        investigation_context,
        allowed_roles=[context.membership.role],
    )
    await session.rollback()
    async with investigation_slot():
        if knowledge.status == "failed":
            result = await investigate_context(
                investigation_context,
                incident_id=incident_id,
                retrieved_knowledge=knowledge.records,
                retrieval_failed=True,
            )
        else:
            result = await investigate_context(
                investigation_context,
                incident_id=incident_id,
                retrieved_knowledge=knowledge.records,
            )
    await investigation_service.persist_investigation_result(
        session, organization_id, incident_id, result
    )
    await incident_service.record_audit(
        session,
        organization_id,
        action="investigation.ai.completed",
        entity_type="incident",
        entity_id=incident_id,
        incident_id=incident_id,
        actor_id=actor_id,
        payload={
            "investigation_id": str(result.investigation_id),
            "execution_status": result.execution_status,
            "error_category": result.error_category,
            "prompt_version": result.prompt_version,
        },
    )
    await session.commit()
    return result


@router.post(
    "/{incident_id}/investigations",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_investigation(
    incident_id: UUID,
    request: Request,
    context: CurrentContext,
    session: SessionDep,
) -> JobOut:
    """Queue a background investigation. Repeated active requests return the same job."""
    organization_id = context.organization.id
    actor_id = context.user.id
    settings = get_settings()
    await enforce_rate_limit(
        request,
        scope="investigation",
        limit=settings.investigation_rate_limit_requests,
        window_seconds=settings.investigation_rate_limit_window_seconds,
        subject=f"{organization_id}:{actor_id}",
    )
    await incident_service.get_incident(session, organization_id, incident_id)
    job, created = await job_service.create_investigation_job(
        session,
        organization_id=organization_id,
        incident_id=incident_id,
        actor_id=actor_id,
        actor_role=context.membership.role,
    )
    if created:
        await incident_service.record_audit(
            session,
            organization_id,
            action="investigation.ai.queued",
            entity_type="incident",
            entity_id=incident_id,
            incident_id=incident_id,
            actor_id=actor_id,
            payload={"job_id": str(job.id)},
        )
        await session.commit()
        await enqueue_job_safely(job.id)
    return JobOut.from_model(job)


@router.get("/{incident_id}/investigation-job", response_model=JobOut | None)
async def latest_investigation_job(
    incident_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> JobOut | None:
    await incident_service.get_incident(session, context.organization.id, incident_id)
    job = await job_service.latest_investigation_job(session, context.organization.id, incident_id)
    return JobOut.from_model(job) if job is not None else None


@router.get(
    "/{incident_id}/investigations",
    response_model=list[InvestigationResult],
)
async def list_investigations(
    incident_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> list[InvestigationResult]:
    return await investigation_service.list_investigation_results(session, context, incident_id)


@router.get(
    "/{incident_id}/investigations/{investigation_id}",
    response_model=InvestigationResult,
)
async def get_investigation(
    incident_id: UUID,
    investigation_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> InvestigationResult:
    return await investigation_service.get_investigation_result(
        session, context, incident_id, investigation_id
    )


@router.post(
    "/{incident_id}/evidence",
    response_model=EvidenceOut,
    status_code=status.HTTP_201_CREATED,
)
async def attach_evidence(
    incident_id: UUID,
    payload: EvidenceCreateRequest,
    context: WriteContext,
    session: SessionDep,
) -> EvidenceOut:
    item, _created = await incident_service.attach_evidence(
        session,
        context.organization.id,
        incident_id,
        payload,
        actor_id=context.user.id,
    )
    return EvidenceOut.model_validate(item)
