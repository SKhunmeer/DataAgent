from datetime import UTC, datetime
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.errors import InvalidTransitionError
from app.models import AuditLog, Incident
from app.models.incident import INCIDENT_STATUSES, EvidenceItem
from app.schemas.incidents import EvidenceCreateRequest, IncidentCreateRequest
from app.services import incidents as incident_service
from tests.incident_helpers import create_pipeline, ingest_failed_run, register


async def test_lifecycle_policy_covers_all_statuses() -> None:
    assert set(incident_service.ALLOWED_TRANSITIONS) == set(INCIDENT_STATUSES)
    assert incident_service.ALLOWED_TRANSITIONS["closed"] == frozenset()
    assert incident_service.ALLOWED_TRANSITIONS["new"] == frozenset(
        {"investigating", "needs_info", "closed"}
    )
    for source, targets in incident_service.ALLOWED_TRANSITIONS.items():
        assert targets <= set(INCIDENT_STATUSES)
        assert source not in targets
    with pytest.raises(InvalidTransitionError):
        incident_service.validate_transition("new", "unknown_status")


async def test_database_deduplication_constraints(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"])
    org_id = (
        await client.get("/api/v1/auth/me")
    ).json()["organization"]["id"]
    failed_task = next(t for t in run["task_runs"] if t["status"] == "failed")

    def make_incident(task_id: str | None) -> Incident:
        return Incident(
            organization_id=UUID(org_id),
            pipeline_id=UUID(pipeline["id"]),
            pipeline_run_id=UUID(run["id"]),
            failed_task_run_id=UUID(task_id) if task_id else None,
            title="constraint check",
            source="test",
            status="new",
            severity="medium",
            opened_at=datetime.now(UTC),
        )

    # One run-level incident and distinct per-task incidents are allowed together,
    # but duplicates in each scope are rejected by partial unique indexes.
    async with SessionLocal() as session:
        session.add(make_incident(None))
        session.add(make_incident(failed_task["id"]))
        await session.commit()

    async with SessionLocal() as session:
        session.add(make_incident(None))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    async with SessionLocal() as session:
        session.add(make_incident(failed_task["id"]))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_database_check_constraints_and_foreign_keys(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    org_id = (await client.get("/api/v1/auth/me")).json()["organization"]["id"]

    bad_severity = Incident(
        organization_id=UUID(org_id),
        pipeline_id=UUID(pipeline["id"]),
        title="bad severity",
        source="test",
        severity="urgent",
        opened_at=datetime.now(UTC),
    )
    async with SessionLocal() as session:
        session.add(bad_severity)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

    bad_pipeline = Incident(
        organization_id=UUID(org_id),
        pipeline_id=UUID(int=99999),
        title="bad pipeline",
        source="test",
        opened_at=datetime.now(UTC),
    )
    async with SessionLocal() as session:
        session.add(bad_pipeline)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_service_evidence_dedupe_and_size_bounds(client: AsyncClient) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    created = await client.post(
        "/api/v1/incidents",
        json={"pipeline_id": pipeline["id"], "title": "Service evidence"},
    )
    incident_id = UUID(created.json()["id"])
    org_id = UUID((await client.get("/api/v1/auth/me")).json()["organization"]["id"])

    # Bypass the API length limit to verify the service defensively truncates oversized content.
    request = EvidenceCreateRequest.model_construct(
        evidence_type="error_message",
        evidence_key="err-1",
        source="worker",
        title="Error",
        content="secret_token = abc123 " + "a" * 20_000,
        data={"nested": {"api_key": "hidden", "ok": "value"}},
        source_ref=None,
        content_ref=None,
        collected_at=None,
    )
    async with SessionLocal() as session:
        first, created_first = await incident_service.attach_evidence(
            session, org_id, incident_id, request
        )
        second, created_second = await incident_service.attach_evidence(
            session, org_id, incident_id, request
        )
        assert created_first is True
        assert created_second is False
        assert first.id == second.id
        assert "abc123" not in (first.content or "")
        assert "[truncated]" in (first.content or "")
        assert first.data["nested"]["api_key"] == "[REDACTED]"
        assert first.data["nested"]["ok"] == "value"

    async with SessionLocal() as session:
        items = (
            await session.execute(
                select(EvidenceItem).where(EvidenceItem.incident_id == incident_id)
            )
        ).scalars()
        assert len(list(items)) == 1


async def test_service_create_audit_is_transactional_on_conflict(
    client: AsyncClient,
) -> None:
    await register(client, "owner@example.com", "Acme Data")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"])
    org_id = UUID((await client.get("/api/v1/auth/me")).json()["organization"]["id"])

    payload = IncidentCreateRequest(
        pipeline_id=UUID(pipeline["id"]),
        pipeline_run_id=UUID(run["id"]),
        title="Duplicated event",
    )
    async with SessionLocal() as session:
        first, created = await incident_service.create_incident(
            session, org_id, payload, source="pipeline_failure_event"
        )
        assert created is True
    async with SessionLocal() as session:
        duplicate, created = await incident_service.create_incident(
            session, org_id, payload, source="pipeline_failure_event"
        )
        assert created is False
        assert duplicate.id == first.id

    async with SessionLocal() as session:
        logs = (
            await session.execute(
                select(AuditLog).where(AuditLog.incident_id == first.id)
            )
        ).scalars()
        assert len(list(logs)) == 1


async def test_legacy_status_migration_maps_open_and_dismissed() -> None:
    """Verify migration upgrades an existing development database with WIP status values."""
    import os
    import subprocess
    import sys
    from urllib.parse import urlparse, urlunparse

    import asyncpg

    from tests.conftest import BACKEND_DIR, TEST_DATABASE_URL

    parsed = urlparse(TEST_DATABASE_URL)
    admin = str(urlunparse(parsed._replace(path="/postgres"))).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    admin_conn = await asyncpg.connect(admin)
    legacy_db = "datasentinel_legacy_incident_test"
    try:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{legacy_db}" WITH (FORCE)')
        await admin_conn.execute(f'CREATE DATABASE "{legacy_db}"')
        legacy_url = str(urlunparse(parsed._replace(path=f"/{legacy_db}")))
        env = {**os.environ, "DATABASE_URL": legacy_url}
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "7c1a2b3d4e5f"],
            cwd=BACKEND_DIR,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        dsn = legacy_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        conn = await asyncpg.connect(dsn)
        try:
            # Simulate a pre-existing WIP dev database whose status check had not been tightened.
            await conn.execute("ALTER TABLE incidents DROP CONSTRAINT ck_incidents_status_allowed")
            org_id = await conn.fetchval(
                "INSERT INTO organizations (id, name, slug, created_at, updated_at) "
                "VALUES (gen_random_uuid(), 'Legacy', 'legacy', now(), now()) RETURNING id"
            )
            pipeline_id = await conn.fetchval(
                "INSERT INTO pipelines (id, organization_id, name, external_dag_id, "
                "external_connection_ref, created_at, updated_at) "
                "VALUES (gen_random_uuid(), $1, 'Legacy DAG', 'legacy_dag', 'conn', "
                "now(), now()) RETURNING id",
                org_id,
            )
            await conn.execute(
                "INSERT INTO incidents (id, organization_id, pipeline_id, title, source, status, "
                "opened_at, created_at, updated_at) VALUES "
                "(gen_random_uuid(), $1, $2, 'Open legacy', 'legacy', 'open', now(), now(), now()),"
                "(gen_random_uuid(), $1, $2, 'Dismissed legacy', 'legacy', 'dismissed', "
                "now(), now(), now())",
                org_id,
                pipeline_id,
            )
        finally:
            await conn.close()

        upgraded = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
        )
        assert upgraded.returncode == 0, upgraded.stderr
        conn = await asyncpg.connect(dsn)
        try:
            rows = await conn.fetch("SELECT title, status, closed_at FROM incidents ORDER BY title")
            by_title = {row["title"]: row for row in rows}
            assert by_title["Dismissed legacy"]["status"] == "closed"
            assert by_title["Dismissed legacy"]["closed_at"] is not None
            assert by_title["Open legacy"]["status"] == "new"
            default = await conn.fetchval(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name = 'incidents' AND column_name = 'status'"
            )
            assert "'new'" in default
        finally:
            await conn.close()
    finally:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{legacy_db}" WITH (FORCE)')
        await admin_conn.close()


async def test_fresh_migration_downgrade_and_upgrade() -> None:
    import os
    import subprocess
    import sys
    from urllib.parse import urlparse, urlunparse

    import asyncpg

    from tests.conftest import BACKEND_DIR, TEST_DATABASE_URL

    parsed = urlparse(TEST_DATABASE_URL)
    admin = str(urlunparse(parsed._replace(path="/postgres"))).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    admin_conn = await asyncpg.connect(admin)
    db_name = "datasentinel_migration_cycle_test"
    try:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        await admin_conn.execute(f'CREATE DATABASE "{db_name}"')
        url = str(urlunparse(parsed._replace(path=f"/{db_name}")))
        env = {**os.environ, "DATABASE_URL": url}
        up = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
        )
        assert up.returncode == 0, up.stderr
        down = subprocess.run(
            [sys.executable, "-m", "alembic", "downgrade", "7c1a2b3d4e5f"],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
        )
        assert down.returncode == 0, down.stderr
        up_again = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
        )
        assert up_again.returncode == 0, up_again.stderr
    finally:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        await admin_conn.close()
