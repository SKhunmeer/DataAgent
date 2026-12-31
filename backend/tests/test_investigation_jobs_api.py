"""API and worker integration tests for asynchronous investigations."""

from collections.abc import Callable
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models import AuditLog, Job
from app.workers.runner import build_worker
from tests.incident_helpers import INCIDENTS_PATH, create_pipeline, register


async def _create_incident(client: AsyncClient, *, with_evidence: bool = False) -> dict:
    pipeline = await create_pipeline(client)
    created = await client.post(
        INCIDENTS_PATH,
        json={
            "pipeline_id": pipeline["id"],
            "title": "Async investigation incident",
            "severity": "high",
            "error_summary": "task failed with SQLSTATE 42P01",
        },
    )
    assert created.status_code == 201, created.text
    incident = created.json()
    if with_evidence:
        evidence = await client.post(
            f"{INCIDENTS_PATH}/{incident['id']}/evidence",
            json={
                "evidence_type": "error_message",
                "source": "airflow",
                "title": "Task error",
                "content": "ERROR: relation customer_mart does not exist",
            },
        )
        assert evidence.status_code == 201, evidence.text
    return incident


async def test_async_investigation_job_lifecycle_is_tenant_scoped_and_idempotent(
    client_factory: Callable[[], AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ai.investigation import service as ai_service

    class _UnexpectedProvider:
        async def investigate(self, *_args, **_kwargs):
            raise AssertionError("No provider call is expected for an evidence-free abstention")

    monkeypatch.setattr(ai_service, "configured_provider", lambda _settings: _UnexpectedProvider())
    owner, other = client_factory(), client_factory()
    await register(owner, "job-owner@example.com", "Job Org")
    await register(other, "job-other@example.com", "Other Job Org")
    incident = await _create_incident(owner)
    path = f"{INCIDENTS_PATH}/{incident['id']}/investigations"

    assert (await client_factory().post(path)).status_code == 401
    assert (await other.post(path)).status_code == 404
    assert (
        await other.get(f"{INCIDENTS_PATH}/{incident['id']}/investigation-job")
    ).status_code == 404
    assert (
        await owner.post(f"{INCIDENTS_PATH}/{UUID(int=999999)}/investigations")
    ).status_code == 404

    accepted = await owner.post(path)
    assert accepted.status_code == 202, accepted.text
    job = accepted.json()
    assert job["job_type"] == "investigate"
    assert job["status"] == "queued"
    assert job["incident_id"] == incident["id"]
    assert job["attempts"] == 0
    job_id = job["id"]

    # A repeated request while the job is active returns the same durable job.
    repeated = await owner.post(path)
    assert repeated.status_code == 202
    assert repeated.json()["id"] == job_id
    async with SessionLocal() as session:
        count = await session.scalar(
            select(func.count()).select_from(Job).where(Job.job_type == "investigate")
        )
        assert count == 1

    assert (await owner.get(f"/api/v1/jobs/{job_id}")).json()["status"] == "queued"
    assert (await other.get(f"/api/v1/jobs/{job_id}")).status_code == 404
    latest = await owner.get(f"{INCIDENTS_PATH}/{incident['id']}/investigation-job")
    assert latest.status_code == 200
    assert latest.json()["id"] == job_id

    worker = build_worker(worker_id="investigation-worker")
    assert await worker.process_next() is True

    done = await owner.get(f"/api/v1/jobs/{job_id}")
    assert done.status_code == 200
    assert done.json()["status"] == "succeeded"
    assert done.json()["attempts"] == 1
    assert done.json()["last_error"] is None

    results = await owner.get(f"{INCIDENTS_PATH}/{incident['id']}/investigations")
    assert results.status_code == 200
    assert len(results.json()) == 1
    result = results.json()[0]
    assert result["execution_status"] == "success"
    assert result["abstained"] is True
    assert result["grounding_status"] == "insufficient_evidence"
    assert result["incident_id"] == incident["id"]

    async with SessionLocal() as session:
        actions = (
            await session.execute(
                select(AuditLog.action).where(
                    AuditLog.incident_id == UUID(incident["id"]),
                    AuditLog.action.in_(("investigation.ai.queued", "investigation.ai.completed")),
                )
            )
        ).scalars()
        assert set(actions) == {"investigation.ai.queued", "investigation.ai.completed"}


async def test_async_investigation_provider_failure_is_persisted_and_job_fails_safely(
    client: AsyncClient,
) -> None:
    await register(client, "job-failure@example.com", "Failure Org")
    incident = await _create_incident(client, with_evidence=True)
    accepted = await client.post(f"{INCIDENTS_PATH}/{incident['id']}/investigations")
    assert accepted.status_code == 202
    job_id = accepted.json()["id"]

    worker = build_worker(worker_id="investigation-failure-worker")
    assert await worker.process_next() is True

    job = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert job["status"] == "failed"
    assert job["attempts"] == 1
    assert "provider_unavailable" in (job["last_error"] or "")
    assert "Traceback" not in (job["last_error"] or "")

    results = (await client.get(f"{INCIDENTS_PATH}/{incident['id']}/investigations")).json()
    assert len(results) == 1
    assert results[0]["execution_status"] == "failed"
    assert results[0]["error_category"] == "provider_unavailable"
    assert results[0]["grounding_status"] == "generation_failed"

    # The failed investigation is terminal for this job; a second poll does not retry it.
    assert await worker.process_next() is False
    still = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert still["status"] == "failed"
    assert still["attempts"] == 1


async def test_investigation_job_status_requires_authentication(client: AsyncClient) -> None:
    response = await client.get(f"/api/v1/jobs/{UUID(int=1)}")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"
