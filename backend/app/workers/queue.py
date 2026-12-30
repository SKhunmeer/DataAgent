import logging
from uuid import UUID

import redis.asyncio as redis

from app.config import get_settings
from app.observability.metrics import metrics

logger = logging.getLogger("datasentinel.queue")

QUEUE_KEY = "datasentinel:jobs:queued"


def get_redis() -> redis.Redis:
    settings = get_settings()
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)


async def enqueue_job(job_id: UUID) -> None:
    """Push a job id to the Redis wake-up queue. The jobs table is still the source of truth."""
    client = get_redis()
    try:
        await client.rpush(QUEUE_KEY, str(job_id))
    finally:
        await client.aclose()


async def enqueue_job_safely(job_id: UUID) -> None:
    try:
        await enqueue_job(job_id)
    except Exception:
        # The DB poller in the worker will pick the job up even if Redis is unavailable.
        metrics.incr("datasentinel_redis_failures_total", component="queue_enqueue")
        logger.warning(
            "Could not push job to Redis; DB poll will pick it up",
            extra={"event": "queue.enqueue_failed", "job_id": str(job_id)},
            exc_info=True,
        )
