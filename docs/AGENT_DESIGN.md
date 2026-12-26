# DataSentinel — Agent Design

Status: Draft for review. Version 0.1. No agent code is implemented yet.

## 1. Design principles

1. **Evidence before explanation.** The agent collects facts with deterministic tools. The LLM reasons over those facts. It does not guess facts.
2. **Deterministic tools, bounded reasoning.** Tools do fetching, parsing, diffing, and validation. The LLM classifies, ranks, and writes.
3. **Read-only investigation.** Investigation tools cannot change Airflow or data.
4. **No direct execution of generated code.** Generated fixes run only in an isolated Docker sandbox, never against production.
5. **Human approval is a hard gate.** Recovery does not start without an approval record tied to a specific fix version.
6. **Every claim has a citation.** Root causes reference evidence IDs. Validation claims reference validation result rows.
7. **Fail safe and stop.** Missing evidence or failed validation stops the workflow in a clear state. It does not guess a fix.

## 2. Layer split: deterministic tools vs. LLM reasoning

| Layer | Type | Examples | Rules |
| --- | --- | --- | --- |
| Evidence tools | Deterministic | Fetch Airflow task logs, get run metadata, list schema snapshots, diff schemas, query lineage graph, list recent failures | Read-only. No LLM inside. Return typed result or typed error. |
| Analysis tools | Deterministic | Log pattern scan, error classifier keywords, schema diff, lineage path search | Pure functions on collected evidence. |
| LLM reasoning nodes | Probabilistic | Hypothesis generation, root-cause ranking, fix planning, fix text generation, report writing | Output must match a strict schema. Temperature is low. Outputs are validated. |
| Validation tools | Deterministic | Start sandbox container, run SQL or DAG fragment, run data checks, collect results, stop container | Isolated environment only. Fixed image and limits. |
| Recovery tools | Deterministic with limits | Trigger Airflow task run, apply stored patch, re-check run state | Allowlisted actions only. Called only after approval. |

The LLM never calls external systems directly. It selects a tool and arguments through a typed action schema. The graph runtime executes the tool.

## 3. LangGraph workflow

The graph state is a typed object stored per investigation session.

```text
START
  |
  v
[intake_validate] --(deterministic)--> validate incident has run and pipeline refs
  |
  v
[collect_evidence] --(deterministic tools)--> logs, run metadata, schema snapshots, lineage
  |
  v
[evidence_sufficient?] --(deterministic rule)--> if no: [mark_needs_info] -> END
  |
  v  (yes)
[analyze_root_cause] --(LLM)--> hypotheses with evidence IDs
  |
  v
[rank_root_causes] --(LLM or deterministic scoring + LLM)--> Top-N root causes
  |
  v
[plan_fix] --(LLM)--> fix plan with target, action type, risk level
  |
  v
[generate_fix] --(LLM)--> unified diff / SQL / config patch
  |
  v
[fix_policy_check] --(deterministic)--> block dangerous patterns, check scope and paths
  |
  v
[validate_in_sandbox] --(deterministic)--> Docker sandbox run; pass/fail and details
  |
  v
[validation_passed?] --(deterministic)--> if no: [update_fix_status] -> END or retry once
  |
  v  (yes)
[request_approval] --> incident status = awaiting_approval; graph pauses
  |
  v  (human approves via API)
[execute_recovery] --(deterministic, allowlisted)--> run approved action
  |
  v
[verify_recovery] --(deterministic)--> check run status and data checks
  |
  v
[resolve_or_escalate] --> incident status = resolved or needs_attention
  |
  v
END
```

Pause and resume: the graph stops at `request_approval`. The approval API stores the approval record and resumes the graph with the approval decision. LangGraph checkpoints make this a state resume, not a new run.

Bounded retry: if validation fails because of a fixable generation issue (for example, a syntax error), the graph may regenerate once. A second failure ends the workflow with status `validation_failed`. Retry limits are fixed in code, not chosen by the LLM.

## 4. Components in detail

### 4.1 Orchestrator agent
- Owns the graph run and state transitions for one investigation session.
- Decides the next node through deterministic routing functions, not free-form LLM choice of arbitrary actions.
- Writes session state and step records to PostgreSQL.
- Emits events and audit records.
- Enforces budgets: maximum tool calls, maximum LLM calls, maximum wall-clock time.
- Stops on missing evidence, policy block, validation failure, rejection, or error.

### 4.2 Evidence collector
- Calls deterministic tools with the incident context: pipeline ID, run ID, task ID, time window.
- Deduplicates and normalizes evidence items.
- Stores each evidence item with source, type, timestamp, and content or reference.
- Checks the minimum evidence rule before moving on.

Minimum evidence for the MVP (assumption):
- At least the failing run metadata and the failed task identity.
- At least one of: task logs, a schema diff, or a lineage relationship that touches the failed task.

### 4.3 Pipeline investigation tools

| Tool | Input | Output | Access |
| --- | --- | --- | --- |
| `get_run_metadata` | pipeline ID, run ID | Airflow DAG run and task instance states, timings | Read-only |
| `get_task_logs` | run ID, task ID, tail limit | Structured log text and extracted error lines | Read-only |
| `get_recent_failures` | pipeline ID, time window | Recent failed runs and tasks for pattern comparison | Read-only |
| `get_pipeline_config` | pipeline ID | Stored DAG and task configuration snapshot | Read-only local DB |

### 4.4 Schema and lineage investigation tools

| Tool | Input | Output | Access |
| --- | --- | --- | --- |
| `list_schema_snapshots` | dataset ID, time range | Snapshot metadata and versions | Read-only |
| `diff_schema_snapshots` | snapshot A, snapshot B | Added, removed, and type-changed columns | Read-only |
| `get_upstream_downstream` | dataset or task ID, depth limit | Lineage edges from local graph | Read-only |
| `find_lineage_impact` | changed dataset, target task | Path connecting the change to the failed task | Read-only |

Schema diffs and lineage paths are computed deterministically. The LLM receives the computed result. It does not compute the graph search itself.

### 4.5 Root-cause analysis node
- What it does: given evidence items, produce ranked root-cause hypotheses.
- LLM output schema:
  - `cause_category` (for example: schema_breaking_change, upstream_missing_data, bad_sql, configuration_error, resource_error, transient_failure, unknown).
  - `summary`, `confidence` (0–1, model estimate, not a calibrated probability).
  - `evidence_ids` (must be existing evidence IDs).
  - `explanation` and `suggested_checks`.
- Validation: reject any evidence ID that does not exist in the session. Rank by confidence, with deterministic tie-breaks.
- The MVP returns Top-3 root causes. The ranked list is stored as investigation results.

### 4.6 Fix planning node
- Input: top root cause, evidence, pipeline configuration, and target constraints.
- Output:
  - target type (SQL model, Airflow DAG or task config, task parameter).
  - action type (for example: `patch_sql`, `patch_dag_config`, `retry_task`).
  - risk level (low, medium, high) from a deterministic rule table plus a model note.
  - assumptions and preconditions.
  - validation plan (what the sandbox must check).
- The planner cannot select recovery actions outside the allowlist. Unknown action types are rejected before generation.

### 4.7 Code and SQL fix generation node
- Generates a unified diff against the stored current text of the target.
- For each fix: `target`, `base_version`, `diff`, `explanation`, and rollback direction.
- Output must parse as a valid unified diff. The base text must match the stored version.
- Policy check (`fix_policy_check`, deterministic) runs before validation:
  - Diff touches only the declared target.
  - No changes outside allowed paths or objects.
  - No secret-like literals.
  - No destructive SQL statements (for example DROP, TRUNCATE, DELETE without a WHERE clause) unless the policy explicitly allows them for the sandbox test fixture only.
  - No network calls or dynamic code execution in generated artifacts.
- A failed policy check marks the fix `blocked`. It is not validated and not sent for approval.

### 4.8 Sandbox validation node
- Builds a job request from the fix and the validation plan.
- Starts an isolated Docker container from a fixed sandbox image.
- Inputs: the diff, the base text, and synthetic fixtures or sampled test data prepared by the sandbox manager.
- Limits: no production network route, no production credentials, CPU and memory limits, and a hard timeout.
- Steps: apply the diff, run the SQL or config in a local test database inside the sandbox, run the validation checks, capture results, then destroy the container.
- Output: pass/fail, check results, error output, duration, logs excerpt.
- Result is stored as a validation result row tied to the fix version.
- A fix can be approved only if a validation result exists and passed, unless a human explicitly overrides with a recorded reason (see open decision).

### 4.9 Human approval
- The frontend shows the diff, root cause, risk level, validation result, and rollback plan.
- The user approves or rejects. The API records who, when, which fix version, and any note.
- Approval is tied to the exact fix version hash. If the fix changes, the old approval is invalid.
- State transitions:
  - `awaiting_approval` -> `approved` -> recovery starts.
  - `awaiting_approval` -> `rejected` -> incident `needs_attention`.
- No background path can create an approval record. Only an authenticated user action can.

### 4.10 Controlled recovery
- Runs only after a valid approval exists.
- Allowed actions for the MVP (proposal, see open decision):
  - retry the failed Airflow task or DAG run.
  - apply an approved configuration patch with stored rollback data.
- Each action runs through the Airflow adapter with scoped credentials.
- Steps are audited: request, result, external reference ID, error if any.
- On failure, the system records an audit row and moves the incident to `needs_attention`. It does not silently retry more than a fixed limit.

### 4.11 Post-recovery verification
- Deterministic checks after the recovery action:
  - the target Airflow run and task reach success state within a time limit.
  - configured data checks pass (row count, freshness, or custom SQL checks from the validation plan).
- Result is stored on the recovery record.
- Incident moves to `resolved` when checks pass, otherwise `needs_attention`.

## 5. Safety boundaries

1. **Generated code never runs against production data.** Generated SQL or config runs only inside the sandbox container against test fixtures or sampled non-production data.
2. **No production credentials in the sandbox.** Sandbox containers get only their own local test database credentials.
3. **Recovery is allowlisted.** The executor has a fixed set of actions. It does not execute free-form code or arbitrary SQL from the LLM.
4. **Explicit human approval is required.** Approval is recorded per fix version, by an authenticated user. Without it, the recovery executor refuses to run.
5. **Read-only investigation tools.** Evidence tools cannot write to Airflow or the warehouse.
6. **LLM output is untrusted input.** Every LLM output is schema-validated and policy-checked before it affects state.
7. **Bounded autonomy.** Tool call, LLM call, retry, and time budgets are fixed. When a budget is exhausted, the workflow stops and escalates.
8. **Full audit.** Every tool call, state change, approval, and recovery action writes an audit record.

## 6. State and persistence

- Each investigation is an agent session in PostgreSQL.
- Session state holds the LangGraph state snapshot (JSONB), status, budget counters, and timestamps.
- Each node execution writes a step record: node name, input summary, output summary, tool calls, LLM metadata (model, tokens, latency, trace ID), and errors.
- Large tool outputs (logs) are stored as evidence items and referenced by ID in state to keep state small.

## 7. Failure handling

| Failure | Behavior |
| --- | --- |
| Tool timeout or integration error | Retry with a small fixed limit, then record missing evidence. |
| Insufficient evidence | Stop with `needs_info` and list what is missing. |
| Invalid LLM output | One repair attempt, then stop the node with an error record. |
| Policy block | Mark fix `blocked`, skip validation, end with no approval request. |
| Sandbox failure | Record validation failure. One regeneration attempt is allowed. |
| Approval rejected | Close the fix, incident moves to `needs_attention`. |
| Recovery action fails | Record failure, audit, incident `needs_attention`. |
| Verification fails | Record failure, audit, incident `needs_attention`. |

## 8. Assumptions and open decisions

Assumptions:
- A-1: LangGraph checkpointing uses PostgreSQL (not in-memory) so paused approvals survive restarts.
- A-2: The LLM is an OpenAI-compatible chat model with structured output support. If structured output is weak, a JSON schema validation and repair step covers it.
- A-3: Schema snapshots come from a scheduler-like job that captures information schema on a schedule, or on demand at investigation time.
- A-4: Validation fixtures can be generated synthetically for most SQL fixes. Exact production data is not copied into the sandbox by default.

Open decisions:
- D-1: Can a human approve a fix without a passed validation result (override with reason)? Current design: no by default; override is an option to decide.
- D-2: Model choice and fallback model for reasoning nodes.
- D-3: How synthetic fixtures are generated for SQL models that need realistic data.
- D-4: Exact list of allowlisted Airflow recovery actions for the MVP.
- D-5: Whether one regeneration after failed validation is allowed in the MVP or disabled for simplicity.
- D-6: How LangSmith tracing is enabled locally without sending sensitive log content to the trace.
