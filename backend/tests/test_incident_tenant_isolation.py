from collections.abc import Callable
from uuid import UUID

from httpx import AsyncClient

from tests.incident_helpers import (
    INCIDENTS_PATH,
    create_pipeline,
    ingest_failed_run,
    register,
)


async def test_cross_tenant_incident_and_evidence_access_returns_404(
    client_factory: Callable[[], AsyncClient],
) -> None:
    client_a, client_b = client_factory(), client_factory()
    await register(client_a, "a@example.com", "Org A")
    await register(client_b, "b@example.com", "Org B")

    pipeline_a = await create_pipeline(client_a)
    run_a = await ingest_failed_run(client_a, pipeline_a["id"], "a-run-1")
    incident = (
        await client_a.post(
            INCIDENTS_PATH,
            json={
                "pipeline_id": pipeline_a["id"],
                "pipeline_run_id": run_a["id"],
                "title": "Org A incident",
            },
        )
    ).json()

    evidence = (
        await client_a.post(
            f"{INCIDENTS_PATH}/{incident['id']}/evidence",
            json={
                "evidence_type": "manual_note",
                "source": "operator",
                "title": "Private note",
                "content": "tenant A only",
            },
        )
    ).json()

    assert (await client_b.get(INCIDENTS_PATH)).json()["total"] == 0
    assert (await client_b.get(f"{INCIDENTS_PATH}/{incident['id']}")).status_code == 404
    assert (await client_b.get(f"{INCIDENTS_PATH}/{incident['id']}/evidence")).status_code == 404
    assert (
        await client_b.patch(f"{INCIDENTS_PATH}/{incident['id']}", json={"title": "hijack"})
    ).status_code == 404
    assert (
        await client_b.post(
            f"{INCIDENTS_PATH}/{incident['id']}/status", json={"status": "investigating"}
        )
    ).status_code == 404
    assert (
        await client_b.post(
            f"{INCIDENTS_PATH}/{incident['id']}/evidence",
            json={"evidence_type": "manual_note", "source": "x", "title": "inject"},
        )
    ).status_code == 404

    # A tenant cannot attach another tenant's pipeline/run to its own incident.
    cross_pipeline = await client_b.post(
        INCIDENTS_PATH, json={"pipeline_id": pipeline_a["id"], "title": "cross pipeline"}
    )
    assert cross_pipeline.status_code == 404

    pipeline_b = await create_pipeline(client_b)
    cross_run = await client_b.post(
        INCIDENTS_PATH,
        json={
            "pipeline_id": pipeline_b["id"],
            "pipeline_run_id": run_a["id"],
            "title": "cross run",
        },
    )
    assert cross_run.status_code == 404

    # Cross-tenant list filters cannot reveal other organizations' resources.
    filtered = await client_b.get(
        INCIDENTS_PATH, params={"pipeline_id": pipeline_a["id"], "status": "new"}
    )
    assert filtered.json()["total"] == 0
    assert evidence["incident_id"] == incident["id"]


async def test_failed_task_run_must_belong_to_pipeline_run(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run_1 = await ingest_failed_run(client, pipeline["id"], "run-1")
    run_2 = await ingest_failed_run(client, pipeline["id"], "run-2")
    failed_task_run_id = next(
        task["id"] for task in run_1["task_runs"] if task["status"] == "failed"
    )

    mismatch = await client.post(
        INCIDENTS_PATH,
        json={
            "pipeline_id": pipeline["id"],
            "pipeline_run_id": run_2["id"],
            "failed_task_run_id": failed_task_run_id,
            "title": "Mismatched task",
        },
    )
    assert mismatch.status_code == 404

    missing_run = await client.post(
        INCIDENTS_PATH,
        json={
            "pipeline_id": pipeline["id"],
            "failed_task_run_id": failed_task_run_id,
            "title": "Missing run",
        },
    )
    assert missing_run.status_code == 422
    assert missing_run.json()["error"]["code"] == "invalid_task_run"

    valid = await client.post(
        INCIDENTS_PATH,
        json={
            "pipeline_id": pipeline["id"],
            "pipeline_run_id": run_1["id"],
            "failed_task_run_id": failed_task_run_id,
            "title": "Valid task incident",
        },
    )
    assert valid.status_code == 201
    assert valid.json()["failed_task_run_id"] == failed_task_run_id
    assert UUID(valid.json()["id"])


async def test_incident_does_not_expose_other_tenant_ids_in_filters(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    created = await client.post(
        INCIDENTS_PATH, json={"pipeline_id": pipeline["id"], "title": "Own"}
    )
    assert created.status_code == 201
    missing = await client.get(f"{INCIDENTS_PATH}/{UUID(int=999)}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "resource_not_found"


async def test_ai_investigation_route_is_authenticated_tenant_scoped_and_audited(
    client_factory: Callable[[], AsyncClient], monkeypatch
) -> None:
    from sqlalchemy import select

    from app.ai.investigation.schemas import InvestigationResult
    from app.api.v1 import incidents as incident_routes
    from app.db.session import SessionLocal
    from app.models.audit import AuditLog

    client_a, client_b = client_factory(), client_factory()
    await register(client_a, "investigate-a@example.com", "Investigation Org A")
    await register(client_b, "investigate-b@example.com", "Investigation Org B")
    pipeline = await create_pipeline(client_a)
    incident = await client_a.post(
        INCIDENTS_PATH,
        json={"pipeline_id": pipeline["id"], "title": "Synthetic failure"},
    )
    assert incident.status_code == 201
    incident_id = incident.json()["id"]
    called: list[str] = []

    async def fake_investigate(_context, *, incident_id, retrieved_knowledge=None):
        called.append(str(incident_id))
        return InvestigationResult(
            investigation_id=UUID(int=1),
            incident_id=incident_id,
            execution_status="failed",
            model_name="configured-model",
            error_category="provider_unavailable",
            latency_ms=0.1,
        )

    monkeypatch.setattr(incident_routes, "investigate_context", fake_investigate)
    unauthenticated = client_factory()
    denied = await unauthenticated.post(f"{INCIDENTS_PATH}/{incident_id}/investigate")
    assert denied.status_code == 401

    cross_tenant = await client_b.post(f"{INCIDENTS_PATH}/{incident_id}/investigate")
    assert cross_tenant.status_code == 404
    assert called == []
    assert (await client_b.get(f"{INCIDENTS_PATH}/{incident_id}/investigations")).status_code == 404

    response = await client_a.post(f"{INCIDENTS_PATH}/{incident_id}/investigate")
    assert response.status_code == 200
    assert response.json()["execution_status"] == "failed"
    assert called == [incident_id]
    listed = await client_a.get(f"{INCIDENTS_PATH}/{incident_id}/investigations")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    result_id = listed.json()[0]["investigation_id"]
    detail = await client_a.get(f"{INCIDENTS_PATH}/{incident_id}/investigations/{result_id}")
    assert detail.status_code == 200
    assert detail.json()["error_category"] == "provider_unavailable"
    assert (
        await client_b.get(f"{INCIDENTS_PATH}/{incident_id}/investigations/{result_id}")
    ).status_code == 404
    async with SessionLocal() as session:
        entry = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.incident_id == UUID(incident_id),
                    AuditLog.action == "investigation.ai.completed",
                )
            )
        ).scalar_one()
        assert entry.payload["error_category"] == "provider_unavailable"
        assert "evidence" not in entry.payload
