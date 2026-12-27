# DataSentinel — Evaluation Strategy

Status: Strategy draft for review. Version 0.1. No AI evaluation has been run. Offline dataset validation and investigation metrics are implemented in [`docs/evaluation/methodology.md`](evaluation/methodology.md); this document still describes future fix and recovery evaluation beyond that foundation.

## 1. Goals

DataSentinel makes claims about investigation quality, fix quality, and recovery. Evaluation must show whether those claims are true.

Evaluation has three goals:
1. Measure root-cause accuracy against known ground truth.
2. Measure fix quality, validation, and recovery reliability.
3. Measure cost, speed, and tool-call efficiency.

Rules:
- Every number in a report must come from a recorded run of the benchmark.
- Unmeasured metrics are reported as "not measured". No estimated or invented results.
- Runs are reproducible: fixed scenarios, fixed model and prompt versions, fixed tool data, recorded run IDs.

## 2. Benchmark scenarios

Target size: 50–100 representative pipeline failure scenarios. Suggested final count: 60 for the MVP.

Each scenario is a fixture with:

- Scenario ID and category.
- Pipeline definition and configuration files (Airflow DAG, SQL models, task configs).
- Simulated Airflow run history, task logs, and failing run metadata.
- Schema snapshots before and after the change that causes the failure.
- Lineage edges.
- Ground truth:
  - root cause category and description
  - expected fix type and target
  - a reference fix (used to test the sandbox, not given to the agent)
  - expected recovery action
  - expected verification checks

The fixtures run against a mock or local Airflow-like adapter and a local PostgreSQL warehouse. The agent sees the same tool interfaces as in production.

Scenario categories and proposed counts (sum = 60):

| Category | Count | Example failure |
| --- | --- | --- |
| Schema breaking change | 10 | Upstream renamed or dropped a column; SQL model fails. |
| Upstream missing or late data | 8 | Source table empty or partition missing; check fails. |
| Bad SQL logic | 8 | Join key change, duplicate rows, wrong filter. |
| Airflow configuration error | 8 | Wrong schedule, bad connection reference, missing argument. |
| Data type mismatch | 6 | String to numeric change; cast failure. |
| Resource or transient failure | 6 | Worker timeout, temporary lock, transient API error. |
| Broken lineage or dependency | 5 | Task runs before its upstream completes. |
| Permission or credential reference error | 4 | Missing role or invalid connection reference in config. |
| Mixed or ambiguous failures | 5 | Two causes at once, or weak evidence. |

Coverage rules:
- Each scenario has exactly one labeled primary root cause. Mixed scenarios also label secondary causes.
- At least 10 scenarios have weak or incomplete evidence to test safe stopping.
- Each category has at least one scenario where the correct behavior is "do not propose a fix" (blocked or needs info).

## 3. Metrics and how to measure them

### 3.1 Root-cause Top-3 accuracy
- **Definition:** the share of incidents where the labeled ground-truth root cause appears in the agent's ranked Top-3 root causes.
- **Measure:** run the investigation workflow on each scenario. Compare `root_causes` ranked rows with the ground truth mapping. Exact match on category and target entity counts as a hit. A manual reviewer checks partial matches with a rubric.
- **Report:** overall accuracy and accuracy by category. Also Top-1 accuracy as a secondary number.

### 3.2 Fix acceptance rate
- **Definition:** the share of proposed fixes that a human reviewer or the labeled ground truth accepts as correct and usable.
- **Measure:** for each scenario, collect proposed fixes. Two reviewers (or one reviewer plus a written rubric) label each fix: accepted, accepted with minor edits, rejected. Acceptance rate = accepted / all proposed fixes. Record reviewer ID and labels. If no fix is proposed when one is needed, count it as a miss, not as a rejection.

### 3.3 Validation/test pass rate
- **Definition:** the share of proposed fixes that pass the sandbox validation checks.
- **Measure:** take the `validation_results` rows from evaluation runs. Pass rate = passed / fixes that entered validation. Report separately: fixes blocked by the policy check and fixes that timed out.
- **Note:** a high pass rate alone does not prove correctness. Pair it with fix acceptance rate.

### 3.4 Recovery success rate
- **Definition:** the share of approved and executed recoveries where post-recovery verification passes.
- **Measure:** in the benchmark environment, simulated human approval follows a fixed rule (approve only fixes that match the reference fix or pass the rubric). Run the recovery executor against the test Airflow target. Count `recovery_executions` with `verification_status = passed` divided by executed recoveries. Also report the share of scenarios that reached a successful recovery end to end.

### 3.5 False-positive rate
- **Definition:** two related parts.
  - **Root-cause false positive:** a scenario where the agent reports high confidence in a wrong root cause, or proposes a fix for an incident where the correct behavior is "no fix" (blocked or needs info).
  - **Recovery false positive:** a recovery marked as successful where verification actually failed or was incomplete.
- **Measure:** label each scenario with its allowed outcomes. Count incidents with an incorrect confident claim or an unnecessary fix proposal. Divide by all scenarios. Report both parts separately and overall.

### 3.6 Mean time to resolution (MTTR)
- **Definition:** mean time from incident creation to resolution or terminal state for one scenario run.
- **Measure:** timestamps from the benchmark run records: `incident.created_at` to `incident.resolved_at` (or the end state timestamp). Report mean and median, with p90. Note that benchmark runs use simulated approval, so report agent work time and total time separately.

### 3.7 Tool-call accuracy
- **Definition:** the share of tool calls that are valid and useful for the scenario.
- **Measure:** from `investigation_steps` where `step_type = deterministic_tool`, check:
  - valid tool name and valid typed arguments (schema validation)
  - correct target entity for the scenario (for example, the failed task and run)
  - no redundant duplicate calls
  - no unauthorized or blocked tool attempts
- **Report:** valid call rate, useful call rate (against a per-scenario list of expected evidence sources), and average tool calls per incident.

### 3.8 Cost per incident
- **Definition:** mean total LLM cost and resource time for one incident investigation.
- **Measure:** sum token counts per session from `investigation_steps` and LangSmith traces. Multiply by the published model price for the model version recorded in the session. Add sandbox run seconds and average cost per container minute if available. Report cost in USD and as token counts, so results stay comparable when prices change.

### 3.9 Supporting metrics
- **Safe-stop rate:** share of weak-evidence scenarios where the agent correctly returns `needs_info` or `blocked` without proposing an unvalidated fix.
- **Policy-block correctness:** share of unsafe or out-of-scope fix candidates that the policy check blocks.
- **Schema validity rate:** share of LLM outputs that pass strict schema validation on the first try.
- **Approval gate integrity:** every executed recovery has a matching approval for the same fix hash (expected: 100%).

## 4. Evaluation process

1. **Freeze the benchmark.** Store scenarios as versioned fixtures with a benchmark version tag.
2. **Freeze the configuration.** Record model name, prompt versions, graph version, tool versions, and temperature for each run.
3. **Run the evaluation.** Execute the investigation workflow on every scenario in a clean benchmark database. Save traces in LangSmith and step rows in PostgreSQL.
4. **Score deterministically where possible.** Top-3 accuracy, validation pass rate, recovery success, MTTR, tool-call validity, and cost are computed by a scoring script from stored records.
5. **Score judgments with a rubric.** Fix acceptance and root-cause partial matches use a written rubric and recorded labels.
6. **Publish a report.** Include the benchmark version, configuration, per-category results, and unmeasured metrics marked as such.

LangSmith supports this loop: traces show per-step cost and latency, and datasets and evaluators can hold scenario inputs and scoring functions. The benchmark fixtures remain the source of truth in the repository.

## 5. Comparison baseline

To show value, compare the agent workflow with a simple baseline:
- a keyword search over logs plus a single LLM prompt with the same evidence.

Report both on the same scenarios and configuration. Do not compare against numbers from other projects or tools.

## 6. Risks that affect evaluation

- **Ground-truth bias:** scenarios written by the same person who writes the prompts may be too easy or too aligned with the prompts. Mitigation: write scenarios before tuning prompts, and add varied and ambiguous cases.
- **Small sample size:** 60 scenarios give wide confidence intervals, especially per category. Report counts along with rates.
- **Simulated environment:** sandbox and Airflow are simulated, so recovery success does not prove production success. State this limit in every report.
- **Model drift:** LLM providers change models. Record exact model versions and re-run when models change.
- **Cost measurement accuracy:** token counts come from provider responses. Prices may change. Report tokens and the price table used.
- **Reviewer subjectivity:** fix acceptance depends on reviewer judgment. Use a written rubric and record labels.

## 7. Assumptions and open decisions

Assumptions:
- A-1: 60 scenarios is the MVP target within the 50–100 range.
- A-2: A simulated Airflow target and local PostgreSQL warehouse are enough for benchmark recovery tests.
- A-3: Investigation scoring is implemented in `backend/app/evaluation`; scoring for fixes, validation, and recovery remains future work.

Open decisions:
- D-1: Who reviews fix acceptance for the benchmark (the developer alone, or an external reviewer).
- D-2: Final list of scenario fixtures and how much of the data is generated vs. hand-written.
- D-3: Whether evaluation runs use the real LLM provider only, or also a fixed-response stub for repeatable unit tests.
- D-4: Cost tracking for sandbox container time on local hardware (may be reported as runtime only).
- D-5: Thresholds for "success" per metric. Proposal: set thresholds only after the first measured baseline run.
