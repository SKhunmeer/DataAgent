# Frontend–backend integration audit

Date: 2026-12-31. Scope: existing Next.js console (`frontend/`) and FastAPI/worker
backend (`backend/`). This document records the pre-change inventory, the defects
fixed in this phase, and gaps that remain. It does not claim production readiness.

## API contract inventory

| Frontend operation | Backend endpoint | Contract after this phase |
| --- | --- | --- |
| Restore session on load, show role | `GET /api/v1/auth/me` | `AuthResponse` (`user`, `organization`, `role`, `expires_at`); `401` clears local auth without a global expiry event. |
| Register workspace | `POST /api/v1/auth/register` | `email`, `password` (12+), `display_name`, `organization_name` -> `201` `AuthResponse`; `409` email conflict, `422` validation details. |
| Sign in | `POST /api/v1/auth/login` | `email`, `password` -> `200` `AuthResponse`; `401 invalid_credentials` is shown as bad credentials, not session expiry. |
| Sign out | `POST /api/v1/auth/logout` | `204`; an already-expired session (`401`) still clears local auth. |
| List pipelines | `GET /api/v1/pipelines` | `PipelineOut[]`; read allowed for all members. |
| Register pipeline | `POST /api/v1/pipelines` | `PipelineCreateRequest` -> `201 PipelineOut`; write hidden for read-only roles. |
| List incidents with pagination | `GET /api/v1/incidents?limit=&offset=` | `IncidentPage` (`items`, `total`, `limit`, `offset`); UI uses `total` and prev/next controls. |
| Create incident | `POST /api/v1/incidents` | `IncidentCreateRequest` -> `201 IncidentOut`; duplicate active incident may return the existing record; write hidden for read-only roles. |
| Load incident detail | `GET /api/v1/incidents/{id}` | `IncidentDetailOut` including `evidence[]`; tenant-scoped `404` for other tenants. |
| Change incident status | `POST /api/v1/incidents/{id}/status` | Allowed transitions only; UI offers buttons from `allowedNextStatuses` and mirrors backend error messages. |
| Attach evidence | `POST /api/v1/incidents/{id}/evidence` | `EvidenceCreateRequest` -> `201`; write hidden for read-only roles. |
| Start investigation | `POST /api/v1/incidents/{id}/investigations` | `202 JobOut` (`status=queued`); active duplicate returns existing job; safe fields only. |
| Poll investigation job | `GET /api/v1/jobs/{job_id}` | `JobOut`; tenant-scoped `404`. UI polls every 1.5 s, stops on `succeeded`/`failed`, backs off and stops after repeated transient errors. |
| Restore latest job | `GET /api/v1/incidents/{id}/investigation-job` | `JobOut | null`; resumes progress UI when an incident is selected. |
| List saved results | `GET /api/v1/incidents/{id}/investigations` | `InvestigationResult[]`, newest first; displayed with evidence mapping and knowledge citations. |
| List knowledge documents | `GET /api/v1/knowledge-documents?limit=100` | `KnowledgeDocumentPage` with `total`; read allowed for all members. |
| Create knowledge document | `POST /api/v1/knowledge-documents` | Ingest document; write hidden for read-only roles. |
| Delete knowledge document | `DELETE /api/v1/knowledge-documents/{id}` | `204`; wired to a destructive action with confirmation, owners/admins only. |

Backend routes that exist but are not exposed in the console (intentional or
deferred): synchronous `POST /incidents/{id}/investigate` (kept for backwards
compatibility), pipeline detail/run ingestion, incident detail update/delete,
knowledge chunk inspection (`GET /knowledge-documents/{id}`), audit log browsing,
and metrics endpoint (Prometheus, not UI).

## Initial findings and defects fixed

1. **Investigation used a long synchronous request.** `IncidentsPanel` called
   `POST /incidents/{id}/investigate` and waited for the model workflow. There was
   no persisted investigation job, no job status endpoint, no queued/running UI
   state, and no way to restore an in-flight investigation after refresh.
   - Added `investigate` job handler, `POST /incidents/{id}/investigations`
     (202), `GET /jobs/{id}`, and `GET /incidents/{id}/investigation-job`.
   - The handler persists the structured result, audits completion, and makes a
     failed investigation result a permanent job failure. Abstention is a
     successful job with `abstained=true`.
   - The UI starts the job, disables duplicate starts while queued/running,
     polls with bounded retries, stops at terminal states, and refreshes history.
2. **Evidence claims showed raw UUIDs and no supporting context.** The result
   view listed cited evidence IDs only, ignored `knowledge_claims`, and did not
   show knowledge source references or section/location data.
   - `InvestigationView` now receives the incident evidence, maps cited IDs to
     real evidence titles/types/sources/excerpts, flags unknown IDs, separates
     model-generated root causes from evidence, and renders knowledge claims and
     retrieved knowledge with `source_reference`, version, rank, section path and
     location. Cards state that historical knowledge is not proof about the
     current incident.
3. **Incident lifecycle was incomplete in the UI.** Backend statuses beyond
   `new`/`investigating` had no badge styles; there was no status-change action;
   list `total` was ignored; selecting a new incident could leave stale detail
   visible while loading; there was no loading/empty state handling.
   - Added badge styles for all backend statuses, allowed-transition status
     buttons (owners/admins), pagination controls, loading/empty states, and a
     selection sequence guard that clears stale detail and ignores stale
     responses.
4. **Session expiry was only text.** A `401` on a protected request showed an
   error but left the authenticated UI mounted; logout could fail on an expired
   session.
   - `apiFetch` keeps the backend error envelope, adds timeout/network handling,
     and dispatches `AUTH_EXPIRED_EVENT` for protected `401` responses (not
     `/auth/login`, `/auth/register`, `/auth/me`). The app clears auth, shows a
     re-login notice, and ignores a `401` from logout. Session boot has loading,
     error and retry states.
5. **Read-only roles saw write forms.** All members saw pipeline, incident,
   evidence and knowledge write controls even though the backend restricts them
   to owners/admins.
   - Write forms/buttons are hidden for non-owner/admin roles with a short
     read-only note. Investigation remains available to all members to match the
     backend. Delete knowledge was wired with confirmation.
6. **Error handling was uneven.** No generic safe `500` envelope existed, JSON
   parsing assumed JSON success bodies, and frontend messages for validation,
   auth, permission, missing, conflict, rate limit, server and network errors
   were incomplete.
   - Added a generic backend exception handler that returns a safe
     `internal_error` envelope and logs server-side.
   - `apiFetch` handles `204`, non-JSON bodies, timeouts and network failures;
     `errorMessage` maps status/codes to concise messages without exposing stack
     traces or tokens.
7. **No frontend tests.** Added Node `node:test` tests for API/error/auth-expiry
   behavior and status/job helpers. No new runtime dependencies were added.

## Verification performed

| Check | Result |
| --- | --- |
| Backend full pytest (`cd backend && uv run python -m pytest -q`) | 245 passed |
| Backend new focused tests (`test_investigation_jobs_api.py`, `test_http_error_envelope.py`) | 4 passed |
| Ruff lint | Passed |
| Ruff format check | Passed (142 files) |
| Alembic check | No new upgrade operations detected |
| Frontend tests (`npm test`) | 10 passed |
| Frontend lint (`npm run lint`) | Passed |
| Frontend type check (`npx tsc --noEmit`) | Passed |
| Frontend production build (`npm run build`) | Passed |
| Live smoke through Next proxy and a fresh backend + worker | Register, `/auth/me`, pipeline, incident create, status change, evidence attach, async investigate (`202`), job polling to terminal failure (`provider_unavailable`; no API key), saved result history, latest job, and unauthenticated proxy `401` all checked with curl. |

The live smoke used the local PostgreSQL database and created one smoke
organization; the provider was intentionally unconfigured, so the investigation
correctly ended as a structured failed result rather than a simulated success.

## Remaining gaps and limitations

- **No real provider verification in this phase.** With `OPENAI_API_KEY` empty,
  the worker reaches the controlled failure path (`provider_unavailable`). A
  successful model-backed investigation, abstention with real retrieval, and
  citation quality were tested only with existing backend test doubles, not a
  live provider.
- **Polling only.** Status updates use a 1.5-second poll of `GET /jobs/{id}`.
  WebSockets/SSE were not added; polling stops on terminal states and after five
  consecutive transient failures, and does not poll once the session expires.
- **No cancellation.** Backend job states are `queued`, `running`, `succeeded`,
  `failed`; the UI does not offer cancellation because the backend does not
  support it.
- **No browser/UI automation.** Frontend tests cover API client and workflow
  helpers, not rendered DOM interaction. The UI was built and type-checked, and
  the live API workflow was exercised via curl through the proxy, but no browser
  click-through or visual review was performed.
- **Unconnected backend endpoints.** Pipeline run ingestion, pipeline detail,
  knowledge chunk inspection, audit browsing and incident edit/delete are not
  exposed in the console. They were outside the essential workflow completed
  here.
- **Existing local environment note.** The README's `uv run uvicorn` command can
  resolve a global uvicorn outside the project environment on this machine; the
  active project environment works with `uv run python -m uvicorn`. This is a
  local environment issue, not an application code defect, and was left
  unchanged.
