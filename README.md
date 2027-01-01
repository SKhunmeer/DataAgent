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

The Next.js app is an incident-investigation console. Browser calls go to
same-origin `/api/v1/*` routes in `frontend/app/api/[...path]/route.ts`, which
forward cookies to `BACKEND_URL` and drop the browser `Origin` header so the
backend's same-origin CSRF check still applies to browser writes.

- Sign in or create a workspace (user, organization, owner membership).
  Sessions are restored from `/auth/me` on page load; a `401` on a protected
  call clears the session and shows a sign-in notice.
- Register pipelines and inspect them (owners/admins only).
- Create incidents, attach evidence, change incident status through the allowed
  transitions, and start investigations (write actions are hidden for read-only
  members; any member can start an investigation).
- Investigations run as background jobs: the UI submits
  `POST /incidents/{id}/investigations` (`202`), then polls
  `GET /jobs/{job_id}` every 1.5 seconds until a terminal status (`succeeded` or
  `failed`). It restores the latest job on incident selection from
  `GET /incidents/{id}/investigation-job`. Repeated active requests return the
  existing job instead of creating duplicates.
- Read investigation results: grounding status, ranked causes, localization,
  downstream impact, evidence claims with cited incident evidence excerpts,
  historical knowledge citations with source reference/version/section/location,
  limitations and error categories. Model explanations are clearly separated
  from verified incident evidence; unknown citation IDs are flagged.
- Review saved investigation history per incident.
- Ingest, list and delete tenant knowledge documents (RAG) (owners/admins only).

Errors from the backend envelope (`{"error": {...}}`) are shown in the UI with
clear messages for validation, auth, permission, missing, conflict, rate-limit,
server and network/timeout failures. The browser never receives the session
token: it is stored only in an HttpOnly cookie.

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

### Incidents and investigation jobs

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/v1/incidents` | List organization incidents (`limit`, `offset`). |
| `POST` | `/api/v1/incidents` | Create an incident for a pipeline (owners/admins). |
| `GET` | `/api/v1/incidents/{incident_id}` | Return an incident with its evidence. |
| `POST` | `/api/v1/incidents/{incident_id}/evidence` | Attach evidence (owners/admins). |
| `POST` | `/api/v1/incidents/{incident_id}/status` | Apply an allowed lifecycle transition (owners/admins). |
| `POST` | `/api/v1/incidents/{incident_id}/investigations` | Queue an investigation job; returns `202` `JobOut`. Active duplicate requests return the existing job. |
| `GET` | `/api/v1/incidents/{incident_id}/investigation-job` | Return the latest investigation job for the incident, or `null`. |
| `GET` | `/api/v1/incidents/{incident_id}/investigations` | Return saved investigation results, newest first. |
| `GET` | `/api/v1/jobs/{job_id}` | Return a tenant-scoped background job status. |
| `POST` | `/api/v1/incidents/{incident_id}/investigate` | Synchronous investigation endpoint kept for backwards compatibility; the web UI uses the job endpoint. |

`JobOut` exposes only safe fields: id, type, status (`queued`, `running`,
`succeeded`, `failed`), incident_id, attempts/max_attempts, last_error, run_after
and timestamps. Job payloads stay internal. The investigation handler persists the
structured result, audits completion, and treats a failed investigation result as
a permanent failure so the worker does not retry it. An abstention is a successful
job with `abstained=true`. Cancellation is not a supported job state.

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

The current RAG benchmark is `rag-v5` under
`backend/app/rag/evaluation/datasets/v5/retrieval.json`: **99 documents, 163
queries, 115 development and 48 held-out queries, 187 rationale-backed
relevance labels, 10 unanswerable queries**. It keeps the 100 `rag-v4` queries
and adds 63 stress queries: 8 long incident-style, 7 noisy-context, 7
paraphrased, 7 no-error-code, 7 similar-but-incorrect, 8 unanswerable, 5
ambiguous, 7 identifier-heavy and 7 multi-document. Each label has a grade
(3/2/1), document ID and rationale. Older datasets `rag-v1` through `rag-v4`
and their saved reports remain unchanged as baselines.

Six strategies use identical queries, labels and settings: `dense` (exact
cosine), `sparse` (PostgreSQL full-text), `hybrid` (dense + sparse + RRF),
`hybrid_reranked` (hybrid + reranker), `hybrid_mmr` (hybrid + MMR), and
`hybrid_reranked_mmr` (hybrid + reranker + MMR). Each report records the
components actually executed per strategy and per query.

Measured results (`rag-v5`, PostgreSQL production path, `top_k=5`,
`deterministic-test-hash-v1-128d` embedding and `deterministic-test-reranker-v1`
reranker doubles). Development split (115 queries):

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | Insuff acc | Mean ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.198 | 0.841 | 0.821 | 0.819 | 0.896 | 0.930 | 10.58 | 14.38 |
| sparse | 0.205 | 0.857 | 0.878 | 0.861 | 0.896 | 0.974 | 26.35 | 71.56 |
| hybrid | 0.207 | 0.865 | 0.881 | 0.871 | 0.913 | 0.930 | 28.83 | 78.11 |
| hybrid_reranked | 0.210 | 0.878 | 0.893 | 0.883 | 0.922 | 0.930 | 37.55 | 80.62 |
| hybrid_mmr | 0.205 | 0.861 | 0.878 | 0.863 | 0.913 | 0.930 | 42.81 | 95.99 |
| hybrid_reranked_mmr | 0.210 | 0.878 | 0.893 | 0.883 | 0.922 | 0.930 | 32.14 | 60.44 |

Held-out split (48 queries):

| Strategy | P@5 | R@5 | MRR | nDCG@5 | Hit@5 | Insuff acc | Mean ms | P95 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| dense | 0.208 | 0.885 | 0.831 | 0.840 | 0.917 | 0.958 | 10.12 | 21.47 |
| sparse | 0.208 | 0.885 | 0.896 | 0.891 | 0.917 | 0.958 | 25.32 | 56.56 |
| hybrid | 0.208 | 0.885 | 0.896 | 0.887 | 0.917 | 0.958 | 27.91 | 67.19 |
| hybrid_reranked | 0.208 | 0.885 | 0.906 | 0.892 | 0.917 | 0.958 | 37.08 | 100.41 |
| hybrid_mmr | 0.204 | 0.875 | 0.892 | 0.872 | 0.917 | 0.958 | 41.17 | 98.10 |
| hybrid_reranked_mmr | 0.208 | 0.885 | 0.906 | 0.892 | 0.917 | 0.958 | 35.14 | 87.17 |

Tenant-filter correctness is `1.000` for all strategies. `hybrid_reranked_mmr`
matches `hybrid_reranked` at rounded precision only: MMR ran and changed
rankings on 69 of 163 queries, changing per-query nDCG@5 on 4 queries and
overall exact nDCG@5 from `0.885613` to `0.885569`. Latency is one-machine
wall-clock time and varies between runs.

```bash
cd backend
# Stable report (byte-for-byte reproducible with fixed timestamp)
uv run python -m app.rag.evaluation.runner --mode postgres \
  --dataset app/rag/evaluation/datasets/v5/retrieval.json \
  --output ../evals/reports/rag-v5-postgres.json \
  --summary ../evals/reports/rag-v5-postgres-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z

# Report with wall-clock retrieval latency
uv run python -m app.rag.evaluation.runner --mode postgres --measure-latency \
  --dataset app/rag/evaluation/datasets/v5/retrieval.json \
  --output ../evals/reports/rag-v5-postgres-latency.json \
  --summary ../evals/reports/rag-v5-postgres-latency-summary.txt \
  --evaluated-at 2026-01-01T00:00:00Z
```

Saved reports are in `evals/reports/`, including `rag-v5-report.md`,
`rag-v5-postgres.json`, and `rag-v5-postgres-latency.json`. Reports record the
dataset version, evaluator version, retrieval configuration, embedding/reranker
implementation, strategy component traces, per-query results, and execution
environment (Python version, system, machine).

These are synthetic, small-corpus results from deterministic test doubles. They
**do not** measure live semantic embedding quality or production retrieval
quality, and the hash embedder is not a semantic model. For a resume, safe
claims are limited to the reproducible synthetic benchmark size, split results,
strategy comparison and tenant-filter metric stated above; do not claim
production-ready RAG or semantic retrieval quality. See
[docs/rag/evaluation.md](docs/rag/evaluation.md) for the full dataset
composition, metric definitions, component traces, interpretation and
limitations. Investigation evaluation (root-cause identity, evidence
attribution, abstention) is separate and documented in
[docs/evaluation/methodology.md](docs/evaluation/methodology.md); it requires
no API key for the offline suite.

### Tests

```bash
cd backend
uv run python -m pytest -q
uv run ruff check app tests alembic
uv run ruff format --check .
cd ../frontend && npm test && npm run lint && npx tsc --noEmit && npm run build
```

The backend tests create a fresh `<database>_test` database, run all Alembic
migrations against it, and drop it after the run. The PostgreSQL server from
`compose.yaml` must be running. LLM calls are mocked; no paid API key is needed
for the default test suite. Frontend tests compile `lib/api.ts` and
`lib/workflows.ts` with `tsc -p tsconfig.test.json` and run them with Node's
built-in test runner; no extra packages are required.

See [docs/integration-audit.md](docs/integration-audit.md) for the frontend–backend
endpoint inventory, fixed integration defects and remaining gaps.
