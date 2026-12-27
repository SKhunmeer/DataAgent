from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.audit import Job

_MAX_ERROR_LENGTH = 2000


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def create_job(
    session: AsyncSession,
    *,
    organization_id: UUID,
    job_type: str,
    payload: dict[str, Any] | None = None,
    max_attempts: int | None = None,
    run_after: datetime | None = None,
) -> Job:
    """Add a queued job to the session. The caller commits and then wakes the worker."""
    settings = get_settings()
    job = Job(
        organization_id=organization_id,
        job_type=job_type,
        payload=payload or {},
        max_attempts=max_attempts if max_attempts is not None else settings.job_max_attempts,
        run_after=run_after or _utcnow(),
    )
    session.add(job)
    await session.flush()
    return job


async def claim_next_job(
    session: AsyncSession,
    worker_id: str,
    *,
    lease_seconds: int | None = None,
    now: datetime | None = None,
) -> Job | None:
    """Claim one due job, or take over a job whose worker lease has expired.

    Uses FOR UPDATE SKIP LOCKED so parallel workers do not claim the same row.
    """
    settings = get_settings()
    lease = lease_seconds if lease_seconds is not None else settings.job_lease_seconds
    now = now or _utcnow()
    stale_before = now - timedelta(seconds=lease)
    stmt = (
        select(Job)
        .where(
            or_(
                (Job.status == "queued") & (Job.run_after <= now),
                (Job.status == "running") & (Job.locked_at < stale_before),
            )
        )
        .order_by(Job.run_after.asc(), Job.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = (await session.execute(stmt)).scalar_one_or_none()
    if job is None:
        return None
    job.status = "running"
    job.locked_by = worker_id
    job.locked_at = now
    job.attempts += 1
    await session.commit()
    return job


async def complete_job(session: AsyncSession, job: Job) -> None:
    job.status = "succeeded"
    job.locked_by = None
    job.locked_at = None
    job.last_error = None
    await session.commit()


async def fail_job(
    session: AsyncSession,
    job: Job,
    error: str,
    *,
    backoff_seconds: float | None = None,
    now: datetime | None = None,
) -> bool:
    """Record a failed attempt and return True when the job is queued for a retry."""
    settings = get_settings()
    backoff = (
        backoff_seconds if backoff_seconds is not None else settings.job_retry_backoff_seconds
    )
    now = now or _utcnow()
    job.locked_by = None
    job.locked_at = None
    job.last_error = error[:_MAX_ERROR_LENGTH]
    if job.attempts < job.max_attempts:
        job.status = "queued"
        job.run_after = now + timedelta(seconds=backoff * job.attempts)
        retry = True
    else:
        job.status = "failed"
        retry = False
    await session.commit()
    return retry
