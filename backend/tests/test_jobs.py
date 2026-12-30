from datetime import UTC, datetime, timedelta
from uuid import UUID

from httpx import AsyncClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import Job, Organization
from app.services import jobs as job_service
from app.workers.runner import build_worker


async def _make_organization() -> UUID:
    async with SessionLocal() as session:
        organization = Organization(name="Acme Data", slug=f"acme-{datetime.now(UTC).timestamp()}")
        session.add(organization)
        await session.commit()
        return organization.id


async def _create_job(organization_id: UUID, job_type: str = "investigate", **kwargs) -> UUID:
    async with SessionLocal() as session:
        job = await job_service.create_job(
            session, organization_id=organization_id, job_type=job_type, **kwargs
        )
        await session.commit()
        return job.id


async def _load_job(job_id: UUID) -> Job:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        return job


async def test_claim_complete_and_lease_recovery() -> None:
    organization_id = await _make_organization()
    job_id = await _create_job(organization_id)

    async with SessionLocal() as session:
        claimed = await job_service.claim_next_job(session, "worker-a", lease_seconds=60)
        assert claimed is not None
        assert claimed.id == job_id
        assert claimed.status == "running"
        assert claimed.attempts == 1
        assert claimed.locked_by == "worker-a"

    # A second worker must not take a freshly leased job.
    async with SessionLocal() as session:
        assert await job_service.claim_next_job(session, "worker-b", lease_seconds=60) is None

    # After the lease expires, another worker takes the job over.
    later = datetime.now(UTC) + timedelta(seconds=120)
    async with SessionLocal() as session:
        taken_over = await job_service.claim_next_job(
            session, "worker-b", lease_seconds=60, now=later
        )
        assert taken_over is not None
        assert taken_over.id == job_id
        assert taken_over.locked_by == "worker-b"
        assert taken_over.attempts == 2
        await job_service.complete_job(session, taken_over)

    stored = await _load_job(job_id)
    assert stored.status == "succeeded"
    assert stored.locked_by is None
    assert stored.locked_at is None


async def test_fail_job_retries_then_marks_failed() -> None:
    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, max_attempts=2)

    async with SessionLocal() as session:
        job = await job_service.claim_next_job(session, "worker-a")
        assert job is not None
        retried = await job_service.fail_job(session, job, "boom", backoff_seconds=5)
        assert retried is True

    first = await _load_job(job_id)
    assert first.status == "queued"
    assert first.last_error == "boom"
    assert first.run_after > datetime.now(UTC)

    # The retry is not due yet.
    async with SessionLocal() as session:
        assert await job_service.claim_next_job(session, "worker-a") is None

    due = first.run_after + timedelta(seconds=1)
    async with SessionLocal() as session:
        job = await job_service.claim_next_job(session, "worker-a", now=due)
        assert job is not None
        retried = await job_service.fail_job(session, job, "boom again", now=due)
        assert retried is False

    final = await _load_job(job_id)
    assert final.status == "failed"
    assert final.attempts == 2
    assert final.last_error == "boom again"


async def test_worker_runs_handler_and_handles_failures() -> None:
    organization_id = await _make_organization()
    seen: list[UUID] = []

    async def ok_handler(_session, job: Job) -> None:
        seen.append(job.id)

    async def broken_handler(_session, job: Job) -> None:
        raise RuntimeError("handler exploded")

    worker = build_worker(
        {"test_ok": ok_handler, "test_broken": broken_handler},
        worker_id="test-worker",
    )

    ok_job_id = await _create_job(organization_id, "test_ok")
    broken_job_id = await _create_job(organization_id, "test_broken", max_attempts=1)
    await _create_job(organization_id, "test_unknown", max_attempts=1)

    assert await worker.process_next() is True
    assert await worker.process_next() is True
    assert await worker.process_next() is True
    assert await worker.process_next() is False

    assert seen == [ok_job_id]
    ok_job = await _load_job(ok_job_id)
    assert ok_job.status == "succeeded"

    broken_job = await _load_job(broken_job_id)
    assert broken_job.status == "failed"
    assert "handler exploded" in (broken_job.last_error or "")

    async with SessionLocal() as session:
        unknown_job = (
            await session.execute(select(Job).where(Job.job_type == "test_unknown"))
        ).scalar_one()
        assert unknown_job.status == "failed"
        assert "No handler registered" in (unknown_job.last_error or "")


async def test_unknown_handler_and_invalid_job_payload_fail_without_retrying() -> None:
    from app.workers.handlers.incidents import PIPELINE_FAILURE_EVENT_JOB

    organization_id = await _make_organization()
    worker = build_worker(worker_id="test-worker")
    unknown_id = await _create_job(organization_id, "test_unknown", max_attempts=3)
    invalid_id = await _create_job(
        organization_id,
        PIPELINE_FAILURE_EVENT_JOB,
        payload={"pipeline_run_id": "not-a-uuid"},
        max_attempts=3,
    )
    assert await worker.process_next() is True
    assert await worker.process_next() is True
    assert await worker.process_next() is False
    unknown = await _load_job(unknown_id)
    assert unknown.status == "failed" and unknown.attempts == 1
    invalid = await _load_job(invalid_id)
    assert invalid.status == "failed" and invalid.attempts == 1
    assert "invalid pipeline_run_id" in (invalid.last_error or "")


async def test_metrics_endpoint_exposes_request_and_job_counters(client: AsyncClient) -> None:
    health = await client.get("/health")
    assert health.status_code == 200

    response = await client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert 'datasentinel_http_requests_total{method="GET",path="/health",status="200"}' in (
        response.text
    )

    organization_id = await _make_organization()
    await _create_job(organization_id, "test_metric")
    worker = build_worker({"test_metric": lambda _session, _job: _noop()})
    assert await worker.process_next() is True

    after = await client.get("/metrics")
    assert 'datasentinel_jobs_claimed_total{job_type="test_metric"}' in after.text
    assert 'datasentinel_jobs_succeeded_total{job_type="test_metric"}' in after.text


async def _noop() -> None:
    return None


async def test_stale_worker_cannot_complete_after_lease_lost() -> None:
    organization_id = await _make_organization()
    job_id = await _create_job(organization_id)

    async with SessionLocal() as session:
        claimed = await job_service.claim_next_job(session, "worker-a", lease_seconds=60)
        assert claimed is not None
        assert claimed.id == job_id

    # Simulate lease expiry and takeover by another worker.
    later = datetime.now(UTC) + timedelta(seconds=120)
    async with SessionLocal() as session:
        taken_over = await job_service.claim_next_job(
            session, "worker-b", lease_seconds=60, now=later
        )
        assert taken_over is not None
        assert taken_over.locked_by == "worker-b"
        assert taken_over.attempts == 2

    # Stale worker A tries to complete using its old handle; it must be fenced out.
    async with SessionLocal() as session:
        stale = await session.get(Job, job_id)
        assert stale is not None
        completed = await job_service.complete_job(session, stale, worker_id="worker-a")
        assert completed is False

    stored = await _load_job(job_id)
    assert stored.status == "running"
    assert stored.locked_by == "worker-b"
    assert stored.attempts == 2


async def test_stale_worker_cannot_fail_after_lease_lost() -> None:
    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, max_attempts=3)

    async with SessionLocal() as session:
        claimed = await job_service.claim_next_job(session, "worker-a", lease_seconds=60)
        assert claimed is not None

    later = datetime.now(UTC) + timedelta(seconds=120)
    async with SessionLocal() as session:
        taken_over = await job_service.claim_next_job(
            session, "worker-b", lease_seconds=60, now=later
        )
        assert taken_over is not None
        assert taken_over.locked_by == "worker-b"

    async with SessionLocal() as session:
        stale = await session.get(Job, job_id)
        assert stale is not None
        result = await job_service.fail_job(
            session, stale, "stale failure", worker_id="worker-a", backoff_seconds=1
        )
        assert result is None

    stored = await _load_job(job_id)
    assert stored.status == "running"
    assert stored.locked_by == "worker-b"
    assert stored.last_error is None
    assert stored.attempts == 2


async def test_expired_job_at_max_attempts_is_marked_failed_not_reclaimed() -> None:
    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, max_attempts=1)

    async with SessionLocal() as session:
        claimed = await job_service.claim_next_job(session, "worker-a", lease_seconds=60)
        assert claimed is not None
        assert claimed.attempts == 1
        assert claimed.max_attempts == 1

    # Lease expires; worker died after final attempt claim.
    later = datetime.now(UTC) + timedelta(seconds=120)
    async with SessionLocal() as session:
        reclaimed = await job_service.claim_next_job(
            session, "worker-b", lease_seconds=60, now=later
        )
        assert reclaimed is None

    stored = await _load_job(job_id)
    assert stored.status == "failed"
    assert stored.locked_by is None
    assert stored.locked_at is None
    assert stored.attempts == 1
    assert stored.last_error is not None
