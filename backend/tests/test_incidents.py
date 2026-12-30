from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import AuditLog
from app.models.incident import EvidenceItem, Incident
from tests.incident_helpers import (
    INCIDENTS_PATH,
    create_pipeline,
    ingest_failed_run,
    register,
)


async def _incident_payload(pipeline: dict, run: dict | None = None) -> dict:
    payload: dict = {
        "pipeline_id": pipeline["id"],
        "title": "Manual incident: extract failed",
        "description": "Detected by operator",
        "severity": "high",
        "metadata": {"team": "data", "password": "super-secret"},
    }
    if run is not None:
        payload["pipeline_run_id"] = run["id"]
    return payload


async def test_api_requires_authentication(client: AsyncClient) -> None:
    assert (await client.get(INCIDENTS_PATH)).status_code == 401
    assert (await client.post(INCIDENTS_PATH, json={})).status_code == 401
    random_id = str(UUID(int=1))
    assert (await client.get(f"{INCIDENTS_PATH}/{random_id}")).status_code == 401
    assert (await client.get(f"{INCIDENTS_PATH}/{random_id}/evidence")).status_code == 401
    status_response = await client.post(
        f"{INCIDENTS_PATH}/{random_id}/status", json={"status": "closed"}
    )
    assert status_response.status_code == 401


async def test_create_list_get_update_and_audit(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"])

    created = await client.post(INCIDENTS_PATH, json=await _incident_payload(pipeline, run))
    assert created.status_code == 201, created.text
    incident = created.json()
    assert incident["status"] == "new"
    assert incident["severity"] == "high"
    assert incident["source"] == "manual"
    assert incident["pipeline_run_id"] == run["id"]
    assert incident["metadata"]["password"] == "[REDACTED]"
    assert incident["metadata"]["team"] == "data"

    # Duplicate manual creation for the same failed run returns the same incident.
    duplicate = await client.post(INCIDENTS_PATH, json=await _incident_payload(pipeline, run))
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == incident["id"]

    listing = await client.get(INCIDENTS_PATH)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert len(listing.json()["items"]) == 1

    detail = await client.get(f"{INCIDENTS_PATH}/{incident['id']}")
    assert detail.status_code == 200
    assert detail.json()["id"] == incident["id"]
    assert detail.json()["evidence"] == []

    patched = await client.patch(
        f"{INCIDENTS_PATH}/{incident['id']}",
        json={"title": "Updated title", "severity": "critical", "status": "closed"},
    )
    assert patched.status_code == 422
    assert patched.json()["error"]["code"] == "validation_error"

    patched = await client.patch(
        f"{INCIDENTS_PATH}/{incident['id']}",
        json={"title": "Updated title", "severity": "critical"},
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Updated title"
    assert patched.json()["severity"] == "critical"

    for bad_title in (None, "   "):
        invalid = await client.patch(
            f"{INCIDENTS_PATH}/{incident['id']}", json={"title": bad_title}
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["code"] == "invalid_update"

    async with SessionLocal() as session:
        logs = (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.incident_id == UUID(incident["id"]))
                .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            )
        ).scalars()
        actions = [log.action for log in logs]
        assert actions == ["incident.created", "incident.updated"]
        assert all(log.actor_id is not None for log in logs)


async def test_lifecycle_transitions_timestamps_and_audit(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    created = await client.post(INCIDENTS_PATH, json=await _incident_payload(pipeline))
    incident_id = created.json()["id"]

    invalid = await client.post(
        f"{INCIDENTS_PATH}/{incident_id}/status", json={"status": "recovering"}
    )
    assert invalid.status_code == 409
    assert invalid.json()["error"]["code"] == "invalid_status_transition"

    transitions = [
        ("investigating", None),
        ("awaiting_approval", None),
        ("approved", None),
        ("recovering", None),
        ("resolved", "resolved_at"),
        ("investigating", None),
        ("needs_info", None),
        ("closed", "closed_at"),
    ]
    for target, timestamp_field in transitions:
        response = await client.post(
            f"{INCIDENTS_PATH}/{incident_id}/status", json={"status": target}
        )
        assert response.status_code == 200, f"{target}: {response.text}"
        body = response.json()
        assert body["status"] == target
        if timestamp_field:
            assert body[timestamp_field] is not None
        else:
            assert body["resolved_at"] is None if target == "investigating" else True

    # Terminal state cannot transition further.
    terminal = await client.post(
        f"{INCIDENTS_PATH}/{incident_id}/status", json={"status": "investigating"}
    )
    assert terminal.status_code == 409

    async with SessionLocal() as session:
        logs = (
            await session.execute(
                select(AuditLog)
                .where(AuditLog.action == "incident.status_changed")
                .order_by(AuditLog.id.asc())
            )
        ).scalars()
        assert len(list(logs)) == len(transitions)
        actions = (
            await session.execute(
                select(AuditLog.action).where(
                    AuditLog.incident_id == UUID(incident_id),
                    AuditLog.action.in_(("incident.resolved", "incident.closed")),
                )
            )
        ).scalars()
        assert set(actions) == {"incident.resolved", "incident.closed"}


async def test_list_filters_pagination_and_validation(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline_a = await create_pipeline(client, external_dag_id="dag_a")
    pipeline_b = await create_pipeline(client, external_dag_id="dag_b")

    ids = []
    for pipeline, severity in [(pipeline_a, "low"), (pipeline_a, "critical"), (pipeline_b, "high")]:
        created = await client.post(
            INCIDENTS_PATH,
            json={**await _incident_payload(pipeline), "severity": severity},
        )
        assert created.status_code == 201
        ids.append(created.json()["id"])

    critical = await client.get(INCIDENTS_PATH, params={"severity": "critical"})
    assert critical.json()["total"] == 1
    assert critical.json()["items"][0]["id"] == ids[1]

    by_pipeline = await client.get(INCIDENTS_PATH, params={"pipeline_id": pipeline_a["id"]})
    assert by_pipeline.json()["total"] == 2

    by_status = await client.get(INCIDENTS_PATH, params={"status": "new"})
    assert by_status.json()["total"] == 3

    page = await client.get(INCIDENTS_PATH, params={"limit": 2, "offset": 1})
    assert page.json()["total"] == 3
    assert page.json()["limit"] == 2
    assert page.json()["offset"] == 1
    assert len(page.json()["items"]) == 2

    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    ranged = await client.get(INCIDENTS_PATH, params={"created_from": past, "created_to": future})
    assert ranged.json()["total"] == 3

    assert (await client.get(INCIDENTS_PATH, params={"status": "invalid"})).status_code == 422
    assert (await client.get(INCIDENTS_PATH, params={"severity": "invalid"})).status_code == 422
    assert (await client.get(INCIDENTS_PATH, params={"limit": 500})).status_code == 422
    assert (await client.get(INCIDENTS_PATH, params={"offset": -1})).status_code == 422


async def test_evidence_attach_list_redaction_and_idempotency(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    incident = (await client.post(INCIDENTS_PATH, json=await _incident_payload(pipeline))).json()
    path = f"{INCIDENTS_PATH}/{incident['id']}/evidence"

    evidence_payload = {
        "evidence_type": "pipeline_logs",
        "evidence_key": "log-token=dedupe-secret",
        "source": "airflow",
        "source_ref": "task-password=source-secret",
        "title": "Failure log",
        "content": "ERROR connection to db failed; password=hunter2",
        "content_ref": "s3://evidence/log.txt?token=content-secret",
        "data": {"token": "s3cr3t", "try": 2},
    }
    first = await client.post(path, json=evidence_payload)
    assert first.status_code == 201, first.text
    item = first.json()
    assert "hunter2" not in item["content"]
    assert "s3cr3t" not in str(item["data"])
    assert "dedupe-secret" not in item["evidence_key"]
    assert "source-secret" not in item["source_ref"]
    assert "content-secret" not in item["content_ref"]

    duplicate = await client.post(path, json=evidence_payload)
    assert duplicate.status_code == 201
    assert duplicate.json()["id"] == item["id"]

    # Identical evidence without an explicit key is also deduplicated by content fingerprint.
    no_key = {k: v for k, v in evidence_payload.items() if k != "evidence_key"}
    again = await client.post(path, json=no_key)
    assert again.json()["id"] == item["id"]

    second = await client.post(
        path,
        json={
            "evidence_type": "schema_snapshot",
            "source": "catalog",
            "title": "Schema snapshot ref",
            "content_ref": "s3://evidence/schema.json",
        },
    )
    assert second.status_code == 201
    assert second.json()["id"] != item["id"]

    listing = await client.get(path)
    assert listing.status_code == 200
    assert [entry["id"] for entry in listing.json()] == [item["id"], second.json()["id"]]

    detail = await client.get(f"{INCIDENTS_PATH}/{incident['id']}")
    assert len(detail.json()["evidence"]) == 2

    bad = await client.post(path, json={"evidence_type": "unknown", "source": "x", "title": "x"})
    assert bad.status_code == 422

    async with SessionLocal() as session:
        logs = (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.action == "evidence.attached",
                    AuditLog.incident_id == UUID(incident["id"]),
                )
            )
        ).scalars()
        assert len(list(logs)) == 2


async def test_evidence_size_bounds(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    incident = (await client.post(INCIDENTS_PATH, json=await _incident_payload(pipeline))).json()
    too_long = await client.post(
        f"{INCIDENTS_PATH}/{incident['id']}/evidence",
        json={
            "evidence_type": "pipeline_logs",
            "source": "airflow",
            "title": "Huge",
            "content": "x" * 20_000,
        },
    )
    assert too_long.status_code == 422

    within_limit = await client.post(
        f"{INCIDENTS_PATH}/{incident['id']}/evidence",
        json={
            "evidence_type": "pipeline_logs",
            "source": "airflow",
            "title": "Bounded",
            "content": "x" * 8_000,
        },
    )
    assert within_limit.status_code == 201
    assert len(within_limit.json()["content"]) <= 8_000


@pytest.mark.parametrize("role", ["member", "viewer"])
async def test_non_admin_roles_are_read_only(client_factory, role: str) -> None:
    from tests.incident_helpers import add_member, login

    owner, other = client_factory(), client_factory()
    body = await register(owner, "owner@example.com", "Acme Data")
    await add_member(body["organization"]["id"], f"{role}@example.com", role)
    await login(other, f"{role}@example.com")
    pipeline = await create_pipeline(owner)
    incident = (await owner.post(INCIDENTS_PATH, json=await _incident_payload(pipeline))).json()

    assert (await other.get(INCIDENTS_PATH)).status_code == 200
    assert (await other.get(f"{INCIDENTS_PATH}/{incident['id']}")).status_code == 200
    denied_create = await other.post(INCIDENTS_PATH, json=await _incident_payload(pipeline))
    assert denied_create.status_code == 403
    denied_patch = await other.patch(f"{INCIDENTS_PATH}/{incident['id']}", json={"title": "x"})
    assert denied_patch.status_code == 403
    assert (
        await other.post(
            f"{INCIDENTS_PATH}/{incident['id']}/status", json={"status": "investigating"}
        )
    ).status_code == 403
    assert (
        await other.post(
            f"{INCIDENTS_PATH}/{incident['id']}/evidence",
            json={"evidence_type": "manual_note", "source": "operator", "title": "note"},
        )
    ).status_code == 403

    async with SessionLocal() as session:
        stored = await session.get(Incident, UUID(incident["id"]))
        assert stored is not None and stored.status == "new"
        evidence = await session.execute(select(EvidenceItem))
        assert evidence.scalars().all() == []
