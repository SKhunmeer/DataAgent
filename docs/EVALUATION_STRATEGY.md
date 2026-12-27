# DataSentinel — Evaluation Strategy

Status: the offline investigation evaluation foundation is implemented; no AI model has
been evaluated. See [the methodology](evaluation/methodology.md) for executable contracts
and exact deterministic score definitions.

## Domain and goals

DataSentinel investigates data pipeline reliability. The benchmark evaluates root-cause
identity, evidence attribution, failure localization, downstream impact when lineage is
known, and uncertainty handling. CodeScope-style code-review benchmarks evaluate review
findings and code changes. Their metrics are not copied here because they do not answer
whether a pipeline failed due to a missing partition, revoked warehouse permission, failed
dependency, or malformed record.

Every reported measurement must come from a supplied prediction record. Unknown operational
measurements remain unavailable. The current ten synthetic cases are an initial development
set, not a representative production benchmark.

## Current evaluation contract

- Versioned contexts use production `InvestigationContext` v1.0.
- Root causes use `pipeline-root-causes-v1` identities, not fuzzy free-text similarity.
- Evidence claims identify cause, evidence IDs, relationship, and short rationale.
- Localization and downstream impact are scored only where ground truth exists.
- Downstream impact distinguishes `known`, `no_impact`, and `unknown`. No lineage evidence
  means unknown, not no impact.
- Abstention is correct only when explicitly labelled. False attribution is measured only
  against explicitly labelled healthy components.
- Recovery recommendation validity and recovery execution success are future work because
  remediation is not implemented.

## Dataset development

Preserve the ten v1 scenarios while reviewing them for realistic supporting and contradictory
evidence, missing-information cases, correct task IDs, and traceable lineage. Expand only
when new scenarios add a distinct pipeline failure mode or meaningful evidence pattern.
For larger releases, independently review labels and keep synthetic fixtures free of
production data and credentials. Version any change to labels or evidence expectations.

## Future model comparisons

A future LangGraph investigator and a single-prompt baseline should receive the same
versioned model-input projection and dataset. Both should serialize actual outputs and
provider measurements to the existing prediction contract, then run through the offline
evaluator. Ground truth, expected evidence, and explanation text must never enter model
inputs. No live model calls or baseline predictions are included in this task.

## What scores can establish

Current deterministic metrics establish identity matches, UUID overlap, declared claim
attribution matches, exact component localization, labelled healthy-component false
attributions, labelled downstream-impact matches, and explicit abstention behavior. They do
not prove semantic entailment, causal reasoning, confidence calibration, robustness to
prompt injection, or recovery safety. A larger expert-reviewed benchmark and separate
semantic review methodology are needed before making diagnostic quality claims.
