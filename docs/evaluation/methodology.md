# DataSentinel investigation evaluation methodology

Status: evaluation infrastructure implemented; no AI model has been evaluated.

## Purpose and boundary

This package gives future investigation implementations one offline scoring interface.
It measures exact root-cause identification, ranked hypotheses, evidence grounding,
abstention, and observed operational measurements. It does not call a model, read tenant
data, modify incidents, or evaluate fixes and recovery.

## Dataset and versioning

`evals/datasets/v1/scenarios.json` is a static synthetic dataset with ten scenarios,
one per supported failure category. `dataset_version` and each scenario's version must
match. A v1 dataset must have exactly ten unique scenario IDs and cover all ten categories.
Evidence IDs are stable UUIDs and expected IDs must exist in the scenario's
`investigation_context.evidence_references`.

`investigation_context` is validated using the production `InvestigationContext` Pydantic
contract. Ground truth is a sibling field in the offline scenario document. A future model
adapter must pass only `scenario.model_visible_context()` (or an equivalent serialization
of that field), never the complete scenario. The loader rejects exact ground-truth strings
found in the context and scans scenario content for credential patterns. Pattern matching
is a guard against common mistakes, not complete secret detection.

Scenario authors should state one primary cause, keep labels and explanations out of the
visible context, and cite only evidence that directly supports the cause. Alternative
causes are allowed only where the evidence genuinely supports them. Current production
context marks current configuration as nonhistorical; fixtures follow that contract and
do not claim historical configuration snapshots.

## Prediction file

Predictions are versioned JSON with `schema_version`, `dataset_version`, and a list of
`EvaluationPrediction` records. Each record captures the model and prompt identifiers,
ranked causes, evidence UUID citations, abstention, execution status, and optional measured
latency, token usage, and cost. Unknown citation UUIDs are accepted as prediction output
and scored as unsupported citations. Duplicate citations and duplicate predictions are
rejected. Missing measurements stay `null`.

## Metric definitions

- **Root-cause accuracy:** successful, non-abstained predictions whose
  `predicted_root_cause` exactly matches the primary label, divided by all scenarios.
  Failed and missing executions are misses.
- **Top-k accuracy:** successful, non-abstained predictions with the primary or an
  explicitly acceptable cause among the first k entries ordered by rank, divided by all
  scenarios. Failed and missing executions are misses.
- **Evidence precision:** expected citations correctly cited divided by all cited UUIDs.
  Unknown citations and citations from failed executions are false positives. No citations
  yields zero precision.
- **Evidence recall:** correctly cited expected UUIDs divided by all expected UUIDs across
  the dataset. Missing and failed predictions contribute no hits.
- **Evidence F1:** harmonic mean of the aggregate evidence precision and recall; zero if
  both are zero.
- **Abstention rate:** explicitly abstained predictions divided by all scenarios. A failed
  or missing execution is not an abstention.
- **Latency:** arithmetic mean over supplied latency measurements. P50 is emitted with at
  least two observations; p95 is emitted with at least twenty. Percentiles use linear
  interpolation over sorted observations.
- **Token usage and cost:** sums of values that were supplied. Input and output token totals
  are independently nullable; `total_tokens` is the sum of supplied input and output
  measurements, so it may be partial. No price is inferred from model names.

Accuracy and evidence recall use the full dataset as their denominator so incomplete runs
cannot appear more accurate. Evidence precision is micro-aggregated. These choices should
be revisited if a future benchmark needs per-category confidence intervals or macro scores.

## Running an evaluation

From `backend/`, validate and score a saved prediction file:

```sh
python -m app.evaluation.runner \
  --dataset ../evals/datasets/v1/scenarios.json \
  --predictions ../evals/predictions/run-001.json \
  --output ../evals/reports/run-001.json \
  --top-k 3 \
  --evaluated-at 2025-03-16T12:00:00+00:00
```

`--evaluated-at` is optional and can be fixed to make the complete report byte-for-byte
reproducible for identical inputs. Without it, the report records the current UTC time.
The runner validates both files before scoring, writes a JSON report, and prints a short
summary. Invalid input exits with status 2 and an actionable message. It does not fill in
missing predictions or measurements.

## Future integrations

The future LangGraph workflow and a single-prompt baseline should both serialize their
observed outputs into the same `EvaluationPrediction` contract and use the same frozen
dataset. Their adapter layer owns model execution and measurement capture; this package
owns validation and deterministic scoring. Neither implementation should receive the
scenario's ground-truth field.

## Limitations

- Ten hand-authored synthetic scenarios are a smoke-test foundation, not a representative
  production benchmark. They are not independent expert labels.
- There are no model predictions in this repository, so no accuracy, latency, or cost
  claims are made.
- Root causes use exact strings. Synonyms require explicit `acceptable_root_causes` labels;
  semantic matching and human review are not implemented.
- Evidence scoring treats every expected evidence UUID equally and does not score citation
  entailment, quote spans, or partial support.
- Pattern-based credential checks cannot guarantee that a dataset contains no secrets.
- The runner evaluates investigation only. LangGraph execution, retrieval, fix quality,
  validation, approval, and recovery remain out of scope.
