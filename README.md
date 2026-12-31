# DataSentinel

DataSentinel is a full-stack AI engineering project.

## Structure

```text
DataSentinel/
├── backend/          # FastAPI service, managed with uv
├── frontend/         # Next.js app (TypeScript, Tailwind CSS)
├── docs/             # Project documentation
├── evals/            # Investigation evaluation fixtures and saved RAG reports
├── compose.yaml      # Local PostgreSQL (pgvector image) and Redis services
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
     (`BACKEND_URL` is the backend origin used by the Next.js proxy; default
     `http://127.0.0.1:8000`.)
2. Start local services: `docker compose up -d`
3. Install backend dependencies: `cd backend && uv sync`
4. Apply database migrations: `cd backend && uv run alembic upgrade head`
5. Run the backend: `cd backend && uv run uvicorn app.main:app --reload`
6. Install frontend dependencies: `cd frontend && npm install`
7. Run the frontend: `cd frontend && npm run dev`
8. Optional: run a standalone worker: `cd backend && uv run python -m app.worker_process`
   (the API process also starts the worker when `WORKER_ENABLED=true`; set
   `WORKER_ENABLED=false` only for the API process when a separate worker runs.)

## Web app

The Next.js app is a working incident-investigation console. Browser calls go to
same-origin `/api/v1/*` routes in `frontend/app/api/[...path]/route.ts`, which
forward cookies to `BACKEND_URL` and drop the browser `Origin` header so the
backend's same-origin CSRF check still applies to browser writes.

- Sign in or create a workspace (user, organization, owner membership).
- Register pipelines and inspect them.
- Create incidents, attach evidence, and run investigations.
- Read investigation results: grounding status, ranked causes, localization,
  downstream impact, evidence claims with cited IDs, historical knowledge
  citations, limitations and error categories.
- Review saved investigation history per incident.
- Ingest and list tenant knowledge documents (RAG).

Errors from the backend envelope (`{"error": {...}}`) are shown in the UI. The
browser never receives the session token: it is stored only in an HttpOnly
cookie.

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

For container deployments, `compose.yaml` runs the worker as its own service:

```bash
cd backend
uv run python -m app.worker_process
```

The standalone entry point `app/worker_process.py` handles SIGINT/SIGTERM,
stops claiming new work, then exits. Redis is only a wake-up signal; if Redis is
unavailable the worker falls back to PostgreSQL polling.

## Metrics

`GET /metrics` returns Prometheus text with in-process counters:
`datasentinel_http_requests_total` for requests and
`datasentinel_jobs_claimed_total`, `datasentinel_jobs_succeeded_total`,
`datasentinel_jobs_retried_total`, `datasentinel_jobs_failed_total` for jobs.

## Retrieval-augmented knowledge (RAG)

RAG is optional and disabled by default (`RAG_ENABLED=false`). When enabled it
ingests tenant-owned runbooks, schemas, contracts and troubleshooting guides,
chunks them parent/child, redacts credential-shaped text, and retrieves
historical context with sparse PostgreSQL full-text search, dense cosine
ranking, reciprocal-rank fusion, optional HTTP reranking, duplicate suppression,
MMR and parent-context expansion. Retrieved material is historical context, not
proof about the current run. Sparse retrieval works without embedding
credentials; dense retrieval requires a configured embedding model/key.

Vectors are stored as JSONB with an exact, tenant-filtered, keyset-paged cosine
scan. `RAG_VECTOR_BACKEND=pgvector` is a reserved setting; a pgvector-backed
retrieval path is **not implemented** and must not be claimed. See
[docs/rag/architecture.md](docs/rag/architecture.md).

## Evaluation

The RAG benchmark has four reproducible datasets under
`backend/app/rag/evaluation/datasets/`: `rag-v1` (11 queries, development
baseline), `rag-v2` (14 queries, original expanded baseline), `rag-v3` (13
queries, earlier held-out set) and `rag-v4` (100 queries, 99 documents, 70
development / 30 held-out). `rag-v4` covers 10 categories with 120 graded,
rationale-backed labels and two unanswerable queries. Five strategies are
compared on identical queries, labels and settings: dense, sparse (keyword),
hybrid, hybrid with deterministic reranking, and hybrid with reranking and MMR.
Saved reports are in `evals/reports/`, including
`evals/reports/rag-v4-report.md`.

```bash
cd backend
# Complete rag-v4 evaluation with latency
uv run python -m app.rag.evaluation.runner --mode postgres --measure-latency \
  --dataset app/rag/evaluation/datasets/v4/retrieval.json \
  --output ../evals/reports/rag-v4-postgres-latency.json \
  --summary ../evals/reports/rag-v4-postgres-latency-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z

# Original 14-query rag-v2 baseline (unchanged)
uv run python -m app.rag.evaluation.runner --mode postgres \
  --dataset app/rag/evaluation/datasets/v2/retrieval.json \
  --output /tmp/rag-v2-postgres.json \
  --evaluated-at 2026-01-01T00:00:00Z
```

On `rag-v4`, PostgreSQL sparse retrieval reaches Recall@5 `0.905` and nDCG@5
`0.935` overall; held-out results are Recall@5 `0.917` and nDCG@5 `0.958`
(30 queries). On the original `rag-v2` baseline, sparse retrieval remains
Recall@5 `0.857` and nDCG@5 `0.818` (the previously reported `0.86` / `0.82`).
These are synthetic, small-corpus results from test-only embedding/reranking
doubles; they do not establish production retrieval quality. See
[docs/rag/evaluation.md](docs/rag/evaluation.md) for the dataset map, metrics,
per-query weak cases and limitations. Investigation evaluation (root-cause
identity, evidence attribution, abstention) is separate and documented in
[docs/evaluation/methodology.md](docs/evaluation/methodology.md); it requires
no API key for the offline suite.

### Tests

```bash
cd backend
uv run python -m pytest -q
uv run ruff check app tests alembic
uv run ruff format --check .
cd ../frontend && npm run lint && npx tsc --noEmit && npm run build
```

The backend tests create a fresh `<database>_test` database, run all Alembic
migrations against it, and drop it after the run. The PostgreSQL server from
`compose.yaml` must be running. LLM calls are mocked; no paid API key is needed
for the default test suite.
