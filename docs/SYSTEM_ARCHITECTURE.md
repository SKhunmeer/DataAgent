# DataSentinel — System Architecture

Status: Draft for review. Version 0.1.

## 1. Overview

DataSentinel is a single backend service, a single frontend app, and a local service set for PostgreSQL and Redis. The backend is a FastAPI application. It runs API routes and background investigation workers in one process set. Redis coordinates background jobs and caches hot data. PostgreSQL is the system of record.

```text
+-------------------+        HTTPS / JSON        +---------------------------+
| Next.js frontend  | <------------------------> | FastAPI backend           |
| (TypeScript)      |                            |  - REST API               |
+-------------------+                            |  - Auth and tenancy       |
                                                 |  - Investigation runner   |
+-------------------+                            |  - Recovery executor      |
| Airflow REST API  | <-------- read/write ------+  - Sandbox manager        |
| (external system) |                            +-------------+-------------+
+-------------------+                                          |
                                                               | SQLAlchemy async
                                                               v
                          +------------------+        +--------------------+
                          | Redis            | <----> | PostgreSQL         |
                          | jobs, cache,     |        | system of record   |
                          | locks, rate limit|        +--------------------+
                          +------------------+
                                                               ^
                                          +--------------------+--------------------+
                                          |                                         |
                                 +------------------+                      +------------------+
                                 | LangSmith (LLM   |                      | OTel collector / |
                                 | traces, evals)   |                      | Prometheus       |
                                 +------------------+                      +------------------+
```

Runtime model for the MVP: one Docker Compose stack on one host. It has `frontend`, `backend`, `postgres`, and `redis`. Docker validation containers are started by the backend on demand.

## 2. Component responsibilities

| Component | Responsibility |
| --- | --- |
| Next.js frontend | Incident list and detail views, fix review, approval actions, audit timeline. |
| FastAPI backend | Auth, REST API, tenant checks, orchestration of investigations, approval gate, recovery execution. |
| Investigation worker | Runs the LangGraph workflow for an incident in the background. |
| Sandbox manager | Starts and stops isolated Docker containers to validate fixes. |
| Recovery executor | Runs approved, allowlisted recovery actions against Airflow. |
| PostgreSQL | Stores all product entities, evidence, sessions, approvals, and audit logs. |
| Redis | Job queue and lease for investigations, short caches, rate limits, distributed locks. |
| Airflow adapter | Small internal module that reads runs, tasks, and logs, and runs allowlisted actions through the Airflow REST API. |
| Observability | OpenTelemetry traces, Prometheus metrics, and LangSmith LLM traces. |

## 3. Backend service architecture

The backend is a modular monolith. Modules are Python packages with clear boundaries. No network calls run between modules.

```text
backend/app/
├── main.py            # FastAPI app factory, middleware, router mounting
├── config.py          # Settings from environment
├── api/               # Route handlers (thin)
├── auth/              # Session auth, user and organization context
├── models/            # SQLAlchemy ORM models
├── services/          # Use cases: incidents, fixes, approvals, recovery
├── agents/            # LangGraph graph, nodes, state schema
├── tools/             # Deterministic evidence tools (read-only)
├── integrations/      # Airflow client, LLM client, LangSmith hooks
├── sandbox/           # Docker validation manager
├── workers/           # Background job consumers
└── observability/     # OTel setup, Prometheus metrics
```

Rules:
- API handlers validate input and call a service. They do not call tools or the LLM directly.
- The agent layer depends on the tools layer, not on the API layer.
- All database access is async SQLAlchemy sessions. Every query for tenant data filters by `organization_id`.
- Long work (investigation, validation, recovery) runs as background jobs, not inside request handlers.

Requests and jobs:
- Command endpoints (create incident, start investigation, request approval, approve fix, run recovery) write state and enqueue a job.
- Read endpoints return plain JSON from PostgreSQL.
- A job has an ID, type, payload, status, attempts, and timestamps. Status and lease ownership (`locked_by`, `locked_at`) are stored in PostgreSQL. Redis holds wake-up signals only.

## 4. PostgreSQL data storage

PostgreSQL stores all durable state. The design is in `DATABASE_DESIGN.md`.

Key properties:
- SQLAlchemy 2.x async engine with asyncpg.
- Alembic controls schema migrations.
- All tenant tables carry `organization_id`.
- JSONB stores flexible payloads: evidence metadata, tool outputs, LangGraph state, diffs.
- Audit records are append-only.
- Large logs are stored as text with size limits, or by reference to the source system, depending on final storage decision (see open decisions).

## 5. Redis usage

Redis is for coordination and speed. It is never the system of record.

| Use | Design |
| --- | --- |
| Background job wake-up | A list of job IDs. Workers block on BLPOP for prompt wake-up, but the PostgreSQL `jobs` table is authoritative and DB polling recovers jobs during Redis outages. |
| Job lease / lock | Stored in PostgreSQL (`locked_by`, `locked_at`), not Redis. Claiming uses `FOR UPDATE SKIP LOCKED` and heartbeats extend `locked_at`. |
| Investigation state lock | `lock:incident:{id}` stops two investigations on the same incident. |
| Cache | Short TTL cache for Airflow metadata (DAG list, run status) and dashboard summaries. |
| Rate limiting | Per-organization request limits on expensive endpoints (investigation start, sandbox validation). |
| Event fan-out | Optional pub/sub or stream for UI live updates. Polling is the MVP default. |

If Redis restarts, no durable data is lost. Jobs are recovered from PostgreSQL by scanning jobs in a queued or stale state.

## 6. Frontend communication with FastAPI

- The Next.js app calls the backend through a thin server-side proxy route. This keeps the session cookie same-origin and hides backend URLs from the browser.
- Authentication: session cookie with `HttpOnly`, `Secure` in production, and `SameSite=Lax`. State-changing requests carrying `Origin` or `Referer` must match the effective `Host` (hostname and effective port); no separate CSRF token is issued. Requests without either header remain accepted for CLI/API clients.
- Proxy assumption: the TLS-terminating reverse proxy must overwrite `Host` with the public hostname before forwarding. Forwarded headers such as `X-Forwarded-Host` are ignored by the origin check. If a proxy passes through an attacker-chosen `Host`, the origin comparison can be satisfied by the attacker; misconfigured proxies are therefore unsafe.
- API style: JSON over REST, versioned under `/api/v1/`.
- Long-running actions return `202 Accepted` with a job ID. The UI polls a job or incident status endpoint every few seconds. Live push (SSE) is a later option.
- Errors use one JSON shape: `{ "error": { "code": "...", "message": "...", "details": {...} } }`.
- The frontend never receives LLM provider keys, Airflow credentials, or database URLs.

Core screens:
1. Incident list, with status and severity.
2. Incident detail: evidence, root causes, proposed fixes, validation results.
3. Approval panel: diff view, risk, validation summary, approve or reject.
4. Recovery status and verification result.
5. Audit timeline.

## 7. External integrations

| Integration | Direction | Protocol | Notes |
| --- | --- | --- | --- |
| Airflow | Read and allowlisted write | REST API | Poll or webhook intake. Adapter module isolates Airflow details. |
| LLM provider (OpenAI-compatible) | Outbound | HTTPS | Called only from agent nodes. Keys from environment. |
| LangSmith | Outbound | HTTPS | Traces LLM calls and graph steps. Optional in local dev. |
| Docker daemon | Local API | Unix socket or TCP | Used by the sandbox manager only. |
| OTel collector / Prometheus | Outbound / scrape | OTLP / HTTP | Metrics and traces. |

Integration rules:
- Each integration is a small client class with explicit timeouts, retry limits, and typed errors.
- Tool credentials are scoped to what the tool needs. The sandbox has no production credentials.
- Secrets stay in environment variables. The database stores references, not secret values.

## 8. Event-driven processing

MVP events are simple domain events. They are written as a job row in PostgreSQL and pushed to Redis.

```text
Airflow failure webhook / manual request
        |
        v
API creates incident (status = new) and job (type = investigate)
        |
        v
Redis queue -> worker takes job, sets lease
        |
        v
LangGraph investigation runs
        |
        +--> evidence tools -> store evidence rows
        +--> root causes -> store investigation results
        +--> fix proposal -> store proposed fix
        +--> sandbox validation -> store validation result
        |
        v
Incident status = awaiting_approval
        |
        v
Human approves -> job (type = recover)
        |
        v
Recovery executor -> Airflow action -> verification job
        |
        v
Incident status = resolved or needs_attention
```

Events (internal):
- `incident.created`, `investigation.started`, `investigation.completed`
- `fix.proposed`, `validation.completed`
- `approval.granted`, `approval.rejected`
- `recovery.started`, `recovery.completed`, `recovery.failed`

Each event writes an audit row in the same transaction that changes state. This avoids a separate message broker and keeps the audit trail exact. Webhooks are accepted only from configured sources and are verified (shared secret or signature).

## 9. Deployment architecture

Local development (Docker Compose):
- `postgres` and `redis` from the existing `compose.yaml`.
- `backend` and `frontend` run as services in the same Compose file or directly with `uv run` and `npm run dev`.
- The backend needs access to the Docker socket to start validation containers. This is a privileged capability and must be limited and documented.

Single-host production for the MVP:
- One small VM or container host.
- Reverse proxy (Caddy or Nginx) with TLS, configured to set the public `Host` header.
- `frontend`, `backend`, `postgres`, `redis` containers.
- Managed PostgreSQL is preferred in production if the host runs the sandbox and app together.
- Sandbox containers run on a dedicated Docker network with no route to production services.

Not used in the MVP: Kubernetes, service mesh, separate worker clusters, multiple microservices. The modular monolith fits one developer and can be split later if load requires it.

## 10. Observability

- **OpenTelemetry:** traces for API requests, jobs, tool calls, and sandbox runs. Propagate trace context into logs.
- **Prometheus:** request latency and count, job queue depth, job failures, LLM latency and token counts, sandbox run duration, recovery outcomes.
- **LangSmith:** traces of graph steps and LLM prompts and outputs. Used for debugging and evaluation.
- **Structured logs:** JSON logs with request ID, job ID, incident ID, and organization ID. No secrets or raw PII in logs.
- **In-process counters (`/metrics`):** `datasentinel_jobs_processed_total{job_type,outcome}` counts completed job attempts; `datasentinel_job_duration_seconds_total{job_type,outcome}` accumulates elapsed execution seconds (not a job count). `outcome` is drawn from a fixed set; `job_type` comes from internal constants, and the registry sanitizes/bounds all label values and caps series. Metric recording is fail-safe and never interrupts job processing.
- **CI schema check:** GitHub Actions runs migrations against a disposable PostgreSQL service and then `alembic check` to fail on model/migration drift.

## 11. Security and safety boundaries

- Multi-tenant isolation by `organization_id` on every query.
- The agent reads evidence through read-only tools. It has no tool that writes to production.
- Generated fixes are data until a human approves them. They run only in the sandbox.
- The sandbox has no production credentials, no production network route, CPU and memory limits, and a hard timeout.
- Recovery uses an allowlist of actions (for example: trigger a specific Airflow DAG run or task instance, apply a stored config patch with rollback data). It never runs free-form generated code.
- Every action and state change is audited.

## 12. Assumptions and open decisions

Assumptions:
- A-1: One backend image runs both API and workers in the MVP.
- A-2: Airflow REST API is available and the adapter needs only a read token plus a limited trigger token.
- A-3: Agent graph state is small enough to persist in PostgreSQL JSONB per session.

Open decisions:
- D-1: Queue mechanism in Redis (list with lease vs. stream with consumer groups) and whether to add a task library such as arq or RQ. Current plan: minimal own job table and lease, no extra framework.
- D-2: Log storage: full log text in PostgreSQL vs. compressed blobs vs. object storage.
- D-3: Docker socket access model for the sandbox manager (socket proxy vs. direct mount).
- D-4: Production hosting target and whether managed PostgreSQL is used.
- D-5: Whether UI live updates use polling only or server-sent events.
- D-6: Exact allowlisted Airflow recovery actions for the MVP.
