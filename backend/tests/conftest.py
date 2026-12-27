import os
import subprocess
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import asyncpg
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parents[1]

# Point the app at a dedicated test database before any app module creates an engine.
_BASE_DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+asyncpg://datasentinel:change_me@localhost:5432/datasentinel",
)
_parsed = urlparse(_BASE_DATABASE_URL)
TEST_DB_NAME = f"{_parsed.path.lstrip('/')}_test"
TEST_DATABASE_URL = urlunparse(_parsed._replace(path=f"/{TEST_DB_NAME}"))
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_ENV"] = "test"
os.environ["WORKER_ENABLED"] = "false"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["SESSION_COOKIE_SECURE"] = "false"

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _admin_database_url() -> str:
    parsed = urlparse(TEST_DATABASE_URL)
    return urlunparse(parsed._replace(path="/postgres"))


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def migrated_database() -> AsyncIterator[None]:
    admin_dsn = _asyncpg_dsn(_admin_database_url())
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await conn.close()

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env={**os.environ, "DATABASE_URL": TEST_DATABASE_URL},
        check=True,
        capture_output=True,
        text=True,
    )

    try:
        yield
    finally:
        from app.db.session import engine

        await engine.dispose()
        conn = await asyncpg.connect(admin_dsn)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
        finally:
            await conn.close()


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def clean_database(migrated_database: None) -> AsyncIterator[None]:
    yield
    from app.db.session import engine

    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE organizations, users CASCADE"))


@pytest_asyncio.fixture(loop_scope="session")
async def client_factory(migrated_database: None) -> AsyncIterator[Callable[[], AsyncClient]]:
    from app.main import app

    clients: list[AsyncClient] = []

    def make_client() -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")

    def factory() -> AsyncClient:
        async_client = make_client()
        clients.append(async_client)
        return async_client

    try:
        yield factory
    finally:
        for async_client in clients:
            await async_client.aclose()


@pytest_asyncio.fixture(loop_scope="session")
async def client(
    client_factory: Callable[[], AsyncClient],
) -> AsyncIterator[AsyncClient]:
    async with client_factory() as async_client:
        yield async_client
