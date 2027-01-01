# DataAgent frontend

Next.js App Router console for **DataAgent**, an AI-assisted data pipeline incident investigation platform. The UI connects to the existing DataAgent backend APIs for authentication, pipelines, incidents, evidence, investigations, jobs, and knowledge management. The RAG evaluation view reads saved benchmark reports from the repository.

## Requirements

- Node.js 20+ and npm
- A running DataAgent backend (see the root `README.md`)

## Setup

1. Start the backend on `http://127.0.0.1:8000` (default local setup).
2. Create `frontend/.env.local` if you need to override defaults:

```bash
cp .env.example .env.local
```

Environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `BACKEND_URL` | `http://127.0.0.1:8000` | Server-side backend origin used by the Next.js proxy at `/api/*`. Never exposed to the browser. |
| `RAG_EVALUATION_REPORT_PATH` | `evals/reports/rag-v5-postgres-latency.json` | Optional override for the saved RAG evaluation report JSON read by `/api/rag-evaluation`. |
| `RAG_EVALUATION_DATASET_PATH` | `backend/app/rag/evaluation/datasets/v5/retrieval.json` | Optional override for the matching dataset JSON used to display document, query, split, and label counts. |

3. Install and run:

```bash
npm install
npm run dev
```

Open `http://localhost:3000`. Browser API requests use same-origin `/api/v1/*`, which `app/api/[...path]/route.ts` proxies to the backend while forwarding cookies and stripping cross-origin browser headers. The RAG evaluation report is served by the same-origin route `app/api/rag-evaluation/route.ts`.

## Application features

- **Application shell** — responsive sidebar navigation, workspace and role context, page breadcrumbs, user profile controls, and mobile drawer.
- **Overview** — real workspace counts and lists from pipeline, incident, linked run, and knowledge APIs. No hardcoded metrics or synthetic activity.
- **Pipelines** — search/filter registered pipelines, register new pipelines (owner/admin), inspect metadata and task graph, inspect incident-linked executions via `GET /pipelines/{id}/runs/{run_id}`, and open associated incidents.
- **Incidents** — backend-filtered list by status, severity, and pipeline with pagination; create incidents (owner/admin); manage lifecycle transitions; attach evidence; and inspect linked pipeline runs.
- **AI investigations** — start background investigation jobs, poll `GET /jobs/{job_id}`, review saved investigation history, and clearly separate model-generated conclusions from verified incident evidence and historical knowledge. Abstention and insufficient-evidence states are explicit.
- **Knowledge & RAG** — paginated document management with ingestion status, add/delete controls (owner/admin), document inspection, and paginated indexed chunk viewer with section paths and locations.
- **RAG evaluation** — displays the saved benchmark report directly: dataset version and counts, development/held-out splits, all six retrieval strategies, P@5, R@5, MRR, nDCG@5, Hit@5, insufficient-information accuracy, mean/P95 latency, configuration, failed/weak query IDs, and execution environment. The page explicitly distinguishes synthetic deterministic evaluation from real-provider semantic evaluation based on the report fields.

## API integration

All backend calls live in `lib/resources.ts` and use `apiFetch` from `lib/api.ts` (same-origin credentials, timeout, backend error envelope, and expired-session event handling). Components do not construct backend URLs directly.

Integrated backend routes:

- `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`
- `GET /api/v1/pipelines`, `POST /api/v1/pipelines`, `GET /api/v1/pipelines/{id}`, `POST /api/v1/pipelines/{id}/runs`, `GET /api/v1/pipelines/{id}/runs/{run_id}`
- `GET /api/v1/incidents` (status, severity, pipeline, pagination), `POST /api/v1/incidents`, `GET /api/v1/incidents/{id}`, `POST /api/v1/incidents/{id}/status`, `POST /api/v1/incidents/{id}/evidence`, `POST /api/v1/incidents/{id}/investigations`, `GET /api/v1/incidents/{id}/investigation-job`, `GET /api/v1/incidents/{id}/investigations`, `GET /api/v1/incidents/{id}/investigations/{investigation_id}`
- `GET /api/v1/jobs/{job_id}`
- `GET /api/v1/knowledge-documents`, `POST /api/v1/knowledge-documents`, `GET /api/v1/knowledge-documents/{id}`, `DELETE /api/v1/knowledge-documents/{id}`

The frontend does not add or invent backend endpoints. Where the backend does not expose a global pipeline-run listing, the UI shows only runs linked to actual incidents and labels that limitation. Recommendations/suggested actions are not shown as a separate section because the current investigation response contract does not include them; missing-information fields provided by the model are shown in the investigation view.

## Authentication and permissions

- Sessions are HttpOnly-cookie based; the browser never stores or logs tokens.
- Protected `401` responses clear local auth and show a sign-in notice. Invalid login credentials show a specific message and do not trigger that notice.
- Owner/admin write controls create/update pipelines, incidents, evidence, status changes, and knowledge documents. Other workspace roles are read-only for these actions and can still start investigations.
- Investigation result citations are checked against incident evidence and retrieved knowledge; unrecognized references are called out instead of being presented as valid.
- No secrets or backend-only configuration are exposed to client code.

## RAG evaluation data notes

- There is no backend evaluation API; the dashboard reads the saved report via `/api/rag-evaluation`. No metrics are hardcoded in components and no evaluation is started by the page.
- The current `rag-v5` report uses deterministic synthetic test doubles (`deterministic-test-hash-v1-128d` embeddings and `deterministic-test-reranker-v1`). The UI labels those results as synthetic regression data, not live semantic retrieval quality.
- If the report file is missing, the evaluation page shows an explicit unavailable state instead of placeholder metrics.
- For deployments that only ship the `frontend/` directory, set `RAG_EVALUATION_REPORT_PATH` (and optionally `RAG_EVALUATION_DATASET_PATH`) to absolute paths available at runtime.

## Development commands

```bash
npm run dev       # Start Next.js dev server
npm run lint      # ESLint (Next.js core-web-vitals + TypeScript rules)
npx tsc --noEmit  # Strict TypeScript check
npm test          # Node test runner over compiled API/workflow/evaluation tests
npm run build     # Production build
```

`npm test` compiles with `tsc -p tsconfig.test.json` and runs Node's built-in test runner. There are no additional test dependencies. Compiled test output goes to `.test-dist/` (git-ignored).

## Behavior details

- Incident investigations run as background jobs. The UI submits `POST /incidents/{id}/investigations`, polls `GET /jobs/{job_id}` every 1.5s until `succeeded`/`failed`, restores the latest job on incident selection, and disables duplicate starts while a job is active.
- Pagination follows the backend `limit`/`offset` contract for incidents and knowledge documents. Pipeline search/filter is client-side because the pipelines endpoint returns the workspace list without query parameters.
- All user-facing branding uses DataAgent. The internal auth-expired event name remains unchanged for compatibility with existing tests.
