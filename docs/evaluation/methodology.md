# DataSentinel evaluation methodology

Status: deterministic offline evaluation and a live evaluation runner are implemented. A
live model result is only established by an actual run with configured provider credentials;
orchestration tests using fakes are not model evaluations.

## Purpose and boundary

DataSentinel evaluates explanations of failed data pipelines: the underlying operational
cause, its failing task or component, the evidence attached to each cause, downstream
impact when lineage is known, and appropriate uncertainty. This is different from
CodeScope-style code-review evaluation, which focuses on repository changes, defects,
and review findings. DataSentinel does not score patch correctness or code-review quality.

The evaluator makes no model calls, reads no tenant records, and writes no production
state. It validates static synthetic fixtures and versioned prediction JSON.

## Dataset and versions

`evals/datasets/v1/scenarios.json` contains ten synthetic scenarios spanning the ten
supported failure categories. `dataset_version` is `v1`; root-cause IDs belong to
`pipeline-root-causes-v1`. Scenario IDs and evidence UUIDs are stable within this fixture.
A v1 dataset must contain ten unique scenarios and all ten categories.

Each scenario uses the production `InvestigationContext` v1.0 contract. `ground_truth`,
expected evidence, and scenario descriptions are offline-only siblings; an implementation
must receive only the context via the model-input projection. Dataset validation rejects
labels and explanations found verbatim in model-visible context, invalid references,
credential-shaped values, and inconsistent localization/lineage annotations.

Ground truth should be written from evidence that is actually present. One primary cause
is required. A second identity is acceptable only when the taxonomy or scenario explicitly
approves it. Include contradictory facts where realistic; record insufficient-information
cases instead of guessing. Dataset fixtures must remain synthetic and avoid personal or
production data.

## Root-cause taxonomy and scoring

Root causes are stable machine-readable IDs in `backend/app/evaluation/taxonomy.py`; labels
and descriptions are for people. The taxonomy is specific to pipeline reliability (for
example, `source_partition_absent` and `warehouse_connection_refused`). It is versioned
independently from the dataset. Equivalent IDs are explicitly declared in the taxonomy;
scenario ground truth can also list accepted IDs. Legacy string predictions are supported
only when they exactly match a registered ID or label. No fuzzy text normalization occurs.

- **Root-cause accuracy:** successful, non-abstained predictions whose primary cause ID is
  the primary or explicitly accepted identity, divided by all scenarios. Failed and missing
  predictions are misses.
- **Top-k accuracy:** whether an accepted identity appears in the first k ranked hypotheses,
  divided by all scenarios. Failed and abstained predictions do not score a hit.

Unknown cause IDs are never mapped to a nearby category or rewarded for a vague explanation.
A model-reported confidence is not a calibrated probability.

## Evidence attribution

The existing **evidence precision**, **recall**, and **F1** remain UUID overlap metrics.
Precision is expected IDs cited divided by distinct cited IDs. Recall is expected IDs cited
divided by expected IDs. These metrics measure citation overlap only; they do not prove a
citation entails a claim.

A structured claim may bind a root-cause ID, evidence UUIDs, a relationship (`supports`,
`contradicts`, or `contextual`), and a short rationale. The validator checks references,
claim uniqueness, ranked-cause linkage, and ground-truth leakage. Attribution precision,
recall, and F1 compare the `(cause ID, evidence UUID, relationship)` tuples to labelled
expectations, using only explicit approved cause equivalences. This is deterministic
attribution consistency, not semantic evidence understanding. **Citation validity** reports
the share of cited IDs found in the scenario context. Semantic entailment and quote-span
assessment require a future human or separately specified evaluator.

## Data-reliability dimensions

- **Failure localization:** exact match to an annotated pipeline/task/dataset/service ID.
  It is unavailable for scenarios without a localization label.
- **False attribution:** share of component IDs named by a prediction that match a component
  explicitly labelled healthy. It is available only for scenarios with healthy-component
  labels. Unannotated components are not treated as healthy.
- **Downstream impact:** exact status and target-set match for `known` and `no_impact`
  labels. `unknown` means lineage evidence cannot establish impact and is excluded from the
  denominator. No-impact labels require an explicit complete lineage assessment. Absence of
  lineage is never treated as no impact.
- **Abstention rate:** successful explicit abstentions divided by successful predictions.
- **Abstention accuracy:** correct abstain/answer behavior divided by scenarios with an
  explicit `should_abstain` label. Failed and missing runs are incorrect.

Recovery recommendation validity and recovery execution success are future extensions;
DataSentinel does not implement remediation in this scope.

## Operational measurements and reporting

Latency is the arithmetic mean of supplied measurements. P50 is reported with at least two
observations and p95 with at least twenty, using linear interpolation. Token totals and cost
are sums of only supplied values. Missing usage stays null; the evaluator does not infer
pricing from model names. Reports include dataset/evaluator/taxonomy versions, timestamp,
scenario-level outcomes, failed/missing IDs, and reasons for unavailable metrics. Fix
`--evaluated-at` to make JSON output deterministic for identical inputs.

## Running an offline evaluation

From `backend/`:

```sh
python -m app.evaluation.runner \
  --dataset ../evals/datasets/v1/scenarios.json \
  --predictions ../evals/predictions/run-001.json \
  --output ../evals/reports/run-001.json \
  --top-k 3 \
  --evaluated-at 2025-03-16T12:00:00+00:00
```

The loader validates both versioned JSON files before scoring. Invalid input exits with
status 2. It does not fabricate missing predictions or measurements. For model-backed
evaluation, see [the live runner guide](live-runner.md).

## Future integrations and limitations

The production LangGraph workflow adapts outputs to the same `EvaluationPrediction`
contract. The live runner passes only each validated scenario `InvestigationContext` to the
production service; it never passes ground truth, expected evidence IDs, or explanations to
the model. Live model metrics must be taken only from a report produced by the live runner.
Fake-provider tests are not accuracy, latency, or cost evidence.

Ten hand-authored synthetic scenarios are a development set, not a representative benchmark
or independent expert-labelled corpus. Deterministic scores cannot establish semantic
understanding, causal reasoning, calibrated confidence, or evidence entailment. Pattern
redaction and ground-truth string checks reduce common leakage risks but cannot prove all
secrets or indirect label leakage are absent. Evaluation results do not establish production
readiness.
