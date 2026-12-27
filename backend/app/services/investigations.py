"""Tenant-authorized persistence and retrieval of validated AI investigation results."""

from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.investigation.schemas import InvestigationResult
from app.errors import ConflictError, NotFoundError
from app.models.incident import Incident
from app.models.investigation_result import InvestigationResultRecord
from app.observability.metrics import metrics
from app.services.auth import SessionContext


async def persist_investigation_result(
    session: AsyncSession,
    organization_id: UUID,
    incident_id: UUID,
    result: InvestigationResult,
) -> InvestigationResult:
    if result.incident_id != incident_id:
        raise ConflictError(
            "Investigation result does not match the requested incident.",
            code="investigation_incident_mismatch",
        )
    incident = await session.scalar(
        select(Incident.id).where(
            Incident.id == incident_id,
            Incident.organization_id == organization_id,
        )
    )
    if incident is None:
        raise NotFoundError("Incident not found.", code="resource_not_found")

    serialized = result.model_dump(mode="json")
    excluded = pg_insert(InvestigationResultRecord).excluded
    statement = pg_insert(InvestigationResultRecord).values(
        id=result.investigation_id,
        organization_id=organization_id,
        incident_id=incident_id,
        result_version=result.result_version,
        execution_status=result.execution_status,
        model_name=result.model_name,
        prompt_version=result.prompt_version,
        result=serialized,
    )
    statement = statement.on_conflict_do_update(
        index_elements=[InvestigationResultRecord.id],
        set_={
            "result_version": excluded.result_version,
            "execution_status": excluded.execution_status,
            "model_name": excluded.model_name,
            "prompt_version": excluded.prompt_version,
            "result": excluded.result,
            "completed_at": excluded.completed_at,
        },
        where=and_(
            InvestigationResultRecord.organization_id == excluded.organization_id,
            InvestigationResultRecord.incident_id == excluded.incident_id,
        ),
    )
    persisted = await session.execute(statement)
    if persisted.rowcount != 1:
        raise ConflictError(
            "Investigation identifier is already associated with another tenant or incident.",
            code="investigation_identifier_conflict",
        )
    metrics.incr(
        "datasentinel_investigation_results_persisted_total",
        status=result.execution_status,
    )
    return result


async def list_investigation_results(
    session: AsyncSession, context: SessionContext, incident_id: UUID
) -> list[InvestigationResult]:
    incident_exists = await session.scalar(
        select(Incident.id).where(
            Incident.id == incident_id,
            Incident.organization_id == context.organization.id,
        )
    )
    if incident_exists is None:
        raise NotFoundError("Incident not found.", code="resource_not_found")
    rows = (
        await session.scalars(
            select(InvestigationResultRecord)
            .where(
                InvestigationResultRecord.organization_id == context.organization.id,
                InvestigationResultRecord.incident_id == incident_id,
            )
            .order_by(InvestigationResultRecord.completed_at.desc(), InvestigationResultRecord.id)
            .limit(50)
        )
    ).all()
    return [InvestigationResult.model_validate(row.result) for row in rows]


async def get_investigation_result(
    session: AsyncSession,
    context: SessionContext,
    incident_id: UUID,
    investigation_id: UUID,
) -> InvestigationResult:
    row = await session.scalar(
        select(InvestigationResultRecord).where(
            InvestigationResultRecord.id == investigation_id,
            InvestigationResultRecord.organization_id == context.organization.id,
            InvestigationResultRecord.incident_id == incident_id,
        )
    )
    if row is None:
        raise NotFoundError("Investigation result not found.", code="resource_not_found")
    return InvestigationResult.model_validate(row.result)
