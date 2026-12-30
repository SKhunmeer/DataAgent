from collections.abc import Callable
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import Membership, User
from app.models.pipeline import TaskRun
from app.services.auth import hash_password

PIPELINES_PATH = "/api/v1/pipelines"

DAG_PAYLOAD = {
    "name": "Orders daily",
    "external_dag_id": "orders_daily",
    "external_connection_ref": "airflow_default",
    "metadata": {"team": "data"},
    "tasks": [
        {"external_task_id": "load", "depends_on_task_ids": ["transform"]},
        {"external_task_id": "extract", "task_type": "bash"},
        {"external_task_id": "transform", "depends_on_task_ids": ["extract"]},
    ],
}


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


async def _create_pipeline(client: AsyncClient, **overrides: object) -> dict:
    response = await client.post(PIPELINES_PATH, json={**DAG_PAYLOAD, **overrides})
    assert response.status_code == 201, response.text
    return response.json()


async def _add_viewer(organization_id: str, email: str) -> None:
    async with SessionLocal() as session:
        user = User(
            email=email,
            password_hash=hash_password("correct-horse-battery"),
            display_name="Viewer",
        )
        session.add(user)
        await session.flush()
        session.add(
            Membership(organization_id=UUID(organization_id), user_id=user.id, role="viewer")
        )
        await session.commit()


async def test_pipeline_routes_require_authentication(client: AsyncClient) -> None:
    assert (await client.get(PIPELINES_PATH)).status_code == 401
    assert (await client.post(PIPELINES_PATH, json=DAG_PAYLOAD)).status_code == 401


async def test_register_pipeline_validates_graph_and_returns_order(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    body = await _create_pipeline(client)
    assert body["name"] == "Orders daily"
    assert body["metadata"] == {"team": "data"}
    assert body["task_order"] == ["extract", "transform", "load"]
    assert {task["external_task_id"] for task in body["tasks"]} == {
        "extract",
        "transform",
        "load",
    }

    detail = await client.get(f"{PIPELINES_PATH}/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["task_order"] == ["extract", "transform", "load"]

    listing = await client.get(PIPELINES_PATH)
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [body["id"]]


@pytest.mark.parametrize(
    ("tasks", "code"),
    [
        (
            [
                {"external_task_id": "a", "depends_on_task_ids": ["b"]},
                {"external_task_id": "b", "depends_on_task_ids": ["a"]},
            ],
            "dependency_cycle",
        ),
        (
            [{"external_task_id": "a", "depends_on_task_ids": ["ghost"]}],
            "invalid_dependency",
        ),
        (
            [{"external_task_id": "a"}, {"external_task_id": "a"}],
            "duplicate_task_id",
        ),
    ],
)
async def test_register_pipeline_rejects_invalid_task_graph(
    client: AsyncClient, tasks: list[dict], code: str
) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    response = await client.post(PIPELINES_PATH, json={**DAG_PAYLOAD, "tasks": tasks})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


async def test_register_pipeline_rejects_duplicate_dag_id(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    await _create_pipeline(client)
    response = await client.post(PIPELINES_PATH, json=DAG_PAYLOAD)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "pipeline_exists"


async def test_pipeline_tenant_isolation(client_factory: Callable[[], AsyncClient]) -> None:
    async with client_factory() as client_a, client_factory() as client_b:
        await _register(client_a, "a@example.com", "Org A")
        await _register(client_b, "b@example.com", "Org B")
        pipeline = await _create_pipeline(client_a)

        own = await client_a.get(f"{PIPELINES_PATH}/{pipeline['id']}")
        assert own.status_code == 200

        cross = await client_b.get(f"{PIPELINES_PATH}/{pipeline['id']}")
        assert cross.status_code == 404
        assert cross.json()["error"]["code"] == "resource_not_found"

        cross_run = await client_b.post(
            f"{PIPELINES_PATH}/{pipeline['id']}/runs",
            json={"external_run_id": "r1", "status": "failed"},
        )
        assert cross_run.status_code == 404

        listing = await client_b.get(PIPELINES_PATH)
        assert listing.json() == []


async def test_viewer_cannot_register_pipeline_or_ingest_run(
    client_factory: Callable[[], AsyncClient],
) -> None:
    async with client_factory() as owner, client_factory() as viewer:
        body = await _register(owner, "owner@example.com", "Acme Data")
        await _add_viewer(body["organization"]["id"], "viewer@example.com")
        login = await viewer.post(
            "/api/v1/auth/login",
            json={"email": "viewer@example.com", "password": "correct-horse-battery"},
        )
        assert login.status_code == 200

        denied_create = await viewer.post(PIPELINES_PATH, json=DAG_PAYLOAD)
        assert denied_create.status_code == 403
        assert denied_create.json()["error"]["code"] == "insufficient_role"

        pipeline = await _create_pipeline(owner)
        assert (await viewer.get(f"{PIPELINES_PATH}/{pipeline['id']}")).status_code == 200
        denied_run = await viewer.post(
            f"{PIPELINES_PATH}/{pipeline['id']}/runs",
            json={"external_run_id": "r1", "status": "failed"},
        )
        assert denied_run.status_code == 403


async def test_ingest_run_and_fetch_it(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    pipeline = await _create_pipeline(client)

    response = await client.post(
        f"{PIPELINES_PATH}/{pipeline['id']}/runs",
        json={
            "external_run_id": "manual__2026-12-27",
            "status": "failed",
            "run_metadata": {"trigger": "manual"},
            "tasks": [
                {
                    "external_task_id": "extract",
                    "status": "success",
                },
                {
                    "external_task_id": "transform",
                    "status": "failed",
                    "error_summary": "division by zero",
                    "log_text": "boom\n",
                },
                {
                    "external_task_id": "load",
                    "status": "upstream_failed",
                },
            ],
        },
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "failed"
    assert run["run_metadata"] == {"trigger": "manual"}
    assert len(run["task_runs"]) == 3
    failed = next(t for t in run["task_runs"] if t["status"] == "failed")
    assert failed["error_summary"] == "division by zero"
    assert failed["log_size_bytes"] == len(b"boom\n")

    fetched = await client.get(f"{PIPELINES_PATH}/{pipeline['id']}/runs/{run['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == run["id"]

    missing = await client.get(f"{PIPELINES_PATH}/{pipeline['id']}/runs/{UUID(int=0)}")
    assert missing.status_code == 404


async def test_pipeline_metadata_run_metadata_and_task_outputs_are_redacted(
    client: AsyncClient,
) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    pipeline = await _create_pipeline(
        client, metadata={"team": "data", "password": "pipeline-secret-value"}
    )
    assert pipeline["metadata"]["password"] == "[REDACTED]"
    response = await client.post(
        f"{PIPELINES_PATH}/{pipeline['id']}/runs",
        json={
            "external_run_id": "secret-run",
            "status": "failed",
            "run_metadata": {"trigger": "manual", "api_key": "run-secret-value"},
            "tasks": [
                {
                    "external_task_id": "extract",
                    "status": "failed",
                    "error_summary": "Authorization: Bearer task-error-secret",
                    "log_text": "token=task-log-secret",
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["run_metadata"]["api_key"] == "[REDACTED]"
    task = body["task_runs"][0]
    assert task["error_summary"] is not None
    assert "task-error-secret" not in task["error_summary"]
    async with SessionLocal() as session:
        stored = (await session.execute(select(TaskRun))).scalar_one()
        assert stored.log_text is not None
        assert "task-log-secret" not in stored.log_text


async def test_ingest_run_enforces_uniqueness_and_single_active_run(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    pipeline = await _create_pipeline(client)
    runs_path = f"{PIPELINES_PATH}/{pipeline['id']}/runs"

    first = await client.post(runs_path, json={"external_run_id": "r1", "status": "running"})
    assert first.status_code == 201
    run_id = first.json()["id"]

    second_active = await client.post(runs_path, json={"external_run_id": "r2", "status": "queued"})
    assert second_active.status_code == 409
    assert second_active.json()["error"]["code"] == "active_run_exists"

    # Re-ingesting the same run updates it and frees the active slot.
    finished = await client.post(runs_path, json={"external_run_id": "r1", "status": "success"})
    assert finished.status_code == 201
    assert finished.json()["id"] == run_id
    assert finished.json()["status"] == "success"

    queued_again = await client.post(runs_path, json={"external_run_id": "r2", "status": "queued"})
    assert queued_again.status_code == 201


async def test_ingest_run_rejects_unknown_task_and_bad_status(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    pipeline = await _create_pipeline(client)
    runs_path = f"{PIPELINES_PATH}/{pipeline['id']}/runs"

    unknown_task = await client.post(
        runs_path,
        json={
            "external_run_id": "r1",
            "status": "failed",
            "tasks": [{"external_task_id": "ghost", "status": "failed"}],
        },
    )
    assert unknown_task.status_code == 422
    assert unknown_task.json()["error"]["code"] == "unknown_task"

    bad_status = await client.post(runs_path, json={"external_run_id": "r2", "status": "weird"})
    assert bad_status.status_code == 422
    assert bad_status.json()["error"]["code"] == "validation_error"

    # A rejected run must not leave a stored row behind.
    retry = await client.post(
        runs_path,
        json={"external_run_id": "r1", "status": "failed"},
    )
    assert retry.status_code == 201, retry.text


async def test_ingest_run_update_returns_all_task_runs(client: AsyncClient) -> None:
    await _register(client, "owner@example.com", "Acme Data")
    pipeline = await _create_pipeline(client)
    task_names = {task["id"]: task["external_task_id"] for task in pipeline["tasks"]}
    runs_path = f"{PIPELINES_PATH}/{pipeline['id']}/runs"

    created = await client.post(
        runs_path,
        json={
            "external_run_id": "r1",
            "status": "queued",
            "tasks": [
                {"external_task_id": "extract", "status": "queued"},
                {"external_task_id": "transform", "status": "queued"},
                {"external_task_id": "load", "status": "queued"},
            ],
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    assert len(created.json()["task_runs"]) == 3

    # The update sends only two task runs. The response must still list all three.
    updated = await client.post(
        runs_path,
        json={
            "external_run_id": "r1",
            "status": "running",
            "tasks": [
                {"external_task_id": "extract", "status": "success"},
                {"external_task_id": "transform", "status": "running"},
            ],
        },
    )
    assert updated.status_code == 201, updated.text
    body = updated.json()
    assert body["id"] == run_id
    assert body["status"] == "running"
    assert len(body["task_runs"]) == 3
    statuses = {task_names[task["pipeline_task_id"]]: task["status"] for task in body["task_runs"]}
    assert statuses == {"extract": "success", "transform": "running", "load": "queued"}

    fetched = await client.get(f"{PIPELINES_PATH}/{pipeline['id']}/runs/{run_id}")
    assert fetched.status_code == 200
    fetched_statuses = {
        task_names[task["pipeline_task_id"]]: task["status"] for task in fetched.json()["task_runs"]
    }
    assert fetched_statuses == statuses
