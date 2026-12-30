"""Regression tests for backend reliability, validation, and security hardening."""

import logging
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import asyncpg
import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.config import Settings, get_settings
from app.db.session import SessionLocal
from app.models import Job, Membership, Organization, User, UserSession
from app.observability.logging import JsonFormatter
from app.observability.metrics import MetricsRegistry, metrics
from app.schemas.incidents import EvidenceCreateRequest
from app.services import auth as auth_service
from app.services import incidents as incident_service
from app.services import jobs as job_service
from app.workers import runner
from app.workers.runner import build_worker
from tests.conftest import BACKEND_DIR, TEST_DATABASE_URL
from tests.incident_helpers import INCIDENTS_PATH, create_pipeline, ingest_failed_run, register

REGISTER_PAYLOAD = {
    "email": "owner@example.com",
    "password": "correct-horse-battery",
    "display_name": "Owner",
    "organization_name": "Acme Data",
}


def _metric_value(rendered: str, name: str, **labels: str) -> float | None:
    label_text = ",".join(f'{key}="{value}"' for key, value in sorted(labels.items()))
    prefix = f"{name}{{{label_text}}} " if label_text else f"{name} "
    for line in rendered.splitlines():
        if line.startswith(prefix):
            return float(line[len(prefix) :])
    return None


def _job_defaults(organization_id: UUID, **overrides: object) -> Job:
    values: dict[str, object] = {
        "organization_id": organization_id,
        "job_type": "probe",
        "status": "queued",
        "attempts": 0,
        "max_attempts": 3,
    }
    values.update(overrides)
    return Job(**values)  # type: ignore[arg-type]


def test_metrics_registry_sanitizes_and_bounds_label_values() -> None:
    registry = MetricsRegistry()
    injected = 'manual\ndatasentinel_injected_total{job_type="fake"} 999'
    registry.incr("datasentinel_probe_total", source=injected)
    rendered = registry.render()
    assert len(rendered.splitlines()) == 1
    assert not any(line.startswith("datasentinel_injected_total") for line in rendered.splitlines())
    assert 'source="manual_datasentinel_injected_total_job_type__fake___999"' in rendered

    with pytest.raises(ValueError, match="Invalid metric name"):
        registry.incr("bad\nname")

    for index in range(2_100):
        registry.incr("datasentinel_cardinality_probe_total", source=f"source-{index}")
    assert len(registry.render().splitlines()) <= 2_000


async def test_incident_source_cannot_inject_metrics_or_cardinality(client: AsyncClient) -> None:
    await register(client, "metrics@example.com", "Metrics Org")
    pipeline = await create_pipeline(client)
    response = await client.post(
        INCIDENTS_PATH,
        json={
            "pipeline_id": pipeline["id"],
            "title": "Metric injection attempt",
            "source": 'airflow\ndatasentinel_injected_total{job_type="fake"} 999',
        },
    )
    assert response.status_code == 201, response.text

    rendered = (await client.get("/metrics")).text
    assert "datasentinel_injected_total" not in rendered
    assert 'source="other"' in rendered


async def test_cross_origin_write_with_origin_or_referer_is_rejected(client: AsyncClient) -> None:
    cross_origin = {"Origin": "https://evil.example.com"}
    response = await client.post(
        "/api/v1/auth/register", json=REGISTER_PAYLOAD, headers=cross_origin
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_rejected"

    response = await client.post(
        "/api/v1/auth/register",
        json=REGISTER_PAYLOAD,
        headers={"Referer": "https://evil.example.com/forms"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_rejected"

    # Same hostname on a different port is cross-origin and must also be rejected.
    response = await client.post(
        "/api/v1/auth/register",
        json=REGISTER_PAYLOAD,
        headers={"Origin": "http://testserver:3000"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_rejected"

    same_origin = await client.post(
        "/api/v1/auth/register",
        json=REGISTER_PAYLOAD,
        headers={"Origin": "http://testserver"},
    )
    assert same_origin.status_code == 201, same_origin.text

    # Safe methods and CLI-style requests without Origin/Referer remain compatible.
    assert (await client.get("/health", headers=cross_origin)).status_code == 200
    client.cookies.clear()
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": REGISTER_PAYLOAD["password"]},
            headers={"Origin": "http://testserver:80"},
        )
    ).status_code == 200


def test_reliability_settings_require_positive_bounded_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invalid = {
        "SESSION_TTL_HOURS": "0",
        "JOB_MAX_ATTEMPTS": "0",
        "JOB_LEASE_SECONDS": "0",
        "JOB_RETRY_BACKOFF_SECONDS": "-1",
        "WORKER_POLL_INTERVAL_SECONDS": "0",
    }
    for key, value in invalid.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        with pytest.raises(ValidationError):
            get_settings()
    finally:
        get_settings.cache_clear()
    monkeypatch.undo()
    get_settings.cache_clear()
    assert Settings(_env_file=None).session_ttl_hours == 24


async def test_job_and_membership_database_constraints() -> None:
    slug = f"constraints-{uuid4().hex[:8]}"
    async with SessionLocal() as session:
        org = Organization(name="Constraint Org", slug=slug)
        session.add(org)
        await session.flush()
        organization_id = org.id

        invalid_rows = [
            _job_defaults(organization_id, status="unknown"),
            _job_defaults(organization_id, attempts=4, max_attempts=3),
            _job_defaults(organization_id, status="running"),
            _job_defaults(
                organization_id,
                status="succeeded",
                locked_by="w",
                locked_at=datetime.now(UTC),
            ),
        ]
        for invalid_row in invalid_rows:
            with pytest.raises(IntegrityError):
                async with session.begin_nested():
                    session.add(invalid_row)
                    await session.flush()

        user = User(
            email=f"member-{uuid4().hex[:8]}@example.com",
            password_hash="unused-hash",
            display_name="Member",
        )
        session.add(user)
        await session.flush()
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    Membership(
                        organization_id=organization_id,
                        user_id=user.id,
                        role="superadmin",
                    )
                )
                await session.flush()

        with pytest.raises(Exception, match="Invalid job max_attempts"):
            await job_service.create_job(
                session, organization_id=organization_id, job_type="probe", max_attempts=0
            )
        with pytest.raises(Exception, match="Invalid job max_attempts"):
            await job_service.create_job(
                session, organization_id=organization_id, job_type="probe", max_attempts=101
            )
        await session.commit()


async def test_evidence_deduplication_with_distinct_explicit_keys(client: AsyncClient) -> None:
    await register(client, "evidence@example.com", "Evidence Org")
    pipeline = await create_pipeline(client)
    run = await ingest_failed_run(client, pipeline["id"], "dedupe-run")
    incident = (
        await client.post(
            INCIDENTS_PATH,
            json={"pipeline_id": pipeline["id"], "pipeline_run_id": run["id"], "title": "Dedupe"},
        )
    ).json()
    org_id = UUID(incident["organization_id"])
    incident_id = UUID(incident["id"])
    payload = {
        "evidence_type": "manual_note",
        "source": "operator",
        "title": "Same content",
        "content": "Identical diagnostic note",
    }
    async with SessionLocal() as session:
        first, created_first = await incident_service.attach_evidence(
            session,
            org_id,
            incident_id,
            EvidenceCreateRequest(**payload, evidence_key="key-a"),
        )
        await session.commit()
        second, created_second = await incident_service.attach_evidence(
            session,
            org_id,
            incident_id,
            EvidenceCreateRequest(**payload, evidence_key="key-b"),
        )
        await session.commit()
        third, created_third = await incident_service.attach_evidence(
            session,
            org_id,
            incident_id,
            EvidenceCreateRequest(**{**payload, "content": "Different note"}, evidence_key="key-c"),
        )
        await session.commit()
    assert created_first is True
    assert created_second is False
    assert second.id == first.id
    assert created_third is True
    assert third.id != first.id


async def test_worker_redacts_credentials_in_stored_error_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret = "supersecret-credential-9876"
    slug = f"redaction-{uuid4().hex[:8]}"
    async with SessionLocal() as session:
        org = Organization(name="Redaction Org", slug=slug)
        session.add(org)
        await session.flush()
        job = await job_service.create_job(session, organization_id=org.id, job_type="secret_probe")
        await session.commit()
        job_id = job.id

    async def broken_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError(f"connection failed with api_key={secret}")

    with caplog.at_level(logging.ERROR, logger="datasentinel.worker"):
        worker = build_worker({"secret_probe": broken_handler})
        assert await worker.process_next() is True

    async with SessionLocal() as session:
        stored = await session.get(Job, job_id)
        assert stored is not None
        assert stored.status == "queued"
        assert stored.last_error is not None
        assert secret not in stored.last_error
        assert "[REDACTED]" in stored.last_error

    failures = [r for r in caplog.records if getattr(r, "event", None) == "job.failed"]
    assert failures
    emitted = "\n".join(JsonFormatter().format(record) for record in failures)
    assert secret not in emitted
    assert "[REDACTED]" in emitted


async def test_worker_records_duration_db_and_redis_failure_metrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slug = f"metrics-{uuid4().hex[:8]}"
    async with SessionLocal() as session:
        org = Organization(name="Metrics Org", slug=slug)
        session.add(org)
        await session.flush()
        await job_service.create_job(session, organization_id=org.id, job_type="duration_probe")
        await session.commit()

    async def noop_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        return None

    worker = build_worker({"duration_probe": noop_handler})
    assert await worker.process_next() is True
    rendered = metrics.render()
    assert (
        _metric_value(
            rendered,
            "datasentinel_job_duration_seconds_total",
            job_type="duration_probe",
            outcome="success",
        )
        is not None
    )

    def broken_redis():  # type: ignore[no-untyped-def]
        raise RuntimeError("redis unavailable")

    before_redis = (
        _metric_value(rendered, "datasentinel_redis_failures_total", component="queue_wakeup")
        or 0.0
    )
    monkeypatch.setattr(runner, "get_redis", broken_redis)
    await worker._wait_for_wakeup(0.05, None)
    after_redis = (
        _metric_value(
            metrics.render(), "datasentinel_redis_failures_total", component="queue_wakeup"
        )
        or 0.0
    )
    assert after_redis == before_redis + 1

    async def broken_claim(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise OperationalError("SELECT 1", {}, Exception("db unavailable"))

    monkeypatch.setattr(job_service, "claim_next_job", broken_claim)
    before_db = (
        _metric_value(metrics.render(), "datasentinel_db_failures_total", component="job_claim")
        or 0.0
    )
    assert await worker.process_next() is False
    after_db = (
        _metric_value(metrics.render(), "datasentinel_db_failures_total", component="job_claim")
        or 0.0
    )
    assert after_db == before_db + 1


async def test_login_prunes_expired_sessions_without_touching_active_sessions(
    client: AsyncClient,
) -> None:
    await register(client, "prune@example.com", "Prune Org")
    client.cookies.clear()
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "prune@example.com", "password": REGISTER_PAYLOAD["password"]},
        )
    ).status_code == 200

    async with SessionLocal() as session:
        rows = (await session.execute(select(UserSession))).scalars().all()
        assert len(rows) == 2
        rows[0].expires_at = datetime.now(UTC) - timedelta(minutes=5)
        await session.commit()
        expired_id = rows[0].id
        active_id = rows[1].id

    before = _metric_value(metrics.render(), "datasentinel_sessions_pruned_total") or 0.0
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "prune@example.com", "password": REGISTER_PAYLOAD["password"]},
        )
    ).status_code == 200
    after = _metric_value(metrics.render(), "datasentinel_sessions_pruned_total") or 0.0
    assert after >= before + 1

    async with SessionLocal() as session:
        remaining = (await session.execute(select(UserSession.id))).scalars().all()
        assert expired_id not in remaining
        assert active_id in remaining


async def test_login_survives_session_prune_db_error(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await register(client, "prune-error@example.com", "Prune Error Org")
    client.cookies.clear()

    def broken_delete(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        raise OperationalError("DELETE FROM sessions", {}, Exception("db unavailable"))

    monkeypatch.setattr(auth_service, "delete", broken_delete)
    before = (
        _metric_value(metrics.render(), "datasentinel_db_failures_total", component="session_prune")
        or 0.0
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "prune-error@example.com", "password": REGISTER_PAYLOAD["password"]},
    )
    assert response.status_code == 200, response.text
    assert client.cookies.get("ds_session")
    after = (
        _metric_value(metrics.render(), "datasentinel_db_failures_total", component="session_prune")
        or 0.0
    )
    assert after == before + 1


async def test_migration_normalizes_legacy_running_job_without_lock() -> None:
    parsed = urlparse(TEST_DATABASE_URL)
    admin_dsn = str(urlunparse(parsed._replace(path="/postgres"))).replace(
        "postgresql+asyncpg://", "postgresql://", 1
    )
    legacy_db = "datasentinel_legacy_job_locks_test"
    admin_conn = await asyncpg.connect(admin_dsn)
    try:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{legacy_db}" WITH (FORCE)')
        await admin_conn.execute(f'CREATE DATABASE "{legacy_db}"')
        legacy_url = str(urlunparse(parsed._replace(path=f"/{legacy_db}")))
        env = {**os.environ, "DATABASE_URL": legacy_url}
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "e9f0a1b2c3d4"],
            cwd=BACKEND_DIR,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        legacy_dsn = legacy_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        legacy_conn = await asyncpg.connect(legacy_dsn)
        try:
            org_id = uuid4()
            job_id = uuid4()
            await legacy_conn.execute(
                "INSERT INTO organizations (id, name, slug, created_at, updated_at) "
                "VALUES ($1, 'Legacy Org', 'legacy-job-locks', now(), now())",
                org_id,
            )
            await legacy_conn.execute(
                "INSERT INTO jobs (id, organization_id, job_type, status, attempts, max_attempts, "
                "locked_by, locked_at, run_after, created_at, updated_at, payload) "
                "VALUES ($1, $2, 'legacy', 'running', 1, 3, NULL, NULL, now(), now(), now(), '{}')",
                job_id,
                org_id,
            )
        finally:
            await legacy_conn.close()

        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        final_conn = await asyncpg.connect(legacy_dsn)
        try:
            row = await final_conn.fetchrow(
                "SELECT status, locked_by, locked_at FROM jobs WHERE id = $1", job_id
            )
            assert row is not None
            assert row["status"] == "running"
            assert row["locked_by"] == "recovered:migration"
            assert row["locked_at"] is not None
        finally:
            await final_conn.close()
    finally:
        await admin_conn.execute(f'DROP DATABASE IF EXISTS "{legacy_db}" WITH (FORCE)')
        await admin_conn.close()
