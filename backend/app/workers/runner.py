import asyncio
import logging
import os
import socket
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db.session import SessionLocal
from app.errors import PermanentJobError
from app.models.audit import Job
from app.observability.metrics import metrics
from app.services import jobs as job_service
from app.workers.queue import QUEUE_KEY, get_redis

logger = logging.getLogger("datasentinel.worker")

JobHandler = Callable[[AsyncSession, Job], Awaitable[None]]

# redis-py uses a 5 second default socket timeout. Keep each blocking BLPOP below that
# limit and repeat it until the poll interval ends or a signal arrives.
_WAKEUP_SLICE_SECONDS = 1.0


def _default_handlers() -> dict[str, JobHandler]:
    from app.workers.handlers.incidents import (
        PIPELINE_FAILURE_EVENT_JOB,
        handle_pipeline_failure_event,
    )

    return {PIPELINE_FAILURE_EVENT_JOB: handle_pipeline_failure_event}


def build_worker(
    handlers: dict[str, JobHandler] | None = None,
    *,
    worker_id: str | None = None,
    session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
) -> "JobWorker":
    return JobWorker(
        handlers if handlers is not None else _default_handlers(),
        worker_id=worker_id,
        session_factory=session_factory,
    )


class JobWorker:
    """Runs queued jobs from the jobs table. Redis is used only as a wake-up signal."""

    def __init__(
        self,
        handlers: dict[str, JobHandler],
        *,
        worker_id: str | None = None,
        session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
    ) -> None:
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
        self.handlers = dict(handlers)
        self._session_factory = session_factory

    def register(self, job_type: str, handler: JobHandler) -> None:
        self.handlers[job_type] = handler

    async def process_next(self) -> bool:
        """Claim and run one job. Return False when no job is due."""
        async with self._session_factory() as session:
            job = await job_service.claim_next_job(session, self.worker_id)
        if job is None:
            return False

        job_id = job.id
        job_type = job.job_type
        metrics.incr("datasentinel_jobs_claimed_total", job_type=job_type)
        logger.info(
            "Claimed job",
            extra={
                "event": "job.claimed",
                "job_id": str(job_id),
                "job_type": job_type,
                "attempt": job.attempts,
                "organization_id": str(job.organization_id),
            },
        )

        handler = self.handlers.get(job_type)
        if handler is None:
            await self._fail(
                job_id,
                job_type,
                f"No handler registered for job type '{job_type}'.",
                retry=False,
            )
            return True

        try:
            done = asyncio.Event()
            lease = get_settings().job_lease_seconds
            heartbeat_task = asyncio.create_task(
                self._heartbeat(job_id, max(0.05, lease / 3), done)
            )
            try:
                async with self._session_factory() as handler_session:
                    await handler(handler_session, job)
            finally:
                done.set()
                await heartbeat_task
        except PermanentJobError as exc:
            logger.warning(
                "Job failed permanently; retries will not help",
                extra={
                    "event": "job.permanent_failure",
                    "job_id": str(job_id),
                    "job_type": job_type,
                    "reason": exc.code,
                },
            )
            await self._fail(job_id, job_type, f"{type(exc).__name__}: {exc}", retry=False)
        except Exception as exc:
            logger.exception(
                "Job handler failed",
                extra={"event": "job.failed", "job_id": str(job_id), "job_type": job_type},
            )
            await self._fail(job_id, job_type, f"{type(exc).__name__}: {exc}")
        else:
            async with self._session_factory() as session:
                stored = await session.get(Job, job_id)
                if stored is None:
                    return True
                completed = await job_service.complete_job(
                    session, stored, worker_id=self.worker_id
                )
            if completed:
                metrics.incr("datasentinel_jobs_succeeded_total", job_type=job_type)
                logger.info(
                    "Job succeeded",
                    extra={"event": "job.succeeded", "job_id": str(job_id), "job_type": job_type},
                )
            else:
                logger.warning(
                    "Job completion skipped because lease ownership was lost",
                    extra={
                        "event": "job.stale_ignored",
                        "job_id": str(job_id),
                        "job_type": job_type,
                        "action": "complete",
                    },
                )
        return True

    async def _heartbeat(self, job_id: UUID, interval: float, done: asyncio.Event) -> None:
        """Extend the job lease while the handler runs, so another worker cannot take it."""
        while not done.is_set():
            try:
                await asyncio.wait_for(done.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            try:
                async with self._session_factory() as session:
                    await session.execute(
                        update(Job)
                        .where(
                            Job.id == job_id,
                            Job.status == "running",
                            Job.locked_by == self.worker_id,
                        )
                        .values(locked_at=datetime.now(UTC))
                    )
                    await session.commit()
            except Exception:
                logger.warning(
                    "Could not extend job lease",
                    extra={"event": "job.heartbeat_failed", "job_id": str(job_id)},
                    exc_info=True,
                )

    async def _fail(self, job_id: UUID, job_type: str, error: str, *, retry: bool = True) -> None:
        retried: bool | None = False
        async with self._session_factory() as session:
            stored = await session.get(Job, job_id)
            if stored is None:
                return
            if not retry:
                retried = await job_service.fail_job(
                    session, stored, error, worker_id=self.worker_id, force_terminal=True
                )
            else:
                retried = await job_service.fail_job(
                    session, stored, error, worker_id=self.worker_id
                )
        if retried is None:
            logger.warning(
                "Job failure update skipped because lease ownership was lost",
                extra={
                    "event": "job.stale_ignored",
                    "job_id": str(job_id),
                    "job_type": job_type,
                    "action": "fail",
                },
            )
            return
        metric = "datasentinel_jobs_retried_total" if retried else "datasentinel_jobs_failed_total"
        metrics.incr(metric, job_type=job_type)
        logger.warning(
            "Job attempt failed",
            extra={
                "event": "job.retry" if retried else "job.dead",
                "job_id": str(job_id),
                "job_type": job_type,
                "error": error,
            },
        )

    async def _sleep(self, seconds: float, stop_event: asyncio.Event | None) -> None:
        if stop_event is None:
            await asyncio.sleep(seconds)
            return
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=seconds)
        except TimeoutError:
            pass

    async def _wait_for_wakeup(
        self, timeout: float, stop_event: asyncio.Event | None = None
    ) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            slice_timeout = min(remaining, _WAKEUP_SLICE_SECONDS)
            try:
                client = get_redis()
                try:
                    popped = await client.blpop(QUEUE_KEY, timeout=slice_timeout)
                finally:
                    await client.aclose()
            except Exception:
                logger.warning(
                    "Redis wake-up unavailable; using DB poll",
                    extra={"event": "queue.wakeup_failed"},
                    exc_info=True,
                )
                await self._sleep(remaining, stop_event)
                return
            if popped is not None:
                return

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        interval = get_settings().worker_poll_interval_seconds
        while stop_event is None or not stop_event.is_set():
            if await self.process_next():
                continue
            await self._wait_for_wakeup(interval, stop_event)
