from collections.abc import AsyncIterator, Callable
from typing import Annotated
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import Depends
from httpx import AsyncClient
from sqlalchemy import func, select

from app.auth.dependencies import CurrentContext, SessionDep, require_roles
from app.db.session import SessionLocal, get_session
from app.models import Membership, Organization, Pipeline, User
from app.services.auth import SessionContext, hash_password
from app.services.tenant import get_organization_resource

OWNER_ONLY_PATH = "/api/v1/_test/owner-only"
PIPELINE_PATH = "/api/v1/_test/pipelines/{pipeline_id}"


@pytest_asyncio.fixture(loop_scope="session")
async def tenant_routes(migrated_database: None) -> AsyncIterator[None]:
    """Register small test-only routes that use the real auth and tenant dependencies."""
    from app.main import app

    @app.get(OWNER_ONLY_PATH)
    async def owner_only(
        context: Annotated[SessionContext, Depends(require_roles("owner", "admin"))],
    ) -> dict[str, str]:
        return {"role": context.membership.role}

    @app.get(PIPELINE_PATH)
    async def read_pipeline(
        pipeline_id: UUID,
        context: CurrentContext,
        session: SessionDep,
    ) -> dict[str, str]:
        pipeline = await get_organization_resource(
            session, Pipeline, pipeline_id, context.organization.id
        )
        return {"id": str(pipeline.id), "name": pipeline.name}

    try:
        yield
    finally:
        app.router.routes = [
            route
            for route in app.router.routes
            if getattr(route, "path", None) not in {OWNER_ONLY_PATH, PIPELINE_PATH}
        ]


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


async def _create_pipeline(organization_id: str, name: str) -> UUID:
    async with SessionLocal() as session:
        pipeline = Pipeline(
            organization_id=UUID(organization_id),
            name=name,
            external_dag_id=f"dag_{name.lower().replace(' ', '_')}",
            external_connection_ref="airflow_default",
        )
        session.add(pipeline)
        await session.commit()
        return pipeline.id


async def _add_viewer(organization_id: str, email: str, password: str) -> None:
    async with SessionLocal() as session:
        user = User(
            email=email,
            password_hash=hash_password(password),
            display_name="Viewer",
        )
        session.add(user)
        await session.flush()
        session.add(
            Membership(organization_id=UUID(organization_id), user_id=user.id, role="viewer")
        )
        await session.commit()


async def test_tenant_routes_require_authentication(
    client: AsyncClient, tenant_routes: None
) -> None:
    owner_only = await client.get(OWNER_ONLY_PATH)
    assert owner_only.status_code == 401
    assert owner_only.json()["error"]["code"] == "not_authenticated"

    pipeline = await client.get(PIPELINE_PATH.format(pipeline_id=uuid4()))
    assert pipeline.status_code == 401


async def test_cross_tenant_resource_ids_return_404(
    client_factory: Callable[[], AsyncClient], tenant_routes: None
) -> None:
    async with client_factory() as client_a, client_factory() as client_b:
        body_a = await _register(client_a, "a@example.com", "Org A")
        body_b = await _register(client_b, "b@example.com", "Org B")
        assert body_a["organization"]["id"] != body_b["organization"]["id"]

        pipeline_a = await _create_pipeline(body_a["organization"]["id"], "Pipeline A")
        pipeline_b = await _create_pipeline(body_b["organization"]["id"], "Pipeline B")

        own = await client_a.get(PIPELINE_PATH.format(pipeline_id=pipeline_a))
        assert own.status_code == 200
        assert own.json()["id"] == str(pipeline_a)

        cross_tenant = await client_a.get(PIPELINE_PATH.format(pipeline_id=pipeline_b))
        assert cross_tenant.status_code == 404
        assert cross_tenant.json()["error"]["code"] == "resource_not_found"

        reverse = await client_b.get(PIPELINE_PATH.format(pipeline_id=pipeline_a))
        assert reverse.status_code == 404

        fabricated = await client_a.get(PIPELINE_PATH.format(pipeline_id=uuid4()))
        assert fabricated.status_code == 404

    async with SessionLocal() as session:
        orgs = (await session.execute(select(func.count(Organization.id)))).scalar_one()
    assert orgs == 2


async def test_role_authorization_returns_403(
    client_factory: Callable[[], AsyncClient], tenant_routes: None
) -> None:
    async with client_factory() as owner_client, client_factory() as viewer_client:
        owner = await _register(owner_client, "owner@example.com", "Org A")
        allowed = await owner_client.get(OWNER_ONLY_PATH)
        assert allowed.status_code == 200
        assert allowed.json() == {"role": "owner"}

        await _add_viewer(owner["organization"]["id"], "viewer@example.com", "viewer-password-123")
        login = await viewer_client.post(
            "/api/v1/auth/login",
            json={"email": "viewer@example.com", "password": "viewer-password-123"},
        )
        assert login.status_code == 200
        assert login.json()["role"] == "viewer"

        denied = await viewer_client.get(OWNER_ONLY_PATH)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "insufficient_role"


async def test_failed_registration_rolls_back_organization(
    client_factory: Callable[[], AsyncClient],
) -> None:
    async with client_factory() as first, client_factory() as second:
        await _register(first, "owner@example.com", "Original Org")
        response = await second.post(
            "/api/v1/auth/register",
            json={
                "email": "owner@example.com",
                "password": "another-strong-password",
                "display_name": "Second User",
                "organization_name": "Should Not Exist",
            },
        )
    assert response.status_code == 409

    async with SessionLocal() as session:
        org_names = (await session.execute(select(Organization.name))).scalars().all()
    assert org_names == ["Original Org"]


async def test_get_session_rolls_back_uncommitted_work_on_error(
    migrated_database: None,
) -> None:
    generator = get_session()
    session = await generator.__anext__()
    session.add(Organization(name="Rollback Org", slug=f"rollback-{uuid4().hex[:8]}"))
    await session.flush()

    with pytest.raises(RuntimeError, match="boom"):
        await generator.athrow(RuntimeError("boom"))

    async with SessionLocal() as check:
        count = (
            await check.execute(
                select(func.count(Organization.id)).where(Organization.name == "Rollback Org")
            )
        ).scalar_one()
    assert count == 0
