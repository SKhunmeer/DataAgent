"""Shared helpers for incident integration tests."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from httpx import AsyncClient

from app.db.session import SessionLocal
from app.models import Membership, User
from app.services.auth import hash_password

PIPELINES_PATH = "/api/v1/pipelines"
INCIDENTS_PATH = "/api/v1/incidents"

DAG_PAYLOAD = {
    "name": "Orders daily",
    "external_dag_id": "orders_daily",
    "external_connection_ref": "airflow_default",
    "tasks": [
        {"external_task_id": "extract"},
        {"external_task_id": "transform", "depends_on_task_ids": ["extract"]},
        {"external_task_id": "load", "depends_on_task_ids": ["transform"]},
    ],
}


async def register(client: AsyncClient, email: str, organization_name: str) -> dict[str, Any]:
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


async def login(client: AsyncClient, email: str) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "correct-horse-battery"},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def add_member(organization_id: UUID | str, email: str, role: str) -> None:
    async with SessionLocal() as session:
        user = User(
            email=email,
            password_hash=hash_password("correct-horse-battery"),
            display_name=role.title(),
        )
        session.add(user)
        await session.flush()
        session.add(
            Membership(organization_id=UUID(str(organization_id)), user_id=user.id, role=role)
        )
        await session.commit()


async def create_pipeline(client: AsyncClient, **overrides: Any) -> dict[str, Any]:
    response = await client.post(PIPELINES_PATH, json={**DAG_PAYLOAD, **overrides})
    assert response.status_code == 201, response.text
    return response.json()


async def ingest_failed_run(
    client: AsyncClient,
    pipeline_id: str,
    external_run_id: str = "failed-run-1",
    *,
    error_summary: str = "division by zero in transform",
    log_text: str = "INFO start\nERROR division by zero in transform\n",
    task_statuses: dict[str, str] | None = None,
) -> dict[str, Any]:
    statuses = task_statuses or {
        "extract": "success",
        "transform": "failed",
        "load": "upstream_failed",
    }
    tasks = []
    for external_task_id, status in statuses.items():
        task: dict[str, Any] = {"external_task_id": external_task_id, "status": status}
        if status == "failed":
            task["error_summary"] = error_summary
            task["log_text"] = log_text
        tasks.append(task)
    response = await client.post(
        f"{PIPELINES_PATH}/{pipeline_id}/runs",
        json={
            "external_run_id": external_run_id,
            "status": "failed",
            "run_metadata": {"trigger": "scheduler", "api_key": "secret-should-be-redacted"},
            "tasks": tasks,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def client_pair(factory: Callable[[], AsyncClient]) -> tuple[AsyncClient, AsyncClient]:
    return factory(), factory()
