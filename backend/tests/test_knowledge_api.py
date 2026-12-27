from collections.abc import Callable

from httpx import AsyncClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.knowledge import KnowledgeDocument
from tests.incident_helpers import add_member, register


async def test_knowledge_document_api_is_authenticated_tenant_scoped_and_redacted(
    client_factory: Callable[[], AsyncClient],
) -> None:
    owner, other = client_factory(), client_factory()
    await register(owner, "knowledge-owner@example.com", "Knowledge Org")
    await register(other, "knowledge-other@example.com", "Other Knowledge Org")
    payload = {
        "source_type": "runbook",
        "source_reference": "repo://docs/db-guide.md",
        "title": "Database guide",
        "media_type": "text/markdown",
        "content": '# Connection\nCheck SQLSTATE 08001.\npassword: "never-return-this-secret"',
    }
    unauthorized = await client_factory().get("/api/v1/knowledge-documents")
    assert unauthorized.status_code == 401

    created = await owner.post("/api/v1/knowledge-documents", json=payload)
    assert created.status_code == 200, created.text
    assert created.json()["status"] == "ingested"
    document_id = created.json()["document_id"]

    listed = await owner.get("/api/v1/knowledge-documents")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == document_id
    inspected = await owner.get(f"/api/v1/knowledge-documents/{document_id}")
    assert inspected.status_code == 200
    assert inspected.json()["document"]["version"] == 1
    assert "never-return-this-secret" not in inspected.text

    assert (await other.get(f"/api/v1/knowledge-documents/{document_id}")).status_code == 404
    assert (await other.delete(f"/api/v1/knowledge-documents/{document_id}")).status_code == 404
    assert (await owner.delete(f"/api/v1/knowledge-documents/{document_id}")).status_code == 204
    assert (await owner.get(f"/api/v1/knowledge-documents/{document_id}")).status_code == 404


async def test_knowledge_document_write_requires_owner_or_admin(
    client_factory: Callable[[], AsyncClient],
) -> None:
    owner, member = client_factory(), client_factory()
    registered = await register(owner, "knowledge-rbac-owner@example.com", "Knowledge RBAC")
    await add_member(registered["organization"]["id"], "knowledge-member@example.com", "member")
    login = await member.post(
        "/api/v1/auth/login",
        json={"email": "knowledge-member@example.com", "password": "correct-horse-battery"},
    )
    assert login.status_code == 200
    response = await member.post(
        "/api/v1/knowledge-documents",
        json={
            "source_type": "runbook",
            "source_reference": "repo://member/guide",
            "title": "Unauthorized write",
            "content": "member cannot ingest knowledge",
        },
    )
    assert response.status_code == 403
    async with SessionLocal() as session:
        assert await session.scalar(select(KnowledgeDocument.id)) is None


async def test_document_acl_filters_member_while_owner_can_inspect_tenant_documents(
    client_factory: Callable[[], AsyncClient],
) -> None:
    owner, member = client_factory(), client_factory()
    registered = await register(owner, "knowledge-acl-owner@example.com", "Knowledge ACL")
    await add_member(registered["organization"]["id"], "knowledge-acl-member@example.com", "member")
    login = await member.post(
        "/api/v1/auth/login",
        json={
            "email": "knowledge-acl-member@example.com",
            "password": "correct-horse-battery",
        },
    )
    assert login.status_code == 200
    created = await owner.post(
        "/api/v1/knowledge-documents",
        json={
            "source_type": "runbook",
            "source_reference": "repo://admin/guide",
            "title": "Admin-only guide",
            "content": "restricted access note",
            "access_roles": ["admin"],
        },
    )
    assert created.status_code == 200
    document_id = created.json()["document_id"]
    assert (await member.get(f"/api/v1/knowledge-documents/{document_id}")).status_code == 404
    assert (await owner.get(f"/api/v1/knowledge-documents/{document_id}")).status_code == 200
