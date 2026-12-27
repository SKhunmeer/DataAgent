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
