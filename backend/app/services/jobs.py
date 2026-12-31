from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.errors import AppError
from app.models.audit import Job

INVESTIGATION_JOB_TYPE = "investigate"
_MAX_ERROR_LENGTH = 2000
_STALE_EXHAUSTED_ERROR = "Job lease expired after maximum attempts were exhausted."


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def get_job(session: AsyncSession, organization_id: UUID, job_id: UUID) -> Job | None:
    return await session.scalar(
        select(Job).where(Job.id == job_id, Job.organization_id == organization_id)
    )


async def latest_investigation_job(
    session: AsyncSession, organization_id: UUID, incident_id: UUID
) -> Job | None:
    return await session.scalar(
        select(Job)
        .where(
            Job.organization_id == organization_id,
            Job.job_type == INVESTIGATION_JOB_TYPE,
            Job.payload["incident_id"].as_string() == str(incident_id),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )


async def active_investigation_job(
    session: AsyncSession, organization_id: UUID, incident_id: UUID
) -> Job | None:
    return await session.scalar(
        select(Job)
        .where(
            Job.organization_id == organization_id,
            Job.job_type == INVESTIGATION_JOB_TYPE,
            Job.status.in_(("queued", "running")),
            Job.payload["incident_id"].as_string() == str(incident_id),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
    )


async def create_investigation_job(
    session: AsyncSession,
    *,
    organization_id: UUID,
    incident_id: UUID,
    actor_id: UUID,
    actor_role: str,
) -> tuple[Job, bool]:
    """Create one queued investigation job, or return the active job for this incident.

    A transaction-scoped advisory lock closes the race between concurrent requests. The
    caller commits before waking the worker so the job is durable before processing.
    """
    lock_key = f"datasentinel:investigation-job:{organization_id}:{incident_id}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0))))
    existing = await active_investigation_job(session, organization_id, incident_id)
    if existing is not None:
        await session.commit()
        return existing, False
    job = await create_job(
        session,
        organization_id=organization_id,
        job_type=INVESTIGATION_JOB_TYPE,
        payload={
            "incident_id": str(incident_id),
            "actor_id": str(actor_id),
            "actor_role": actor_role,
        },
    )
    await session.commit()
    return job, True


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
    attempts_limit = max_attempts if max_attempts is not None else settings.job_max_attempts
    if attempts_limit < 1 or attempts_limit > 100:
        raise AppError("Invalid job max_attempts.", code="invalid_job_config", status_code=422)
    job = Job(
        organization_id=organization_id,
        job_type=job_type,
        payload=payload or {},
        max_attempts=attempts_limit,
        run_after=run_after or _utcnow(),
    )
    session.add(job)
    await session.flush()
    return job


async def mark_exhausted_stale_jobs_as_failed(
    session: AsyncSession,
    *,
    lease_seconds: int | None = None,
    now: datetime | None = None,
) -> int:
    """Fail stale running jobs that have no attempts left.

    This prevents expired jobs from being reclaimed forever after they have already
    reached max_attempts (for example after a worker crash on the final attempt).
    """
    settings = get_settings()
    lease = lease_seconds if lease_seconds is not None else settings.job_lease_seconds
    now = now or _utcnow()
    stale_before = now - timedelta(seconds=lease)
    result = await session.execute(
        update(Job)
        .where(
            Job.status == "running",
            or_(Job.locked_at < stale_before, Job.locked_at.is_(None)),
            Job.attempts >= Job.max_attempts,
        )
        .values(
            status="failed",
            locked_by=None,
            locked_at=None,
            last_error=func.coalesce(Job.last_error, _STALE_EXHAUSTED_ERROR),
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)


async def claim_next_job(
    session: AsyncSession,
    worker_id: str,
    *,
    lease_seconds: int | None = None,
    now: datetime | None = None,
) -> Job | None:
    """Claim one due job, or take over a job whose worker lease has expired.

    Uses FOR UPDATE SKIP LOCKED so parallel workers do not claim the same row.
    Expired running jobs that have already exhausted max_attempts are marked failed
    instead of being reclaimed.
    """
    settings = get_settings()
    lease = lease_seconds if lease_seconds is not None else settings.job_lease_seconds
    now = now or _utcnow()
    stale_before = now - timedelta(seconds=lease)

    # Fence off stale jobs that cannot be retried so they do not remain stuck forever.
    await mark_exhausted_stale_jobs_as_failed(session, lease_seconds=lease, now=now)

    stmt = (
        select(Job)
        .where(
            or_(
                (Job.status == "queued") & (Job.run_after <= now),
                and_(
                    Job.status == "running",
                    or_(Job.locked_at < stale_before, Job.locked_at.is_(None)),
                    Job.attempts < Job.max_attempts,
                ),
            )
        )
        .order_by(Job.run_after.asc(), Job.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = (await session.execute(stmt)).scalar_one_or_none()
    if job is None:
        await session.commit()
        return None
    job.status = "running"
    job.locked_by = worker_id
    job.locked_at = now
    job.attempts += 1
    await session.commit()
    return job


async def complete_job(
    session: AsyncSession,
    job: Job,
    *,
    worker_id: str | None = None,
) -> bool:
    """Mark a running job succeeded.

    When worker_id is provided, the update only succeeds if this worker still owns the
    lease. Returns True when the row was updated.
    """
    where = [Job.id == job.id, Job.status == "running"]
    if worker_id is not None:
        where.append(Job.locked_by == worker_id)
    result = await session.execute(
        update(Job)
        .where(*where)
        .values(
            status="succeeded",
            locked_by=None,
            locked_at=None,
            last_error=None,
            updated_at=_utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return (result.rowcount or 0) == 1


async def fail_job(
    session: AsyncSession,
    job: Job,
    error: str,
    *,
    worker_id: str | None = None,
    backoff_seconds: float | None = None,
    now: datetime | None = None,
    force_terminal: bool = False,
) -> bool | None:
    """Record a failed attempt.

    When worker_id is provided, the update only succeeds if this worker still owns the
    lease. Returns True when queued for retry, False when marked failed, or None when the
    worker no longer owns the job (stale worker fenced out).
    """
    settings = get_settings()
    backoff = backoff_seconds if backoff_seconds is not None else settings.job_retry_backoff_seconds
    now = now or _utcnow()
    should_retry = not force_terminal and job.attempts < job.max_attempts
    values: dict[str, object] = {
        "locked_by": None,
        "locked_at": None,
        "last_error": error[:_MAX_ERROR_LENGTH],
        "updated_at": now,
    }
    if should_retry:
        values["status"] = "queued"
        values["run_after"] = now + timedelta(seconds=backoff * job.attempts)
    else:
        values["status"] = "failed"

    where = [Job.id == job.id, Job.status == "running"]
    if worker_id is not None:
        where.append(Job.locked_by == worker_id)
    result = await session.execute(
        update(Job).where(*where).values(**values).execution_options(synchronize_session=False)
    )
    await session.commit()
    if (result.rowcount or 0) != 1:
        return None
    return should_retry
