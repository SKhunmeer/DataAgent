"""Background investigation job handler using the existing LangGraph workflow."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.investigation.service import investigate_context
from app.errors import NotFoundError, PermanentJobError
from app.models.audit import Job
from app.rag.service import retrieve_for_investigation_detailed
from app.security.rate_limit import investigation_slot
from app.services import incidents as incident_service
from app.services import investigations as investigation_service
from app.services.investigation_context import build_investigation_context
from app.services.jobs import INVESTIGATION_JOB_TYPE

_ALLOWED_ROLES = frozenset({"owner", "admin", "member", "viewer"})


def _required_uuid(payload: dict, key: str) -> UUID:
    value = payload.get(key)
    if not value:
        raise PermanentJobError(
            f"Investigation job is missing {key}.",
            code="invalid_investigation_job",
        )
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise PermanentJobError(
            f"Investigation job has an invalid {key}.",
            code="invalid_investigation_job",
        ) from exc


async def handle_investigation_job(session: AsyncSession, job: Job) -> None:
    """Run an authorized investigation outside the HTTP request and persist the result.

    A structured failed result is persisted and audited, then the job is marked failed
    permanently. Provider failures are not retried into duplicate model calls; transient
    database/queue failures still use the normal worker retry path.
    """
    payload = job.payload if isinstance(job.payload, dict) else {}
    incident_id = _required_uuid(payload, "incident_id")
    actor_role = str(payload.get("actor_role") or "")
    if actor_role not in _ALLOWED_ROLES:
        raise PermanentJobError(
            "Investigation job has an invalid actor role.",
            code="invalid_investigation_job",
        )
    actor_id: UUID | None = None
    if payload.get("actor_id"):
        try:
            actor_id = UUID(str(payload["actor_id"]))
        except (ValueError, TypeError, AttributeError) as exc:
            raise PermanentJobError(
                "Investigation job has an invalid actor_id.",
                code="invalid_investigation_job",
            ) from exc

    try:
        investigation_context = await build_investigation_context(
            session, job.organization_id, incident_id
        )
        knowledge = await retrieve_for_investigation_detailed(
            session,
            job.organization_id,
            investigation_context,
            allowed_roles=[actor_role],
        )
    except NotFoundError as exc:
        raise PermanentJobError(
            "Incident is not available for investigation.",
            code="resource_not_found",
        ) from exc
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
        session, job.organization_id, incident_id, result
    )
    await incident_service.record_audit(
        session,
        job.organization_id,
        action="investigation.ai.completed",
        entity_type="incident",
        entity_id=incident_id,
        incident_id=incident_id,
        actor_id=actor_id,
        payload={
            "investigation_id": str(result.investigation_id),
            "job_id": str(job.id),
            "execution_status": result.execution_status,
            "error_category": result.error_category,
            "prompt_version": result.prompt_version,
        },
    )
    await session.commit()

    if result.execution_status == "failed":
        raise PermanentJobError(
            f"Investigation failed: {result.error_category or 'unknown_error'}.",
            code="investigation_failed",
        )


__all__ = ["INVESTIGATION_JOB_TYPE", "handle_investigation_job"]
