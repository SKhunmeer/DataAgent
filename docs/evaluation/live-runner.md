# Live investigation evaluation runner

The live runner connects the ten synthetic v1 scenarios to the production LangGraph
investigation service and then scores the resulting `EvaluationPrediction` records with the
existing evaluator. It does not contain an alternate prompt, provider, or investigation
workflow. The runner passes only a validated `InvestigationContext` created from
`scenario.model_visible_context()`; ground truth remains in the evaluator/reporting layer.

## Configure and preflight

From `backend/`, set the existing settings in the process environment or an untracked local
`.env` file:

```dotenv
OPENAI_API_KEY=your-provider-key
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
OPENAI_TIMEOUT_SECONDS=20
OPENAI_MAX_RETRIES=1
OPENAI_RETRY_BACKOFF_SECONDS=0.25
AI_INVESTIGATION_TIMEOUT_SECONDS=60
```

The provider key is never printed. Preflight validates the dataset and reports only whether
the required settings are present. It makes no provider request and does not construct the
model client:

```sh
python -m app.evaluation.live_runner --preflight
```

Missing configuration exits with status 3 and names the missing setting. A normal run also
checks this before constructing the provider or starting any scenario.

## Run all scenarios

```sh
python -m app.evaluation.live_runner \
  --dataset ../evals/datasets/v1/scenarios.json \
  --output ../evals/reports/live-v1.json \
  --summary ../evals/reports/live-v1.txt \
  --predictions-output ../evals/predictions/live-v1.json \
  --top-k 3
```

All ten scenarios run sequentially through `investigate_context`, using the existing configured
OpenAI-compatible provider and LangGraph graph. Each scenario is recorded. An investigation
failure becomes a failed prediction with a safe error category; it is not dropped or replaced
with a guessed diagnosis. The runner exits successfully when an evaluation report was
produced, even if some scenarios failed; inspect failure counts in the report.

The report is versioned as `live-evaluation-run-v1` and contains provider/model identifiers,
dataset/evaluator/taxonomy versions, scenario predictions and references, the existing
schema 1.1 offline score report, actual token/latency measurements when supplied, and
aggregate wall-clock duration. Unavailable token/cost measurements remain null. The sidecar
prediction file can be passed to `python -m app.evaluation.runner` for an independent offline
scoring run. Use `--evaluated-at` with a fixed timezone-aware ISO timestamp when reproducible
timestamped artifacts are needed; measured wall-clock duration naturally varies by run.

Reports contain no context payloads or ground-truth explanations. Model-generated claim text
receives shared pattern-based redaction before report serialization. Redaction cannot detect
every possible secret, so use synthetic inputs only and review artifacts before sharing.

## Test versus live results

The orchestration tests use fake investigators to exercise failure handling, context
separation, conversion, redaction, and serialization. They are not live evaluations and do
not measure model accuracy. A live evaluation is only completed after preflight succeeds,
provider calls actually run, and the resulting report records per-scenario outcomes. This
repository has not yet produced such a report while provider credentials are unavailable.

Ten hand-authored synthetic scenarios are a small development set. Their scores are not
representative of production reliability or independent expert agreement. Evidence ID
matching does not establish semantic entailment, and model confidence is not calibrated.
