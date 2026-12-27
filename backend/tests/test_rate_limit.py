import pytest
from fastapi import Request

from app.config import Settings
from app.errors import AppError
from app.observability.logging import JsonFormatter
from app.security import rate_limit


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/test",
            "raw_path": b"/test",
            "query_string": b"",
            "headers": [],
            "server": ("test", 8000),
            "client": ("192.0.2.10", 5000),
        }
    )


class FakeRedis:
    def __init__(self, results: list[object] | None = None, failure: Exception | None = None):
        self.results = list(results or [])
        self.failure = failure
        self.calls: list[tuple[object, ...]] = []
        self.closed = False

    async def eval(self, *args: object) -> object:
        self.calls.append(args)
        if self.failure:
            raise self.failure
        return self.results.pop(0)

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_redis_fixed_window_limits_and_closes_client(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRedis([[1, 60], [2, 14]])
    monkeypatch.setattr(
        rate_limit,
        "get_settings",
        lambda: Settings(_env_file=None, rate_limit_enabled=True),
    )
    monkeypatch.setattr(rate_limit, "get_redis", lambda: fake)
    await rate_limit.enforce_rate_limit(
        _request(), scope="auth_login", limit=1, window_seconds=60, subject="a@example.test"
    )
    with pytest.raises(AppError) as caught:
        await rate_limit.enforce_rate_limit(
            _request(), scope="auth_login", limit=1, window_seconds=60, subject="a@example.test"
        )
    assert caught.value.status_code == 429
    assert caught.value.details["retry_after_seconds"] == 14
    assert fake.closed
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_rate_limit_fails_closed_when_redis_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeRedis(failure=ConnectionError("safe test failure"))
    settings = Settings(_env_file=None, rate_limit_enabled=True, rate_limit_fail_open=False)
    monkeypatch.setattr(rate_limit, "get_settings", lambda: settings)
    monkeypatch.setattr(rate_limit, "get_redis", lambda: fake)
    with pytest.raises(AppError) as caught:
        await rate_limit.enforce_rate_limit(
            _request(), scope="investigation", limit=5, window_seconds=60
        )
    assert caught.value.code == "rate_limit_unavailable"
    assert fake.closed


@pytest.mark.asyncio
async def test_investigation_concurrency_lease_is_released(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRedis([1, 1])
    monkeypatch.setattr(
        rate_limit,
        "get_settings",
        lambda: Settings(_env_file=None, rate_limit_enabled=True),
    )
    monkeypatch.setattr(rate_limit, "get_redis", lambda: fake)
    async with rate_limit.investigation_slot():
        assert len(fake.calls) == 1
    assert len(fake.calls) == 2
    assert fake.closed


def test_production_settings_require_secure_session_cookie() -> None:
    with pytest.raises(ValueError, match="SESSION_COOKIE_SECURE"):
        Settings(_env_file=None, app_env="production", session_cookie_secure=False)
    assert Settings(_env_file=None, app_env="production", session_cookie_secure=True)


def test_json_logging_redacts_sensitive_extras() -> None:
    import logging

    secret = "sk-proj-" + "z" * 32
    record = logging.LogRecord(
        "test",
        logging.INFO,
        __file__,
        1,
        'bad payload {"password": "very secret phrase"}',
        (),
        None,
    )
    record.api_key = secret
    rendered = JsonFormatter().format(record)
    assert secret not in rendered
    assert "very secret phrase" not in rendered
