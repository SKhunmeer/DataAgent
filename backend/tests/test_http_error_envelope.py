"""API error envelope tests for unhandled server failures."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_unhandled_errors_return_safe_structured_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import incidents as incident_service

    async def boom(*_args, **_kwargs):
        raise RuntimeError("sensitive internal detail: password=hunter2")

    monkeypatch.setattr(incident_service, "list_incidents", boom)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        registered = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "error-envelope@example.com",
                "password": "correct-horse-battery",
                "display_name": "Error Test",
                "organization_name": "Error Org",
            },
        )
        assert registered.status_code == 201, registered.text
        response = await client.get("/api/v1/incidents")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert body["error"]["message"] == "An unexpected error occurred."
    assert "hunter2" not in response.text
    assert "Traceback" not in response.text
