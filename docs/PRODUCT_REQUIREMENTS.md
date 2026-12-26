# DataSentinel — Product Requirements

Status: Draft for review. Version 0.1. No features are implemented yet.

## 1. Problem statement

Data pipelines fail often. Common failures are late data, schema changes, broken upstream sources, bad SQL, and configuration errors. When a pipeline fails, the on-call data engineer must:

1. Find the failed run and read the logs.
2. Compare the current schema and lineage with previous versions.
3. Form a root-cause hypothesis.
4. Write a fix.
5. Test the fix without touching production data.
6. Get approval and apply the fix.
7. Confirm the pipeline recovers.

This work is slow, repetitive, and depends on deep context that is spread across tools. Logs, schema history, lineage, and run history usually live in different systems.

DataSentinel reduces this work. It is an autonomous investigation and recovery platform for data pipelines. It collects evidence, finds root causes, proposes fixes, validates fixes in an isolated sandbox, asks a human for approval, and then applies the approved recovery action.

## 2. Target users

| User | Primary need |
| --- | --- |
| Data engineer / platform engineer | Find and fix pipeline failures faster with evidence. |
| Data platform team lead | Control recovery actions and keep an audit trail. |
| Analytics engineer (secondary) | Understand why data freshness or quality failed. |

Assumption: the first user is a technical data engineer who works with Apache Airflow and SQL-based pipelines (for example dbt or warehouse SQL). Non-technical users are out of scope for the MVP.

## 3. Core use cases

1. **Investigate a failed Airflow task run.** The user opens an incident. DataSentinel gathers logs, run metadata, schema snapshots, and lineage, then returns ranked root causes with evidence.
2. **Diagnose a schema change.** An upstream source adds, removes, or renames a column. DataSentinel detects the difference between schema snapshots and links it to the failing task.
3. **Propose and validate a fix.** DataSentinel proposes a SQL or configuration fix, runs it in a Docker sandbox against synthetic or sampled data, and records the validation result.
4. **Approve and recover.** A human reviews the proposed fix and the validation evidence. If approved, DataSentinel executes the controlled recovery action (for example, re-run a task or apply a patch) and verifies the result.
5. **Review the audit trail.** The user sees every evidence item, tool call, model decision, approval, and recovery action for an incident.

## 4. Main product features

- **Pipeline registration:** register Airflow DAGs and tasks, with an owner, environment, and connection reference.
- **Incident intake:** create incidents from webhook events or manually from a failed run.
- **Evidence collection:** deterministic tools fetch logs, run metadata, schema snapshots, and lineage.
- **Agent investigation:** a LangGraph workflow leads to ranked root causes, each tied to evidence.
- **Fix planning and generation:** proposed SQL or config changes with a risk level and rollback direction.
- **Sandbox validation:** fixes run in an isolated Docker container. Results include pass/fail, errors, and diff stats.
- **Human approval:** an explicit approval or rejection step. No recovery runs without approval.
- **Controlled recovery:** approved actions run through a limited action set with audit logging.
- **Post-recovery verification:** the platform checks that the pipeline run succeeds and the data checks pass.
- **Incident timeline:** a UI view of the investigation, evidence, and actions.
- **Tracing and metrics:** LangSmith traces for LLM calls. OpenTelemetry and Prometheus metrics for system health.

## 5. MVP scope

The MVP is a single-tenant-style deployment (one organization record, multi-tenant isolation in the schema) for one Airflow instance and one PostgreSQL warehouse.

In scope:
- Airflow REST API integration for DAG, task, and run metadata, plus task logs.
- Manual incident creation and a simple Airflow failure webhook.
- Schema snapshot storage and diffing.
- Lineage graph storage from Airflow task relationships and manual or dbt-style declarations.
- LangGraph investigation workflow with read-only evidence tools.
- Root-cause ranking with evidence references.
- Fix proposal for SQL and Airflow task configuration.
- Docker sandbox validation with resource and network limits.
- Human approval in the web UI.
- Recovery actions: re-run a failed task or DAG run, and apply an approved config patch with rollback data.
- Post-recovery verification through Airflow run status and basic data checks.
- Audit log for all state changes.
- Prometheus metrics and OpenTelemetry traces. LangSmith for LLM traces.

Explicit exclusions for the MVP:
- No automated execution of arbitrary generated code in production.
- No write access to raw warehouse data (no automatic data backfills or mutations).
- No support for orchestrators other than Airflow (for example, Dagster or Prefect).
- No multi-region deployment, no Kubernetes, no microservices.
- No mobile app.
- No billing or subscription features.
- No autonomous approval. A human always approves recovery.

## 6. User workflows

### 6.1 Failure triage
1. Airflow fails a task and sends a webhook. Or the user creates an incident from a failed run.
2. DataSentinel stores the incident and starts the investigation workflow.
3. The agent collects evidence and produces ranked root causes.
4. The user reviews root causes and evidence in the incident view.

### 6.2 Fix review and recovery
1. The agent proposes one or more fixes.
2. The agent validates each fix in the sandbox and attaches results.
3. The user reviews the diff, risk level, and validation result.
4. The user approves or rejects the fix. The approval is recorded with the user and time.
5. After approval, the recovery executor runs the approved action.
6. DataSentinel verifies the pipeline state and records the outcome.
7. The incident closes when verification passes, or moves to "needs attention" when it fails.

### 6.3 Investigation with weak evidence
1. The agent cannot collect enough evidence (for example, logs are unavailable).
2. The agent stops with a "needs more information" state and lists missing evidence.
3. The user supplies a missing detail or fixes the integration. The investigation runs again.

## 7. Functional requirements

| ID | Requirement |
| --- | --- |
| FR-1 | The system stores organizations, users, and pipeline registrations with tenant isolation. |
| FR-2 | The system records pipeline runs and task runs from Airflow. |
| FR-3 | The system creates incidents from webhooks and from the API. |
| FR-4 | The system collects and stores logs and evidence items for an incident. |
| FR-5 | The system stores schema snapshots and computes schema diffs between snapshots. |
| FR-6 | The system stores lineage edges between datasets and tasks. |
| FR-7 | The system runs a LangGraph investigation and stores sessions and step records. |
| FR-8 | Each root cause must link to at least one evidence item. |
| FR-9 | The system generates proposed fixes with a unified diff, target, and risk level. |
| FR-10 | The system validates proposed fixes only in an isolated Docker sandbox. |
| FR-11 | The system requires explicit human approval before any recovery action. |
| FR-12 | The system executes only allowlisted recovery actions. |
| FR-13 | The system verifies recovery and stores the verification result. |
| FR-14 | The system writes an audit record for every state change and action. |
| FR-15 | The system exposes metrics and traces for backend operations and LLM calls. |

## 8. Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-1 | All agent and API work is asynchronous. Slow tools must not block API requests. |
| NFR-2 | LLM output is untrusted. It is validated against a schema before use. |
| NFR-3 | Generated code never runs against production systems. Sandbox containers have no production network access and no production credentials. |
| NFR-4 | Secrets are read from environment variables or a secrets store. No secret is stored in the database in plain text. |
| NFR-5 | Every recovery action is reversible or has a documented rollback path. |
| NFR-6 | Target API latency for read endpoints is under 300 ms at p95 for small datasets. |
| NFR-7 | The system survives LLM provider errors and tool timeouts. Retries are bounded and steps record failure. |
| NFR-8 | Audit records are append-only. |
| NFR-9 | The frontend is a single Next.js app that talks to the FastAPI backend over HTTPS with session auth. |
| NFR-10 | The project must run locally with Docker Compose and remain deployable as a small single-host service set. |

## 9. Assumptions

- A-1: The first orchestrator is Airflow 2.x, reachable by its REST API.
- A-2: The warehouse is PostgreSQL for the MVP. Other warehouses are a later extension.
- A-3: The LLM is accessed through an OpenAI-compatible API (base URL and API key are configurable).
- A-4: One backend service process is enough for the MVP. Background coordination uses Redis, not a separate worker cluster.
- A-5: The individual developer can host the MVP on one machine or one small cloud instance.

## 10. Open product questions

- Q-1: Should the MVP support dbt manifest ingestion for lineage, or only Airflow task relationships?
- Q-2: What is the minimum evidence set required before the agent may propose a fix?
- Q-3: Should approval allow "approve with edits," or only approve or reject?
- Q-4: Which data quality checks define "recovery verified"? (Row counts, freshness, or custom SQL checks.)
- Q-5: How long should logs, evidence, and LLM traces be retained?
