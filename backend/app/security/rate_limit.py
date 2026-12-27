"""Redis-backed request limits and distributed AI investigation concurrency gate."""

from __future__ import annotations

import hashlib
import logging
import math
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Request

from app.config import get_settings
from app.errors import AppError
from app.observability.metrics import metrics
from app.workers.queue import get_redis

logger = logging.getLogger("datasentinel.rate_limit")

_INCREMENT_WINDOW = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return {count, redis.call('TTL', KEYS[1])}
"""
_ACQUIRE_SLOT = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[4])
redis.call('PEXPIRE', KEYS[1], ARGV[5])
return 1
"""
_RELEASE_SLOT = "redis.call('ZREM', KEYS[1], ARGV[1]); return 1"


def _identity_hash(request: Request, scope: str, subject: str | None) -> str:
    address = request.client.host if request.client is not None else "unknown"
    identity = f"{scope}\x1f{address}\x1f{subject or ''}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


async def enforce_rate_limit(
    request: Request,
    *,
    scope: str,
    limit: int,
    window_seconds: int,
    subject: str | None = None,
) -> None:
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    key = f"datasentinel:rate-limit:{_identity_hash(request, scope, subject)}"
    client = get_redis()
    try:
        result = await client.eval(_INCREMENT_WINDOW, 1, key, window_seconds)
    except Exception as exc:
        metrics.incr("datasentinel_rate_limit_failures_total", scope=scope)
        logger.warning(
            "Rate limit service unavailable",
            extra={"event": "rate_limit.unavailable", "scope": scope},
        )
        if settings.rate_limit_fail_open:
            return
        raise AppError(
            "Request protection is temporarily unavailable.",
            code="rate_limit_unavailable",
            status_code=503,
        ) from exc
    finally:
        await client.aclose()

    count, retry_after = int(result[0]), max(1, int(result[1]))
    if count > limit:
        metrics.incr("datasentinel_rate_limited_requests_total", scope=scope)
        raise AppError(
            "Too many requests. Try again shortly.",
            code="rate_limited",
            status_code=429,
            details={"retry_after_seconds": retry_after},
        )


@asynccontextmanager
async def investigation_slot() -> AsyncIterator[None]:
    """Bound paid investigation calls across API replicas using a Redis lease set."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        yield
        return
    key = "datasentinel:investigation:active"
    token = uuid4().hex
    now_ms = int(time.time() * 1_000)
    lease_ms = math.ceil(settings.ai_investigation_timeout_seconds + 30) * 1_000
    client = get_redis()
    try:
        acquired = await client.eval(
            _ACQUIRE_SLOT,
            1,
            key,
            now_ms,
            settings.ai_investigation_concurrency,
            now_ms + lease_ms,
            token,
            lease_ms,
        )
    except Exception as exc:
        metrics.incr("datasentinel_investigation_slot_failures_total")
        raise AppError(
            "Investigation capacity protection is temporarily unavailable.",
            code="investigation_capacity_unavailable",
            status_code=503,
        ) from exc
    finally:
        await client.aclose()
    if not acquired:
        metrics.incr("datasentinel_investigation_capacity_rejected_total")
        raise AppError(
            "Investigation capacity is currently full. Try again shortly.",
            code="investigation_capacity_full",
            status_code=429,
        )
    try:
        yield
    finally:
        release_client = get_redis()
        try:
            await release_client.eval(_RELEASE_SLOT, 1, key, token)
        except Exception:
            logger.warning(
                "Investigation slot release failed; its lease will expire",
                extra={"event": "investigation.slot_release_failed"},
            )
        finally:
            await release_client.aclose()
