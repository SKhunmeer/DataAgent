import logging
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models import Organization, User, UserSession

REGISTER_PAYLOAD = {
    "email": "owner@example.com",
    "password": "correct-horse-battery",
    "display_name": "Owner",
    "organization_name": "Acme Data",
}


async def _register(client: AsyncClient, **overrides: str) -> dict:
    response = await client.post("/api/v1/auth/register", json={**REGISTER_PAYLOAD, **overrides})
    assert response.status_code == 201, response.text
    return response.json()


async def test_register_creates_hashed_user_session_and_organization(client: AsyncClient) -> None:
    response = await client.post("/api/v1/auth/register", json=REGISTER_PAYLOAD)
    assert response.status_code == 201
    body = response.json()
    assert body["user"]["email"] == "owner@example.com"
    assert body["user"]["display_name"] == "Owner"
    assert body["organization"]["name"] == "Acme Data"
    assert body["role"] == "owner"
    assert "password" not in body["user"]

    set_cookie = response.headers["set-cookie"]
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()

    raw_token = client.cookies.get("ds_session")
    assert raw_token

    async with SessionLocal() as session:
        user = (
            await session.execute(select(User).where(User.email == "owner@example.com"))
        ).scalar_one()
        assert user.password_hash != REGISTER_PAYLOAD["password"]
        assert user.password_hash.startswith("$argon2")

        user_session = (
            await session.execute(select(UserSession).where(UserSession.user_id == user.id))
        ).scalar_one()
        assert user_session.token_hash != raw_token
        assert len(user_session.token_hash) == 64
        assert user_session.expires_at > datetime.now(UTC) + timedelta(hours=23)
        assert user_session.revoked_at is None


async def test_register_rejects_duplicate_email_case_insensitively(
    client_factory,
) -> None:
    async with client_factory() as first:
        await _register(first)
    async with client_factory() as second:
        response = await second.post(
            "/api/v1/auth/register",
            json={**REGISTER_PAYLOAD, "email": "OWNER@example.com", "organization_name": "Other"},
        )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"

    async with SessionLocal() as session:
        org_count = (await session.execute(select(func.count(Organization.id)))).scalar_one()
    assert org_count == 1


async def test_register_validation_error_shape(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={**REGISTER_PAYLOAD, "password": "short", "email": "not-an-email"},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"]["errors"]
    assert "not-an-email" not in response.text


async def test_validation_errors_do_not_echo_password_values(client: AsyncClient) -> None:
    secret = "private-password-value-shorter"
    response = await client.post(
        "/api/v1/auth/register",
        json={**REGISTER_PAYLOAD, "password": secret[:10], "email": "private-email-value"},
    )
    assert response.status_code == 422
    assert secret[:10] not in response.text
    assert "private-email-value" not in response.text
    for item in response.json()["error"]["details"]["errors"]:
        assert set(item) == {"type", "loc", "msg"}


async def test_login_success_and_me(client: AsyncClient) -> None:
    await _register(client)
    client.cookies.clear()

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "Owner@Example.com", "password": REGISTER_PAYLOAD["password"]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == "owner@example.com"
    assert body["role"] == "owner"
    assert client.cookies.get("ds_session")

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json() == body


@pytest.mark.parametrize(
    ("email", "password"),
    [
        ("owner@example.com", "wrong-password-123"),
        ("missing@example.com", "correct-horse-battery"),
    ],
)
async def test_login_invalid_credentials(client: AsyncClient, email: str, password: str) -> None:
    await _register(client)
    client.cookies.clear()

    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "invalid_credentials"
    assert error["message"] == "Invalid email or password."


async def test_unauthenticated_me_and_logout_rejected(client: AsyncClient) -> None:
    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 401
    assert me.json()["error"]["code"] == "not_authenticated"

    logout = await client.post("/api/v1/auth/logout")
    assert logout.status_code == 401
    assert logout.json()["error"]["code"] == "not_authenticated"


async def test_invalid_session_cookie_rejected(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/auth/me", headers={"Cookie": "ds_session=not-a-real-token"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_session"


async def test_logout_revokes_session_and_clears_cookie(client: AsyncClient) -> None:
    await _register(client)
    raw_token = client.cookies.get("ds_session")
    assert raw_token

    response = await client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert client.cookies.get("ds_session") is None

    async with SessionLocal() as session:
        user_session = (
            (await session.execute(select(UserSession).order_by(UserSession.created_at.desc())))
            .scalars()
            .first()
        )
        assert user_session is not None
        assert user_session.revoked_at is not None

    reused = await client.get("/api/v1/auth/me", headers={"Cookie": f"ds_session={raw_token}"})
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "invalid_session"


async def test_expired_session_rejected(client: AsyncClient) -> None:
    await _register(client)
    async with SessionLocal() as session:
        user_session = (await session.execute(select(UserSession))).scalar_one()
        user_session.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await session.commit()

    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_session"


async def test_logs_do_not_expose_password_or_token(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="datasentinel.auth"):
        await _register(client)
        token = client.cookies.get("ds_session")
        await client.post(
            "/api/v1/auth/login",
            json={"email": "owner@example.com", "password": REGISTER_PAYLOAD["password"]},
        )
        login_token = client.cookies.get("ds_session")

    assert token and login_token
    auth_records = [r for r in caplog.records if r.name == "datasentinel.auth"]
    events = {getattr(r, "event", None) for r in auth_records}
    assert {"auth.register", "auth.login"} <= events
    captured = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert REGISTER_PAYLOAD["password"] not in captured
    assert token not in captured
    assert login_token not in captured
    for record in auth_records:
        assert getattr(record, "user_id", None)
        assert getattr(record, "organization_id", None)
