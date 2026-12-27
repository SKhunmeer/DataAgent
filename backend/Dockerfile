FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS dependencies

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim-bookworm AS runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
RUN groupadd --system --gid 10001 datasentinel \
    && useradd --system --uid 10001 --gid datasentinel --home-dir /app datasentinel

COPY --from=dependencies --chown=datasentinel:datasentinel /app/.venv /app/.venv
COPY --chown=datasentinel:datasentinel alembic.ini ./alembic.ini
COPY --chown=datasentinel:datasentinel alembic ./alembic
COPY --chown=datasentinel:datasentinel app ./app

USER datasentinel
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
