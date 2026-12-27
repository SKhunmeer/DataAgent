from httpx import AsyncClient

from app.services.incidents import _redact_text
from tests.incident_helpers import INCIDENTS_PATH, create_pipeline, register


def test_redactor_covers_common_credential_formats() -> None:
    source = (
        "api_key=key-value Authorization: Bearer bearer-value "
        "postgresql://operator:db-password@db.example/data "
        "AWS_ACCESS_KEY_ID=AKIAABCDEFGHIJKLMNOP "
        "-----BEGIN PRIVATE KEY-----\nprivate-material\n-----END PRIVATE KEY-----"
    )
    redacted = _redact_text(source, 4_000)
    secrets = (
        "key-value",
        "bearer-value",
        "db-password",
        "AKIAABCDEFGHIJKLMNOP",
        "private-material",
    )
    for secret in secrets:
        assert secret not in redacted


async def test_context_endpoint_requires_auth_and_hides_cross_tenant_incidents(
    client_factory,
) -> None:
    async with client_factory() as anonymous:
        incident_path = f"{INCIDENTS_PATH}/00000000-0000-0000-0000-000000000001"
        response = await anonymous.get(f"{incident_path}/investigation-context")
        assert response.status_code == 401

    async with client_factory() as owner, client_factory() as other:
        await register(owner, "context-owner@example.com", "Context Org")
        pipeline = await create_pipeline(owner)
        incident_response = await owner.post(
            INCIDENTS_PATH,
            json={"pipeline_id": pipeline["id"], "title": "Context incident"},
        )
        incident_id = incident_response.json()["id"]
        await register(other, "context-other@example.com", "Other Context Org")
        denied = await other.get(f"{INCIDENTS_PATH}/{incident_id}/investigation-context")
        assert denied.status_code == 404


async def test_context_handles_incident_without_run(client: AsyncClient) -> None:
    await register(client, "empty-context@example.com", "Empty Context Org")
    pipeline = await create_pipeline(client)
    incident = (
        await client.post(
            INCIDENTS_PATH,
            json={"pipeline_id": pipeline["id"], "title": "No run yet"},
        )
    ).json()
    response = await client.get(f"{INCIDENTS_PATH}/{incident['id']}/investigation-context")
    assert response.status_code == 200
    context = response.json()
    assert context["failed_run"]["status"] == "unavailable"
    assert context["historical_runs"]["status"] == "unavailable"
    assert "pipeline_run" in context["missing_information"]
