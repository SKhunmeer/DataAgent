"""Integration tests for the worker, the app lifespan, Redis wake-up, and pipelines.

These tests use the real PostgreSQL test database and the real Redis container.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
import redis.asyncio as redis
from httpx import AsyncClient
from sqlalchemy import select, update

from app.config import get_settings
from app.db.session import SessionLocal
from app.models import Job, Organization, PipelineRun, TaskRun
from app.observability.metrics import metrics
from app.services import jobs as job_service
from app.workers import runner
from app.workers.queue import QUEUE_KEY
from app.workers.runner import build_worker

PIPELINES_PATH = "/api/v1/pipelines"


@contextmanager
def capture_logs(logger_name: str) -> Iterator[list[logging.LogRecord]]:
    records: list[logging.LogRecord] = []

    class _Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    logger = logging.getLogger(logger_name)
    handler = _Collector(level=logging.DEBUG)
    logger.addHandler(handler)
    try:
        yield records
    finally:
        logger.removeHandler(handler)


@pytest_asyncio.fixture(loop_scope="session", autouse=True)
async def clean_redis_queue() -> AsyncIterator[None]:
    client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
    try:
        await client.delete(QUEUE_KEY)
        yield
        await client.delete(QUEUE_KEY)
    finally:
        await client.aclose()


async def _make_organization() -> UUID:
    async with SessionLocal() as session:
        organization = Organization(
            name="Acme Data",
            slug=f"acme-{datetime.now(UTC).timestamp()}",
        )
        session.add(organization)
        await session.commit()
        return organization.id


async def _create_job(
    organization_id: UUID,
    job_type: str = "test_job",
    *,
    max_attempts: int = 3,
    payload: dict[str, Any] | None = None,
) -> UUID:
    async with SessionLocal() as session:
        job = await job_service.create_job(
            session,
            organization_id=organization_id,
            job_type=job_type,
            max_attempts=max_attempts,
            payload=payload,
        )
        await session.commit()
        return job.id


async def _load_job(job_id: UUID) -> Job:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        return job


async def _wait_for_job_status(job_id: UUID, status: str, timeout: float = 5.0) -> Job:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        job = await _load_job(job_id)
        if job.status == status:
            return job
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"Job {job_id} stayed in status '{job.status}', wanted '{status}'")
        await asyncio.sleep(0.02)


async def _register(client: AsyncClient, email: str, organization_name: str) -> dict:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "correct-horse-battery",
            "display_name": "Test User",
            "organization_name": organization_name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_redis_container_is_reachable() -> None:
    async def _ping() -> bool:
        client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
        try:
            return bool(await client.ping())
        finally:
            await client.aclose()

    assert asyncio.run(_ping()) is True


async def test_app_lifespan_starts_worker_and_runs_jobs(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "worker_enabled", True)
    monkeypatch.setattr(settings, "worker_poll_interval_seconds", 0.05)

    ran: list[UUID] = []

    async def handler(_session, job: Job) -> None:
        ran.append(job.id)

    created: dict[str, runner.JobWorker] = {}
    real_build = runner.build_worker

    def build() -> runner.JobWorker:
        worker = real_build({"lifecycle_job": handler})
        created["worker"] = worker
        return worker

    monkeypatch.setattr(runner, "build_worker", build)

    organization_id = await _make_organization()
    async with app.router.lifespan_context(app):
        assert "worker" in created
        job_id = await _create_job(organization_id, "lifecycle_job")
        job = await _wait_for_job_status(job_id, "succeeded")
        assert job.locked_by is None
        assert ran == [job_id]

    # After shutdown the worker task has finished and no job is left running.
    stored = await _load_job(job_id)
    assert stored.status == "succeeded"


async def test_lifespan_shutdown_waits_for_in_flight_job(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "worker_enabled", True)
    monkeypatch.setattr(settings, "worker_poll_interval_seconds", 0.05)

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_handler(_session, _job: Job) -> None:
        started.set()
        await release.wait()

    real_build = runner.build_worker
    monkeypatch.setattr(runner, "build_worker", lambda: real_build({"slow_job": slow_handler}))

    organization_id = await _make_organization()
    job_id: UUID | None = None

    async def use_lifespan() -> None:
        async with app.router.lifespan_context(app):
            nonlocal job_id
            job_id = await _create_job(organization_id, "slow_job")
            await asyncio.wait_for(started.wait(), timeout=3)
            # The context exits while the handler is still running.

    lifespan_task = asyncio.create_task(use_lifespan())
    await asyncio.sleep(0.2)
    assert not lifespan_task.done(), "shutdown returned before the in-flight handler finished"
    release.set()
    await asyncio.wait_for(lifespan_task, timeout=3)
    assert job_id is not None
    job = await _load_job(job_id)
    assert job.status == "succeeded"


async def test_worker_wakes_on_redis_signal(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    # A long poll interval proves the job is picked up by the Redis signal, not the poll.
    monkeypatch.setattr(settings, "worker_poll_interval_seconds", 10.0)

    ran: list[UUID] = []

    async def handler(_session, job: Job) -> None:
        ran.append(job.id)

    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        assert await client.ping() is True
        assert await client.llen(QUEUE_KEY) == 0
    finally:
        await client.aclose()

    organization_id = await _make_organization()
    worker = build_worker({"redis_job": handler}, worker_id="redis-worker")
    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(worker.run_forever(stop_event))
    try:
        await asyncio.sleep(0.2)  # let the worker block on BLPOP
        job_id = await _create_job(organization_id, "redis_job")
        started_at = asyncio.get_running_loop().time()
        # Send the wake-up signal the same way the API does.
        from app.workers.queue import enqueue_job

        await enqueue_job(job_id)
        job = await _wait_for_job_status(job_id, "succeeded", timeout=3.0)
        elapsed = asyncio.get_running_loop().time() - started_at
        assert elapsed < 3.0, f"Job waited {elapsed:.1f}s; Redis wake-up did not work"
        assert ran == [job_id]
        assert job.attempts == 1
    finally:
        stop_event.set()
        await asyncio.wait_for(worker_task, timeout=12)

    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        assert await client.llen(QUEUE_KEY) == 0
    finally:
        await client.aclose()


async def test_worker_finds_jobs_when_redis_is_unavailable(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_poll_interval_seconds", 0.1)

    def broken_redis() -> redis.Redis:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(runner, "get_redis", broken_redis)

    ran: list[UUID] = []

    async def handler(_session, job: Job) -> None:
        ran.append(job.id)

    organization_id = await _make_organization()
    worker = build_worker({"poll_job": handler}, worker_id="poll-worker")

    with capture_logs("datasentinel.worker") as records:
        stop_event = asyncio.Event()
        worker_task = asyncio.create_task(worker.run_forever(stop_event))
        try:
            job_id = await _create_job(organization_id, "poll_job")
            await _wait_for_job_status(job_id, "succeeded", timeout=3.0)
            assert ran == [job_id]
        finally:
            stop_event.set()
            await asyncio.wait_for(worker_task, timeout=3)

    events = {record.event for record in records if hasattr(record, "event")}
    assert "queue.wakeup_failed" in events
    assert "job.succeeded" in events


async def test_enqueue_job_safely_swallows_redis_failure_with_a_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers import queue

    def broken_redis() -> redis.Redis:
        raise ConnectionError("redis is down")

    monkeypatch.setattr(queue, "get_redis", broken_redis)
    job_id = UUID(int=1)
    with capture_logs("datasentinel.queue") as records:
        await queue.enqueue_job_safely(job_id)
    assert any(getattr(record, "event", None) == "queue.enqueue_failed" for record in records)


async def test_concurrent_workers_run_each_job_once(migrated_database: None) -> None:
    organization_id = await _make_organization()
    job_ids = [await _create_job(organization_id, "race_job") for _ in range(8)]

    executions: dict[UUID, int] = {}

    async def handler(_session, job: Job) -> None:
        executions[job.id] = executions.get(job.id, 0) + 1
        await asyncio.sleep(0.05)

    workers = [build_worker({"race_job": handler}, worker_id=f"w{i}") for i in range(4)]

    async def drain(worker: runner.JobWorker) -> None:
        while await worker.process_next():
            pass

    await asyncio.gather(*(drain(worker) for worker in workers))

    assert sorted(executions) == sorted(job_ids)
    assert all(count == 1 for count in executions.values())
    async with SessionLocal() as session:
        stored = (
            await session.execute(select(Job).where(Job.organization_id == organization_id))
        ).scalars()
        assert all(job.status == "succeeded" and job.attempts == 1 for job in stored)


async def test_lease_expiry_recovers_job_from_interrupted_worker(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "job_lease_seconds", 60)

    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, "recover_job", max_attempts=3)

    # Worker A claims the job and then dies before it finishes or fails it.
    async with SessionLocal() as session:
        claimed = await job_service.claim_next_job(session, "worker-a")
        assert claimed is not None
        assert claimed.id == job_id

    ran: list[UUID] = []

    async def handler(_session, job: Job) -> None:
        ran.append(job.id)

    # Before the lease expires, worker B must not take the job.
    worker_b = build_worker({"recover_job": handler}, worker_id="worker-b")
    assert await worker_b.process_next() is False
    assert ran == []

    # Simulate the lease expiring (worker A stopped sending heartbeats).
    stale_at = datetime.now(UTC) - timedelta(seconds=120)
    async with SessionLocal() as session:
        await session.execute(update(Job).where(Job.id == job_id).values(locked_at=stale_at))
        await session.commit()

    assert await worker_b.process_next() is True
    job = await _load_job(job_id)
    assert job.status == "succeeded"
    assert job.locked_by is None
    assert job.attempts == 2
    assert job.last_error is None
    assert ran == [job_id]


async def test_long_running_handler_keeps_lease_and_blocks_other_worker(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "job_lease_seconds", 0.3)

    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, "long_job", max_attempts=2)
    started = asyncio.Event()

    async def slow_handler(_session, _job: Job) -> None:
        started.set()
        await asyncio.sleep(0.9)  # runs three times longer than the lease

    stolen: list[UUID] = []

    async def other_handler(_session, job: Job) -> None:
        stolen.append(job.id)

    worker_a = build_worker({"long_job": slow_handler}, worker_id="worker-a")
    worker_b = build_worker({"long_job": other_handler}, worker_id="worker-b")

    task_a = asyncio.create_task(worker_a.process_next())
    await asyncio.wait_for(started.wait(), timeout=3)
    while not task_a.done():
        # The heartbeat keeps the lease fresh, so worker B must never claim the job.
        await worker_b.process_next()
        await asyncio.sleep(0.1)

    assert await task_a is True
    assert stolen == []
    job = await _load_job(job_id)
    assert job.status == "succeeded"
    assert job.attempts == 1


async def test_cancelled_worker_leaves_job_recoverable_after_lease(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "job_lease_seconds", 60)

    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, "cancel_job", max_attempts=3)

    started = asyncio.Event()

    async def hanging_handler(_session, _job: Job) -> None:
        started.set()
        await asyncio.Event().wait()

    worker_a = build_worker({"cancel_job": hanging_handler}, worker_id="worker-a")
    task = asyncio.create_task(worker_a.process_next())
    await asyncio.wait_for(started.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # A hard interruption leaves the job in `running`, not lost or failed.
    interrupted = await _load_job(job_id)
    assert interrupted.status == "running"
    assert interrupted.locked_by == "worker-a"

    # After the lease expires another worker recovers and completes the job.
    async with SessionLocal() as session:
        await session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(locked_at=datetime.now(UTC) - timedelta(seconds=120))
        )
        await session.commit()

    ran: list[UUID] = []

    async def handler(_session, job: Job) -> None:
        ran.append(job.id)

    worker_b = build_worker({"cancel_job": handler}, worker_id="worker-b")
    assert await worker_b.process_next() is True
    recovered = await _load_job(job_id)
    assert recovered.status == "succeeded"
    assert recovered.attempts == 2
    assert ran == [job_id]


async def test_retry_after_handler_failure_then_success(
    migrated_database: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "job_retry_backoff_seconds", 0.0)

    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, "flaky_job", max_attempts=3)
    calls = {"count": 0}

    async def flaky_handler(_session, _job: Job) -> None:
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("transient failure")

    worker = build_worker({"flaky_job": flaky_handler}, worker_id="retry-worker")

    with capture_logs("datasentinel.worker") as records:
        assert await worker.process_next() is True

    retried = await _load_job(job_id)
    assert retried.status == "queued"
    assert retried.attempts == 1
    assert "transient failure" in (retried.last_error or "")
    assert any(
        getattr(record, "event", None) == "job.retry" and record.levelno == logging.WARNING
        for record in records
    )

    assert await worker.process_next() is True
    done = await _load_job(job_id)
    assert done.status == "succeeded"
    assert done.attempts == 2
    assert done.last_error is None
    assert calls["count"] == 2
    rendered = metrics.render()
    assert 'datasentinel_jobs_retried_total{job_type="flaky_job"}' in rendered
    assert 'datasentinel_jobs_succeeded_total{job_type="flaky_job"}' in rendered


async def test_handler_failure_is_logged_and_job_fails_after_max_attempts(
    migrated_database: None,
) -> None:
    organization_id = await _make_organization()
    job_id = await _create_job(organization_id, "dead_job", max_attempts=1)

    async def broken_handler(_session, _job: Job) -> None:
        raise ValueError("permanent failure")

    worker = build_worker({"dead_job": broken_handler}, worker_id="dead-worker")
    with capture_logs("datasentinel.worker") as records:
        assert await worker.process_next() is True

    job = await _load_job(job_id)
    assert job.status == "failed"
    assert "ValueError: permanent failure" in (job.last_error or "")
    assert any(
        getattr(record, "event", None) == "job.failed"
        and record.levelno == logging.ERROR
        and record.exc_info
        for record in records
    )


async def test_worker_and_pipeline_metrics_from_live_worker(
    migrated_database: None, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Use the app lifespan path with a real handler so /metrics shows live worker output.
    from app.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "worker_enabled", True)
    monkeypatch.setattr(settings, "worker_poll_interval_seconds", 0.05)
    real_build = runner.build_worker

    async def handler(_session, _job: Job) -> None:
        return None

    monkeypatch.setattr(runner, "build_worker", lambda: real_build({"metrics_job": handler}))
    organization_id = await _make_organization()
    async with app.router.lifespan_context(app):
        job_id = await _create_job(organization_id, "metrics_job")
        await _wait_for_job_status(job_id, "succeeded", timeout=3)

    response = await client.get("/metrics")
    assert response.status_code == 200
    text = response.text
    assert 'datasentinel_jobs_claimed_total{job_type="metrics_job"}' in text
    assert 'datasentinel_jobs_succeeded_total{job_type="metrics_job"}' in text

    # The first scrape is counted for the next scrape.
    second = await client.get("/metrics")
    assert second.status_code == 200
    assert (
        'datasentinel_http_requests_total{method="GET",path="/metrics",status="200"}' in second.text
    )


async def test_pipeline_run_transitions_end_to_end(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    created = await client.post(
        PIPELINES_PATH,
        json={
            "name": "Orders daily",
            "external_dag_id": "orders_daily",
            "external_connection_ref": "airflow_default",
            "tasks": [
                {"external_task_id": "extract"},
                {"external_task_id": "transform", "depends_on_task_ids": ["extract"]},
                {"external_task_id": "load", "depends_on_task_ids": ["transform"]},
            ],
        },
    )
    assert created.status_code == 201, created.text
    pipeline_id = created.json()["id"]
    task_names = {task["id"]: task["external_task_id"] for task in created.json()["tasks"]}
    runs_path = f"{PIPELINES_PATH}/{pipeline_id}/runs"

    def by_task(body: dict) -> dict[str, dict]:
        return {task_names[task["pipeline_task_id"]]: task for task in body["task_runs"]}

    # Run is queued with all tasks queued.
    queued = await client.post(
        runs_path,
        json={
            "external_run_id": "run-1",
            "status": "queued",
            "tasks": [
                {"external_task_id": "extract", "status": "queued"},
                {"external_task_id": "transform", "status": "queued"},
                {"external_task_id": "load", "status": "queued"},
            ],
        },
    )
    assert queued.status_code == 201, queued.text
    run_id = queued.json()["id"]
    assert {task["status"] for task in by_task(queued.json()).values()} == {"queued"}

    # Run starts and extract succeeds, transform starts.
    running = await client.post(
        runs_path,
        json={
            "external_run_id": "run-1",
            "status": "running",
            "tasks": [
                {"external_task_id": "extract", "status": "success"},
                {"external_task_id": "transform", "status": "running"},
            ],
        },
    )
    assert running.status_code == 201
    assert running.json()["id"] == run_id
    statuses = {name: task["status"] for name, task in by_task(running.json()).items()}
    assert statuses == {
        "extract": "success",
        "transform": "running",
        "load": "queued",
    }

    # Transform fails with a log, load is marked upstream_failed, the run fails.
    failed = await client.post(
        runs_path,
        json={
            "external_run_id": "run-1",
            "status": "failed",
            "tasks": [
                {
                    "external_task_id": "transform",
                    "status": "failed",
                    "error_summary": "syntax error",
                    "log_text": "ERROR: syntax error at line 4\n",
                },
                {"external_task_id": "load", "status": "upstream_failed"},
            ],
        },
    )
    assert failed.status_code == 201
    body = failed.json()
    assert body["status"] == "failed"
    tasks_after_failure = by_task(body)
    assert tasks_after_failure["transform"]["status"] == "failed"
    assert tasks_after_failure["transform"]["error_summary"] == "syntax error"
    assert tasks_after_failure["load"]["status"] == "upstream_failed"
    assert tasks_after_failure["extract"]["status"] == "success"

    # A second try of the failed task is stored as a new task run.
    retry = await client.post(
        runs_path,
        json={
            "external_run_id": "run-1",
            "status": "running",
            "tasks": [
                {"external_task_id": "transform", "status": "running", "try_number": 2},
            ],
        },
    )
    assert retry.status_code == 201
    transform_task_id = tasks_after_failure["transform"]["pipeline_task_id"]
    transform_tries = [
        task["try_number"]
        for task in retry.json()["task_runs"]
        if task["pipeline_task_id"] == transform_task_id
    ]
    assert sorted(transform_tries) == [1, 2]

    stored = await client.get(f"{PIPELINES_PATH}/{pipeline_id}/runs/{run_id}")
    assert stored.status_code == 200
    assert stored.json()["status"] == "running"

    async with SessionLocal() as session:
        run = await session.get(PipelineRun, UUID(run_id))
        assert run is not None
        assert run.status == "running"
        task_rows = (
            (await session.execute(select(TaskRun).where(TaskRun.pipeline_run_id == run.id)))
            .scalars()
            .all()
        )
        assert len(task_rows) == 4
        assert sorted(row.try_number for row in task_rows) == [1, 1, 1, 2]
