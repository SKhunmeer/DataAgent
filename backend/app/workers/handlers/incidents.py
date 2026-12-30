"""Background job handlers for automatic incident detection."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import PermanentJobError
from app.models.audit import Job
from app.services import incidents as incident_service

PIPELINE_FAILURE_EVENT_JOB = "pipeline_failure_event"


async def handle_pipeline_failure_event(session: AsyncSession, job: Job) -> None:
    """Create incidents and evidence for a failed pipeline run.

    The job payload is a stable reference to the pipeline run; all authoritative data
    is reloaded from PostgreSQL so retries are safe and duplicate deliveries are idempotent.
    """
    run_ref = (job.payload or {}).get("pipeline_run_id")
    if not run_ref:
        raise PermanentJobError(
            "Failure event job is missing pipeline_run_id.",
            code="invalid_failure_event",
        )
    try:
        pipeline_run_id = UUID(str(run_ref))
    except (ValueError, TypeError, AttributeError) as exc:
        raise PermanentJobError(
            "Failure event job has an invalid pipeline_run_id.",
            code="invalid_failure_event",
        ) from exc
    await incident_service.process_pipeline_failure_event(
        session, job.organization_id, pipeline_run_id
    )
