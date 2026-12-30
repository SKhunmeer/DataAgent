import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import api_router
from app.auth.dependencies import SessionDep
from app.config import get_settings
from app.errors import AppError
from app.observability.logging import configure_logging
from app.observability.metrics import metrics


def _error_response(
    status_code: int, code: str, message: str, details: dict[str, object] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details or {}}},
    )


_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _host_and_port(value: str, *, default_port: int) -> tuple[str, int | None] | None:
    try:
        parsed = urlsplit(value)
        if not parsed.hostname:
            return None
        port = parsed.port
        if port is None or port == default_port:
            return parsed.hostname.casefold(), None
        return parsed.hostname.casefold(), port
    except ValueError:
        return None


def _request_host_and_port(request: Request) -> tuple[str, int | None] | None:
    host_header = request.headers.get("host")
    if host_header:
        return _host_and_port(f"http://{host_header}", default_port=80)
    host = request.url.hostname
    if not host:
        return None
    return host.casefold(), request.url.port


def _is_same_origin_header(value: str, expected: tuple[str, int | None] | None) -> bool:
    if expected is None:
        return False
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    default_port = 443 if parsed.scheme == "https" else 80
    candidate = _host_and_port(value, default_port=default_port)
    return candidate is not None and candidate == expected


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    stop_event: asyncio.Event | None = None
    worker_task: asyncio.Task[None] | None = None
    if settings.worker_enabled:
        from app.workers.runner import build_worker

        stop_event = asyncio.Event()
        worker_task = asyncio.create_task(build_worker().run_forever(stop_event))
    try:
        yield
    finally:
        if stop_event is not None and worker_task is not None:
            stop_event.set()
            await worker_task


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(title=settings.app_name, lifespan=_lifespan)

    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        message = exc.detail if isinstance(exc.detail, str) else "Request failed."
        return _error_response(exc.status_code, code, message)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Never echo submitted values (for example passwords or tokens) back to clients.
        errors = [
            {
                "type": error.get("type", "validation_error"),
                "loc": list(error.get("loc", ())),
                "msg": error.get("msg", "Invalid value."),
            }
            for error in exc.errors()
        ]
        return _error_response(
            422,
            "validation_error",
            "Request validation failed.",
            {"errors": errors},
        )

    @app.middleware("http")
    async def _enforce_safe_origin(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Reject cross-origin browser writes that carry a session cookie.

        SameSite=Lax blocks cross-site POSTs, but same-site cross-origin requests (for
        example from an untrusted subdomain) still include cookies. Requests without
        Origin/Referer (typical CLI/API clients) remain compatible.
        """
        if request.method in _UNSAFE_METHODS:
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            if origin or referer:
                expected = _request_host_and_port(request)
                header = origin or referer
                if not header or not _is_same_origin_header(header, expected):
                    return _error_response(
                        403,
                        "csrf_rejected",
                        "Cross-origin request rejected.",
                    )
        return await call_next(request)

    @app.middleware("http")
    async def _record_metrics(request: Request, call_next):  # type: ignore[no-untyped-def]
        try:
            response = await call_next(request)
        except Exception as exc:
            route = request.scope.get("route")
            path = getattr(route, "path", "unmatched")
            metrics.incr(
                "datasentinel_http_requests_total",
                method=request.method,
                path=path,
                status="500",
            )
            if isinstance(exc, SQLAlchemyError):
                metrics.incr("datasentinel_db_failures_total", component="http")
            raise
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")
        metrics.incr(
            "datasentinel_http_requests_total",
            method=request.method,
            path=path,
            status=str(response.status_code),
        )
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/live")
    async def liveness() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready")
    async def readiness(session: SessionDep) -> dict[str, str]:
        try:
            await session.execute(text("SELECT 1"))
        except Exception as exc:
            metrics.incr("datasentinel_db_failures_total", component="readiness")
            raise HTTPException(status_code=503, detail="Database is not ready.") from exc
        return {"status": "ready", "database": "ok"}

    @app.get("/metrics", response_class=PlainTextResponse)
    async def prometheus_metrics() -> PlainTextResponse:
        return PlainTextResponse(
            metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8"
        )

    app.include_router(api_router)
    return app


app = create_app()
