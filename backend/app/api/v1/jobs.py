"""Tenant-scoped job status API used by asynchronous workflow polling."""

from uuid import UUID

from fastapi import APIRouter

from app.auth.dependencies import CurrentContext, SessionDep
from app.errors import NotFoundError
from app.schemas.jobs import JobOut
from app.services import jobs as job_service

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobOut)
async def get_job(
    job_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> JobOut:
    job = await job_service.get_job(session, context.organization.id, job_id)
    if job is None:
        raise NotFoundError("Job not found.", code="resource_not_found")
    return JobOut.from_model(job)
