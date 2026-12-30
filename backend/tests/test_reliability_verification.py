"""Focused verification tests for metrics semantics, CSRF, leases, and concurrency."""

import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, update
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.db.session import SessionLocal
from app.errors import PermanentJobError
from app.main import app
from app.models import Job, Organization
from app.observability.metrics import MetricsRegistry, _safe_label_value, metrics
from app.services import jobs as job_service
from app.workers.runner import build_worker
from tests.incident_helpers import INCIDENTS_PATH, create_pipeline, register
from tests.test_backend_hardening import _metric_value

REGISTER_PAYLOAD = {
    "email": "owner@example.com",
    "password": "correct-horse-battery",
    "display_name": "Owner",
    "organization_name": "Acme Data",
}

_METRIC_LINE = re.compile(
    r"^[A-Za-z_:][A-Za-z0-9_:]*(\{[A-Za-z_][A-Za-z0-9_]*=\"[^\"\n]*\""
    r"(,[A-Za-z_][A-Za-z0-9_]*=\"[^\"\n]*\")*\})? [0-9.eE+-]+$"
)


async def _create_org_and_job(
    job_type: str, *, max_attempts: int = 3, payload: dict | None = None
) -> tuple[UUID, UUID]:
    async with SessionLocal() as session:
        org = Organization(name="Reliability Org", slug=f"rel-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        job = await job_service.create_job(
            session,
            organization_id=org.id,
            job_type=job_type,
            max_attempts=max_attempts,
            payload=payload,
        )
        await session.commit()
        return org.id, job.id


async def _load_job(job_id: UUID) -> Job:
    async with SessionLocal() as session:
        job = await session.get(Job, job_id)
        assert job is not None
        return job


def _assert_valid_metric_output(rendered: str) -> None:
    for line in rendered.splitlines():
        assert _METRIC_LINE.match(line), f"Invalid Prometheus line: {line!r}"


def _delta(rendered_before: str, rendered_after: str, name: str, **labels: str) -> float:
    return (_metric_value(rendered_after, name, **labels) or 0.0) - (
        _metric_value(rendered_before, name, **labels) or 0.0
    )


# --- Task A: job duration semantics -------------------------------------------------


async def test_job_duration_metrics_track_elapsed_seconds_and_completion_counts() -> None:
    org_id, ok_id = await _create_org_and_job("duration_ok_probe")
    _, failed_id = await _create_org_and_job("duration_fail_probe", max_attempts=1)

    async def slow_ok(_session, _job) -> None:  # type: ignore[no-untyped-def]
        await asyncio.sleep(0.07)

    async def slow_fail(_session, _job) -> None:  # type: ignore[no-untyped-def]
        await asyncio.sleep(0.07)
        raise RuntimeError("expected failure")

    before = metrics.render()
    worker = build_worker({"duration_ok_probe": slow_ok, "duration_fail_probe": slow_fail})
    assert await worker.process_next() is True
    assert await worker.process_next() is True
    after = metrics.render()

    _assert_valid_metric_output(after)
    for job_type, outcome in [
        ("duration_ok_probe", "success"),
        ("duration_fail_probe", "failed"),
    ]:
        assert (
            _delta(
                before,
                after,
                "datasentinel_jobs_processed_total",
                job_type=job_type,
                outcome=outcome,
            )
            == 1.0
        )
        elapsed = _delta(
            before,
            after,
            "datasentinel_job_duration_seconds_total",
            job_type=job_type,
            outcome=outcome,
        )
        assert 0.06 <= elapsed < 1.5, f"Expected elapsed seconds, got {elapsed} for {job_type}"
        assert str(org_id) not in after
        assert str(ok_id) not in after
        assert str(failed_id) not in after


async def test_metric_recording_failure_does_not_interrupt_job_processing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _, job_id = await _create_org_and_job("metrics_failsafe_probe", max_attempts=1)

    async def ok_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        return None

    def broken_incr(*_args, **_kwargs) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError("metrics sink unavailable")

    monkeypatch.setattr(metrics, "incr", broken_incr)
    worker = build_worker({"metrics_failsafe_probe": ok_handler})
    with caplog.at_level(logging.WARNING, logger="datasentinel.worker"):
        assert await worker.process_next() is True
    assert (await _load_job(job_id)).status == "succeeded"
    assert any(getattr(r, "event", None) == "metrics.record_failed" for r in caplog.records)


async def test_exception_paths_record_bounded_outcomes() -> None:
    org_id, no_handler_id = await _create_org_and_job("no_handler_probe", max_attempts=1)
    _, permanent_id = await _create_org_and_job("permanent_probe", max_attempts=3)
    _, missing_id = await _create_org_and_job("missing_probe", max_attempts=3)
    high_cardinality_type = f"probe-{uuid4()}-{'x' * 80}"
    _, high_cardinality_id = await _create_org_and_job(high_cardinality_type, max_attempts=1)

    async def permanent_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        raise PermanentJobError("bad payload", code="invalid_payload")

    async def delete_self_handler(session, job: Job) -> None:  # type: ignore[no-untyped-def]
        await session.execute(delete(Job).where(Job.id == job.id))
        await session.commit()

    async def ok_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        return None

    worker = build_worker(
        {
            "permanent_probe": permanent_handler,
            "missing_probe": delete_self_handler,
            high_cardinality_type: ok_handler,
        }
    )
    before = metrics.render()
    for _ in range(4):
        assert await worker.process_next() is True
    after = metrics.render()

    _assert_valid_metric_output(after)
    for outcome, job_type in [
        ("no_handler", "no_handler_probe"),
        ("permanent_failure", "permanent_probe"),
        ("missing", "missing_probe"),
        ("success", high_cardinality_type),
    ]:
        safe_type = _safe_label_value(job_type)
        assert len(safe_type) <= 64
        assert (
            _delta(
                before,
                after,
                "datasentinel_jobs_processed_total",
                job_type=safe_type,
                outcome=outcome,
            )
            == 1.0
        )
        assert (
            _delta(
                before,
                after,
                "datasentinel_job_duration_seconds_total",
                job_type=safe_type,
                outcome=outcome,
            )
            >= 0.0
        )

    assert (await _load_job(no_handler_id)).status == "failed"
    assert (await _load_job(permanent_id)).status == "failed"
    assert (await _load_job(high_cardinality_id)).status == "succeeded"
    assert str(org_id) not in after
    assert str(high_cardinality_id) not in after
    assert high_cardinality_type not in after  # truncated by the registry's 64-char cap
    assert len([line for line in after.splitlines() if 'job_type="probe-' in line]) > 0


# --- Task B: CSRF and same-origin protection ----------------------------------------


async def test_cookie_authenticated_cross_port_write_is_rejected(client: AsyncClient) -> None:
    await register(client, "csrf-cookie@example.com", "CSRF Org")
    assert client.cookies.get("ds_session")
    pipeline = await create_pipeline(client)

    rejected = await client.post(
        INCIDENTS_PATH,
        json={"pipeline_id": pipeline["id"], "title": "Cross-port write"},
        headers={"Origin": "http://testserver:3000"},
    )
    assert rejected.status_code == 403
    assert rejected.json()["error"]["code"] == "csrf_rejected"

    accepted = await client.post(
        INCIDENTS_PATH,
        json={"pipeline_id": pipeline["id"], "title": "Same-origin write"},
        headers={"Origin": "http://testserver"},
    )
    assert accepted.status_code == 201, accepted.text


@pytest.mark.parametrize(
    "header_name,value",
    [
        ("origin", "http://[invalid"),
        ("origin", "null"),
        ("origin", ""),
        ("origin", "ftp://testserver"),
        ("origin", "http://testserver:99999"),
        ("origin", "http://testserver:not-a-port"),
        ("referer", "http://[invalid"),
        ("referer", "not-a-url"),
    ],
)
async def test_malformed_origin_or_referer_is_rejected_cleanly(
    client: AsyncClient, header_name: str, value: str
) -> None:
    response = await client.post(
        "/api/v1/auth/register", json=REGISTER_PAYLOAD, headers={header_name: value}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_rejected"


async def test_referer_fallback_and_safe_methods(client: AsyncClient) -> None:
    same_origin_referer = await client.post(
        "/api/v1/auth/register",
        json=REGISTER_PAYLOAD,
        headers={"Referer": "http://testserver/forms?next=/"},
    )
    assert same_origin_referer.status_code == 201, same_origin_referer.text
    client.cookies.clear()

    cross_origin_referer = await client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": REGISTER_PAYLOAD["password"]},
        headers={"Referer": "https://evil.example.com/forms"},
    )
    assert cross_origin_referer.status_code == 403
    assert cross_origin_referer.json()["error"]["code"] == "csrf_rejected"

    cross_origin = {"Origin": "https://evil.example.com"}
    for method in ("GET", "HEAD", "OPTIONS"):
        # 405 for HEAD/OPTIONS is the app's method policy, not csrf_rejected.
        response = await client.request(method, "/health", headers=cross_origin)
        assert response.status_code != 403
    assert (await client.get("/health", headers=cross_origin)).json() == {"status": "ok"}


async def test_reverse_proxy_default_ports_and_forwarded_headers() -> None:
    def payload(email: str) -> dict[str, str]:
        return {**REGISTER_PAYLOAD, "email": email}

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://example.com"
    ) as client:
        # Explicit default TLS port in Host must match Origin with implicit :443.
        default_port = await client.post(
            "/api/v1/auth/register",
            json=payload("default-port@example.com"),
            headers={"Host": "example.com:443", "Origin": "https://example.com"},
        )
        assert default_port.status_code == 201, default_port.text

        # A different effective port is still rejected.
        cross_port = await client.post(
            "/api/v1/auth/register",
            json=payload("cross-port@example.com"),
            headers={"Host": "example.com:8443", "Origin": "https://example.com:9443"},
        )
        assert cross_port.status_code == 403
        assert cross_port.json()["error"]["code"] == "csrf_rejected"

        # Forwarded headers are ignored in both directions.
        harmless_forwarded = await client.post(
            "/api/v1/auth/register",
            json=payload("harmless-forward@example.com"),
            headers={
                "Host": "example.com",
                "Origin": "https://example.com",
                "X-Forwarded-Host": "evil.example.com",
            },
        )
        assert harmless_forwarded.status_code == 201, harmless_forwarded.text

        spoofed_forwarded = await client.post(
            "/api/v1/auth/register",
            json=payload("spoofed-forward@example.com"),
            headers={
                "Host": "evil.example.com",
                "Origin": "https://example.com",
                "X-Forwarded-Host": "example.com",
            },
        )
        assert spoofed_forwarded.status_code == 403
        assert spoofed_forwarded.json()["error"]["code"] == "csrf_rejected"

        # Documented proxy assumption: a pass-through Host header lets an attacker
        # supply a matching Host/Origin pair, so the proxy must overwrite Host.
        pass_through_host = await client.post(
            "/api/v1/auth/register",
            json=payload("pass-through@example.com"),
            headers={"Host": "evil.example.com", "Origin": "https://evil.example.com"},
        )
        assert pass_through_host.status_code == 201  # passed the origin check


# --- Task C: leases, heartbeats, fencing, concurrent claiming ------------------------


async def test_two_workers_racing_for_one_job_claim_exactly_once() -> None:
    _, job_id = await _create_org_and_job("single_race_probe", max_attempts=3)

    async def claim(worker_id: str) -> Job | None:
        async with SessionLocal() as session:
            return await job_service.claim_next_job(session, worker_id)

    results = await asyncio.gather(claim("racer-a"), claim("racer-b"))
    claims = [result for result in results if result is not None]
    assert len(claims) == 1
    owner = claims[0]
    assert owner.id == job_id
    assert owner.attempts == 1

    stored = await _load_job(job_id)
    assert stored.status == "running"
    assert stored.locked_by == owner.locked_by

    # The losing worker cannot complete the job with a stale handle.
    loser_id = "racer-b" if owner.locked_by == "racer-a" else "racer-a"
    async with SessionLocal() as session:
        stored = await session.get(Job, job_id)
        assert stored is not None
        assert await job_service.complete_job(session, stored, worker_id=loser_id) is False
    assert (await _load_job(job_id)).locked_by == owner.locked_by


async def test_stale_worker_cannot_overwrite_newer_owner_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "job_lease_seconds", 60)
    _, job_id = await _create_org_and_job("stale_owner_probe", max_attempts=3)

    started = asyncio.Event()
    takeover_done = asyncio.Event()

    async def waiting_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        started.set()
        await takeover_done.wait()

    async def waiting_failing_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        started.set()
        await takeover_done.wait()
        raise RuntimeError("stale worker failure")

    async def b_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        return None

    async def takeover_by_worker_b() -> None:
        await started.wait()
        async with SessionLocal() as session:
            await session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(locked_at=datetime.now(UTC) - timedelta(seconds=120))
            )
            await session.commit()

        worker_b = build_worker({"stale_owner_probe": b_handler}, worker_id="worker-b")
        assert await worker_b.process_next() is True
        takeover_done.set()

    for worker_a_handler in (waiting_handler, waiting_failing_handler):
        started.clear()
        takeover_done.clear()
        worker_a = build_worker({"stale_owner_probe": worker_a_handler}, worker_id="worker-a")
        task_a = asyncio.create_task(worker_a.process_next())
        task_b = asyncio.create_task(takeover_by_worker_b())
        await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=5)

        stored = await _load_job(job_id)
        assert stored.status == "succeeded", "Stale worker overwrote newer owner's result"
        assert stored.attempts == 2
        assert stored.locked_by is None
        assert stored.last_error is None

        # Reset to a fresh queued job for the next iteration.
        async with SessionLocal() as session:
            job = await session.get(Job, job_id)
            assert job is not None
            job.status = "queued"
            job.attempts = 0
            job.locked_by = None
            job.locked_at = None
            job.last_error = None
            await session.commit()


async def test_heartbeat_extends_lease_and_detects_lost_ownership(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, job_id = await _create_org_and_job("heartbeat_probe", max_attempts=3)
    stale = datetime.now(UTC) - timedelta(seconds=120)
    async with SessionLocal() as session:
        async with session.begin():
            await session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(status="running", locked_by="worker-a", locked_at=stale)
            )

    worker_a = build_worker({}, worker_id="worker-a")
    done = asyncio.Event()
    heartbeat = asyncio.create_task(worker_a._heartbeat(job_id, "heartbeat_probe", 0.05, done))
    await asyncio.sleep(0.15)
    done.set()
    await heartbeat

    stored = await _load_job(job_id)
    assert stored.locked_by == "worker-a"
    assert stored.locked_at is not None
    assert stored.locked_at > datetime.now(UTC) - timedelta(seconds=10)

    # Force takeover by worker B after backdating the lease.
    async with SessionLocal() as session:
        await session.execute(update(Job).where(Job.id == job_id).values(locked_at=stale))
        await session.commit()
    async with SessionLocal() as session:
        taken_over = await job_service.claim_next_job(session, "worker-b", lease_seconds=60)
        assert taken_over is not None
        assert taken_over.locked_by == "worker-b"

    before = (
        _metric_value(
            metrics.render(), "datasentinel_job_lease_lost_total", job_type="heartbeat_probe"
        )
        or 0.0
    )
    done = asyncio.Event()
    with caplog.at_level(logging.WARNING, logger="datasentinel.worker"):
        await asyncio.wait_for(
            worker_a._heartbeat(job_id, "heartbeat_probe", 0.05, done), timeout=2
        )
    after = (
        _metric_value(
            metrics.render(), "datasentinel_job_lease_lost_total", job_type="heartbeat_probe"
        )
        or 0.0
    )
    assert after == before + 1
    assert any(getattr(r, "event", None) == "job.heartbeat_ownership_lost" for r in caplog.records)
    assert (await _load_job(job_id)).locked_by == "worker-b"


async def test_transient_db_errors_on_completion_or_failure_leave_job_recoverable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, ok_id = await _create_org_and_job("complete_db_error_probe", max_attempts=3)
    _, fail_id = await _create_org_and_job("fail_db_error_probe", max_attempts=3)

    async def ok_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        return None

    async def broken_handler(_session, _job) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError("handler failed")

    worker = build_worker(
        {"complete_db_error_probe": ok_handler, "fail_db_error_probe": broken_handler}
    )

    def db_down(*_args, **_kwargs) -> None:  # type: ignore[no-untyped-def]
        raise OperationalError("UPDATE jobs", {}, Exception("db unavailable"))

    monkeypatch.setattr(job_service, "complete_job", db_down)
    monkeypatch.setattr(job_service, "fail_job", db_down)
    before_complete = (
        _metric_value(metrics.render(), "datasentinel_db_failures_total", component="job_complete")
        or 0.0
    )
    before_fail = (
        _metric_value(metrics.render(), "datasentinel_db_failures_total", component="job_fail")
        or 0.0
    )
    assert await worker.process_next() is True
    assert await worker.process_next() is True
    after = metrics.render()
    assert (
        _metric_value(after, "datasentinel_db_failures_total", component="job_complete")
        == before_complete + 1
    )
    assert (
        _metric_value(after, "datasentinel_db_failures_total", component="job_fail")
        == before_fail + 1
    )
    for job_id in (ok_id, fail_id):
        assert (await _load_job(job_id)).status == "running"

    monkeypatch.undo()
    for job_id in (ok_id, fail_id):
        async with SessionLocal() as session:
            await session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(locked_at=datetime.now(UTC) - timedelta(seconds=120))
            )
            await session.commit()
        async with SessionLocal() as session:
            recovered = await job_service.claim_next_job(
                session, "recovery-worker", lease_seconds=60
            )
            assert recovered is not None
            assert recovered.id == job_id
            assert await job_service.complete_job(session, recovered, worker_id="recovery-worker")
        assert (await _load_job(job_id)).status == "succeeded"


# --- Task E: metrics concurrency -----------------------------------------------------


def test_metrics_registry_concurrent_updates_are_safe_and_bounded() -> None:
    registry = MetricsRegistry()
    injected = 'manual\ndatasentinel_injected_total{job_type="fake"} 999'

    def run_updates(thread_index: int) -> None:
        for seq in range(150):
            registry.incr("datasentinel_concurrent_shared_total")
            registry.incr(
                "datasentinel_concurrent_series_total",
                shard=str(thread_index),
                seq=str(seq),
            )
            registry.incr("datasentinel_concurrent_sanitized_total", source=injected)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(run_updates, index) for index in range(8)]
        for future in futures:
            future.result()

    rendered = registry.render()
    _assert_valid_metric_output(rendered)
    assert len(rendered.splitlines()) <= 2_000
    assert _metric_value(rendered, "datasentinel_concurrent_shared_total") == 8 * 150
    assert (
        _metric_value(
            rendered,
            "datasentinel_concurrent_sanitized_total",
            source=_safe_label_value(injected),
        )
        == 8 * 150
    )
    assert not any(line.startswith("datasentinel_injected_total") for line in rendered.splitlines())
    sanitized_lines = [
        line
        for line in rendered.splitlines()
        if line.startswith("datasentinel_concurrent_sanitized_total")
    ]
    assert len(sanitized_lines) == 1
