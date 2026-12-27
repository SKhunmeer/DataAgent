import asyncio
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from app.db.session import SessionLocal
from app.models import AuditLog, Job
from app.models.incident import EvidenceItem, Incident
from app.models.pipeline import PipelineConfig, PipelineRun
from app.services import incidents as incident_service
from app.services import jobs as job_service
from app.workers.handlers.incidents import PIPELINE_FAILURE_EVENT_JOB
from app.workers.runner import build_worker
from tests.incident_helpers import (
    INCIDENTS_PATH,
    create_pipeline,
    ingest_failed_run,
    register,
)


async def _run_job(worker_id: str = "incident-worker") -> None:
    worker = build_worker(worker_id=worker_id)
    assert await worker.process_next() is True


async def _make_queued_jobs_due() -> None:
    async with SessionLocal() as session:
        await session.execute(
            text("UPDATE jobs SET run_after = now() - interval '1 minute' "
                 "WHERE status = 'queued'")
        )
        await session.commit()


async def _job_for_run(run_id: UUID) -> Job:
    async with SessionLocal() as session:
        result = await session.execute(
            select(Job).where(
                Job.job_type == PIPELINE_FAILURE_EVENT_JOB,
                Job.payload.contains({"pipeline_run_id": str(run_id)}),
            )
        )
        job = result.scalar_one()
        await session.refresh(job)
        return job


async def test_pipeline_failure_creates_incident_and_evidence_automatically(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WORKER_ENABLED", "false")
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    org_id = UUID((await client.get("/api/v1/auth/me")).json()["organization"]["id"])
    # Add a prior successful run and a current config to exercise all evidence collectors.
    async with SessionLocal() as session:
        session.add(
            PipelineRun(
                organization_id=org_id,
                pipeline_id=UUID(pipeline["id"]),
                external_run_id="auto-run-0",
                status="success",
            )
        )
        session.add(
            PipelineConfig(
                organization_id=org_id,
                pipeline_id=UUID(pipeline["id"]),
                target_type="airflow_connection",
                target_key="conn",
                version=1,
                content="dags: {}",
                content_hash="abc123",
                is_current=True,
            )
        )
        await session.commit()
    run = await ingest_failed_run(client, pipeline["id"], "auto-run-1")

    # The failure update enqueued a durable job in the same transaction.
    async with SessionLocal() as session:
        jobs = (
            await session.execute(
                select(Job).where(Job.job_type == PIPELINE_FAILURE_EVENT_JOB)
            )
        ).scalars()
        queued = list(jobs)
    assert len(queued) == 1
    assert queued[0].payload == {"pipeline_run_id": run["id"]}
    assert queued[0].status == "queued"

    await _run_job()

    job = await _job_for_run(UUID(run["id"]))
    assert job.status == "succeeded"
    assert job.attempts == 1

    listed = await client.get(INCIDENTS_PATH)
    assert listed.json()["total"] == 1
    incident = listed.json()["items"][0]
    assert incident["status"] == "new"
    assert incident["source"] == "pipeline_failure_event"
    assert incident["severity"] == "medium"
    assert incident["pipeline_run_id"] == run["id"]
    assert "Orders daily failed" in incident["title"]
    assert "division by zero" in (incident["error_summary"] or "")

    failed_task = next(t for t in run["task_runs"] if t["status"] == "failed")
    assert incident["failed_task_run_id"] == failed_task["id"]

    evidence = (await client.get(f"{INCIDENTS_PATH}/{incident['id']}/evidence")).json()
    evidence_types = {item["evidence_type"] for item in evidence}
    assert {
        "execution_metadata",
        "pipeline_configuration",
        "task_failure",
        "error_message",
        "pipeline_logs",
        "historical_runs",
    } <= evidence_types
    assert all("secret-should-be-redacted" not in str(item["data"]) for item in evidence)
    assert all("password=" not in (item["content"] or "") for item in evidence)

    context = await client.get(f"{INCIDENTS_PATH}/{incident['id']}/investigation-context")
    assert context.status_code == 200
    body = context.json()
    assert body["schema_version"] == "1.0"
    assert body["failed_run"]["items"][0]["status"] == "failed"
    assert any(item["failed"] for item in body["failed_tasks"]["items"])
    assert body["historical_runs"]["items"][0]["status"] == "success"
    assert body["evidence_references"]
    assert "schema_snapshot" in body["missing_information"]
    assert "secret-should-be-redacted" not in str(body)
    assert "password=" not in str(body)

    async with SessionLocal() as session:
        actions = (
            await session.execute(
                select(AuditLog.action).where(AuditLog.incident_id == UUID(incident["id"]))
            )
        ).scalars()
        assert "incident.created" in list(actions)


async def test_duplicate_failure_delivery_and_reingestion_are_idempotent(
    client: AsyncClient,
) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"], "duplicate-run")

    await _run_job()
    first = (await client.get(INCIDENTS_PATH)).json()["items"][0]
    first_evidence = (await client.get(f"{INCIDENTS_PATH}/{first['id']}/evidence")).json()

    # Re-ingesting the same failed run enqueues at most one new job; processing it is
    # idempotent and does not duplicate incidents or evidence.
    await ingest_failed_run(client, pipeline["id"], "duplicate-run")
    await _run_job(worker_id="reingest-worker")

    # Simulate a duplicate worker delivery of the same failure event.
    async with SessionLocal() as session:
        job = await job_service.create_job(
            session,
            organization_id=UUID(
                (await client.get("/api/v1/auth/me")).json()["organization"]["id"]
            ),
            job_type=PIPELINE_FAILURE_EVENT_JOB,
            payload={"pipeline_run_id": run["id"]},
        )
        await session.commit()
        duplicate_job_id = job.id

    await _run_job(worker_id="second-worker")
    async with SessionLocal() as session:
        duplicate_job = await session.get(Job, duplicate_job_id)
        assert duplicate_job is not None and duplicate_job.status == "succeeded"

    incidents = (await client.get(INCIDENTS_PATH)).json()
    assert incidents["total"] == 1
    assert incidents["items"][0]["id"] == first["id"]
    evidence = (await client.get(f"{INCIDENTS_PATH}/{first['id']}/evidence")).json()
    assert [item["id"] for item in evidence] == [item["id"] for item in first_evidence]


async def test_multiple_failed_tasks_create_distinct_incidents(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    await ingest_failed_run(
        client,
        pipeline["id"],
        "multi-fail-run",
        task_statuses={"extract": "failed", "transform": "failed", "load": "failed"},
    )
    await _run_job()
    incidents = (await client.get(INCIDENTS_PATH)).json()
    assert incidents["total"] == 3
    assert len({item["failed_task_run_id"] for item in incidents["items"]}) == 3
    assert all(item["severity"] == "high" for item in incidents["items"])


async def test_transient_handler_failure_retries_without_duplicates(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"], "retry-run")

    real_process = incident_service.process_pipeline_failure_event
    calls = {"count": 0}

    async def flaky(session, organization_id, pipeline_run_id):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("transient db hiccup")
        return await real_process(session, organization_id, pipeline_run_id)

    monkeypatch.setattr(incident_service, "process_pipeline_failure_event", flaky)
    worker = build_worker(worker_id="retry-worker")
    assert await worker.process_next() is True
    job = await _job_for_run(UUID(run["id"]))
    assert job.status == "queued"
    assert job.attempts == 1
    assert "transient db hiccup" in (job.last_error or "")
    assert (await client.get(INCIDENTS_PATH)).json()["total"] == 0

    await _make_queued_jobs_due()
    assert await worker.process_next() is True
    job = await _job_for_run(UUID(run["id"]))
    assert job.status == "succeeded"
    assert job.attempts == 2
    incidents = (await client.get(INCIDENTS_PATH)).json()
    assert incidents["total"] == 1
    evidence = (await client.get(f"{INCIDENTS_PATH}/{incidents['items'][0]['id']}/evidence")).json()
    assert len(evidence) == 4


async def test_partial_processing_is_rolled_back_and_retried_cleanly(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    await ingest_failed_run(client, pipeline["id"], "partial-run")

    real_attach = incident_service.attach_evidence
    calls = {"count": 0}

    async def fail_on_second_evidence(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("evidence store unavailable")
        return await real_attach(*args, **kwargs)

    monkeypatch.setattr(incident_service, "attach_evidence", fail_on_second_evidence)
    worker = build_worker(worker_id="partial-worker")
    assert await worker.process_next() is True
    assert (await client.get(INCIDENTS_PATH)).json()["total"] == 0
    async with SessionLocal() as session:
        assert (await session.execute(select(EvidenceItem))).scalars().all() == []
        assert (await session.execute(select(AuditLog))).scalars().all() == []

    monkeypatch.setattr(incident_service, "attach_evidence", real_attach)
    await _make_queued_jobs_due()
    assert await worker.process_next() is True
    incidents = (await client.get(INCIDENTS_PATH)).json()
    assert incidents["total"] == 1
    evidence = (await client.get(f"{INCIDENTS_PATH}/{incidents['items'][0]['id']}/evidence")).json()
    assert len(evidence) == 4


async def test_permanent_processing_failure_is_not_retried(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "owner@example.com", "Acme Data")
    # Create a job referencing a run that does not exist to trigger a permanent error.
    org_id = UUID((await client.get("/api/v1/auth/me")).json()["organization"]["id"])
    async with SessionLocal() as session:
        permanent = await job_service.create_job(
            session,
            organization_id=org_id,
            job_type=PIPELINE_FAILURE_EVENT_JOB,
            payload={"pipeline_run_id": str(UUID(int=999999))},
        )
        await session.commit()
        permanent_job_id = permanent.id

    worker = build_worker(worker_id="permanent-worker")
    assert await worker.process_next() is True
    async with SessionLocal() as session:
        job = await session.get(Job, permanent_job_id)
    assert job is not None and job.status == "failed"
    assert job.attempts == 1
    assert "resource_not_found" in (job.last_error or "")


async def test_concurrent_duplicate_incident_creation_is_safe(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"], "race-run")
    org_id = UUID((await client.get("/api/v1/auth/me")).json()["organization"]["id"])
    payload = incident_service.IncidentCreateRequest(
        pipeline_id=UUID(pipeline["id"]),
        pipeline_run_id=UUID(run["id"]),
        title="Concurrent incident",
    )

    async def create():
        async with SessionLocal() as session:
            return await incident_service.create_incident(
                session, org_id, payload, source="pipeline_failure_event"
            )

    results = await asyncio.gather(create(), create())
    assert sum(1 for _, created in results if created) == 1
    assert results[0][0].id == results[1][0].id
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(Incident).where(Incident.pipeline_run_id == UUID(run["id"]))
            )
        ).scalars()
        assert len(list(rows)) == 1


async def test_lifespan_worker_creates_incident_from_pipeline_failure(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings
    from app.main import app

    settings = get_settings()
    monkeypatch.setattr(settings, "worker_enabled", True)
    monkeypatch.setattr(settings, "worker_poll_interval_seconds", 0.05)

    async with app.router.lifespan_context(app):
        await register(client, "owner@example.com", "Acme Data")
        pipeline = await create_pipeline(client)
        run = await ingest_failed_run(client, pipeline["id"], "lifespan-run")
        deadline = asyncio.get_running_loop().time() + 5
        while True:
            incidents = (await client.get(INCIDENTS_PATH)).json()
            if incidents["total"] == 1:
                break
            assert asyncio.get_running_loop().time() < deadline
            await asyncio.sleep(0.05)
        assert incidents["items"][0]["pipeline_run_id"] == run["id"]
