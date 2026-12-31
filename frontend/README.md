# DataSentinel frontend

Next.js App Router console for DataSentinel incident investigation.

## Run

1. Start the backend on `http://127.0.0.1:8000` (see the root `README.md`).
2. Optional: set `BACKEND_URL` in `frontend/.env.local` if the backend runs
   elsewhere.
3. Install and start:

```bash
npm install
npm run dev
```

Open `http://localhost:3000`. Browser requests go to same-origin `/api/v1/*`,
which `app/api/[...path]/route.ts` proxies to the backend while forwarding
cookies and applying the proxy's header handling.

## Checks

```bash
npm test          # Node test runner over compiled API/workflow tests
npm run lint
npx tsc --noEmit
npm run build
```

`npm test` uses `tsc -p tsconfig.test.json` and Node's built-in test runner.
There are no extra test dependencies. `tsconfig.test.json` emits to
`.test-dist/` (git-ignored).

## Behavior

- Sessions are HttpOnly-cookie based; the browser never stores or logs tokens.
- Protected `401` responses clear local auth and show a sign-in notice. Invalid
  login credentials show a specific message and do not trigger that notice.
- Incident investigations run as background jobs. The UI submits
  `POST /incidents/{id}/investigations`, polls `GET /jobs/{job_id}` every 1.5s
  until `succeeded`/`failed`, restores the latest job on incident selection, and
  disables duplicate starts while a job is active.
- Write controls are hidden for non-owner/admin roles. Any organization member
  can start an investigation.
- Investigation results map cited evidence IDs to evidence attached to the
  incident and label model explanations separately from verified evidence and
  historical knowledge.
