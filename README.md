# DataSentinel

DataSentinel is a full-stack AI engineering project.

## Structure

```text
DataSentinel/
├── backend/          # FastAPI service, managed with uv
├── frontend/         # Next.js app (TypeScript, Tailwind CSS)
├── docs/             # Project documentation
├── compose.yaml      # Local PostgreSQL and Redis services
└── .env.example      # Root environment template
```

## Requirements

- Python 3.12+
- uv
- Node.js 20+ and npm
- Docker with Compose

## Setup

1. Copy the environment templates and fill in your values:
   - `.env.example` -> `.env`
   - `backend/.env.example` -> `backend/.env`
   - `frontend/.env.example` -> `frontend/.env.local`
2. Start local services: `docker compose up -d`
3. Install backend dependencies: `cd backend && uv sync`
4. Apply database migrations: `cd backend && uv run alembic upgrade head`
5. Run the backend: `cd backend && uv run uvicorn app.main:app --reload`
6. Install frontend dependencies: `cd frontend && npm install`
7. Run the frontend: `cd frontend && npm run dev`

## Authentication

The backend uses database-backed sessions. A random session token is stored in an
HttpOnly, SameSite=Lax cookie. Only the SHA-256 hash of the token is stored in the
`sessions` table. Passwords are hashed with Argon2.

### Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/v1/auth/register` | Create a user, an organization, an `owner` membership, and a session. |
| `POST` | `/api/v1/auth/login` | Verify email and password and start a session. |
| `POST` | `/api/v1/auth/logout` | Revoke the current session and clear the cookie. |
| `GET` | `/api/v1/auth/me` | Return the current user, organization, and role. |

Register body: `email`, `password` (at least 12 characters), `display_name`,
`organization_name`. Login body: `email`, `password`.

Error responses use one shape:
`{"error": {"code": "...", "message": "...", "details": {...}}}`.

### Tenant isolation

Reusable dependencies live in `backend/app/auth/dependencies.py`:
- `get_current_context` / `CurrentContext` resolves the session, user, and
  organization membership. Missing or invalid sessions get `401`.
- `require_roles("owner", "admin")` returns `403` when the membership role is not
  allowed.

Tenant-scoped queries use `backend/app/services/tenant.py`. Lookups filter by
`organization_id` and return `404` for resources in another organization, so the
API does not reveal that the resource exists.

## Pipelines and runs

Pipeline registration and Airflow run ingestion live under `/api/v1/pipelines`.
Owners and admins can write; any member of the organization can read.

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/v1/pipelines` | Register a pipeline and its task definitions. |
| `GET` | `/api/v1/pipelines` | List pipelines for the current organization. |
| `GET` | `/api/v1/pipelines/{pipeline_id}` | Return a pipeline with its tasks and a topological task order. |
| `POST` | `/api/v1/pipelines/{pipeline_id}/runs` | Record or refresh a pipeline run with optional task runs. |
| `GET` | `/api/v1/pipelines/{pipeline_id}/runs/{run_id}` | Return a run with its task runs. |

Task definitions are validated on registration. Duplicate task IDs, unknown
dependencies, and dependency cycles fail with `422`. A pipeline allows one active
(`queued` or `running`) run at a time, enforced by a partial unique index;
a second active run gets `409 active_run_exists`. Sending an existing
`external_run_id` again updates that run and its task runs.

## Background jobs

The `jobs` table is the source of truth for background work. `POST` handlers add a
job to a request, commit, and call `enqueue_job_safely` to push the job ID to the
Redis list. The worker in `backend/app/workers/runner.py` polls PostgreSQL with
`FOR UPDATE SKIP LOCKED`, uses `locked_at` plus `JOB_LEASE_SECONDS` as the lease,
and takes over jobs whose lease expired. Failed jobs retry with backoff until
`max_attempts`. The worker starts with the FastAPI lifespan when `WORKER_ENABLED`
is true. Job handlers are registered in `app/workers/runner.py`.

## Metrics

`GET /metrics` returns Prometheus text with in-process counters:
`datasentinel_http_requests_total` for requests and
`datasentinel_jobs_claimed_total`, `datasentinel_jobs_succeeded_total`,
`datasentinel_jobs_retried_total`, `datasentinel_jobs_failed_total` for jobs.

### Tests

```bash
cd backend
uv run pytest -q
uv run ruff check app tests alembic
```

The tests create a fresh `<database>_test` database, run all Alembic migrations
against it, and drop it after the run. The PostgreSQL server from `compose.yaml`
must be running.
