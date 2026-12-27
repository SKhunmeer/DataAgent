# DataSentinel AI investigation v1

Status: implemented as an optional read-only model-backed workflow. Diagnostic quality has
not been measured against a live model. There is no RAG, remediation, or autonomous recovery.

## Request boundary

`POST /api/v1/incidents/{incident_id}/investigate` requires an authenticated organization
member. It uses the existing tenant-scoped investigation-context builder, which returns 404
for an incident outside the caller's organization. The engine receives only that already
authorized `InvestigationContext`; it has no database session, tenant query, or tools. The
endpoint appends an audit event with execution status and safe identifiers, without logging
context or evidence content. Results are returned and not persisted.

When `OPENAI_API_KEY` is empty, provider use is disabled and the API returns a structured
failed result with `provider_unavailable`. The configured `OPENAI_BASE_URL` supports the
existing OpenAI-compatible setting. Timeout, retry count, exponential retry base, model,
and temperature come from backend settings. The example environment leaves the key empty.

## Graph

The per-request LangGraph uses typed state and a bounded path:

1. `prepare_context` validates the projected context and extracts the allowed opaque evidence
   handles, component names, lineage targets, and explicit lineage-completeness marker.
2. `investigate` makes one structured model request that analyzes evidence and returns ranked
   taxonomy causes, claims, localization, impact, uncertainty, and limitations.
3. `verify_evidence` independently validates taxonomy IDs, evidence handles, claim-to-cause
   links, component references, and lineage-backed impact.
4. `correct_once` permits one model correction with static validation messages and the prior
   structured result. A second invalid result fails closed.
5. `finalize` marks the graph successful only when verification passes.

The model call has no tools. Evidence and logs are untrusted user data, separated into a user
message under a fixed system instruction. The model receives taxonomy definitions but no
evaluation scenario, ground truth, expected citations, or ground-truth explanation.

## Contracts and evidence

The engine applies `model-input-v1`, which removes tenant and internal row IDs, redacts common
credential patterns, and maps evidence UUIDs to deterministic opaque handles. The local
handle-to-UUID map stays outside LangGraph state and provider input. Verified output claims
are mapped back to UUIDs only after the graph finishes.

The provider draft uses `ModelInvestigationDraft`. `InvestigationResult` is versioned as
`investigation-result-v1`, exposes ranked taxonomy IDs and concise summaries rather than
chain-of-thought, and records support, contradiction, and contextual claims. Every handle
must exist in the supplied context. A valid ID is a provenance check; it does not prove that
the cited text semantically supports the claim.

Localization distinguishes `confirmed`, `uncertain`, and `unknown`. Downstream impact uses
the evaluation contract's `known`, `no_impact`, and `unknown` values. Known targets must exist
in lineage evidence. `no_impact` requires an explicit complete lineage assessment; missing
lineage remains unknown. Abstention is allowed with no primary cause and can return no ranked
hypotheses when the context does not support one.

`InvestigationResult.to_evaluation_prediction(scenario_id)` adapts results to the existing
`EvaluationPrediction` contract. It carries actual provider token counts and measured end-to-
end latency only when known. Cost stays null because pricing is not configured. Failed
executions remain failed predictions and are not represented as abstentions.

## Reliability and observability

The provider uses bounded retries only for transient timeout, rate-limit, connection, and
server failures. Authentication, invalid request, and malformed output are not blindly
retried. A malformed or semantically invalid structured result may use the one graph
correction attempt. The complete graph has a configurable timeout; cancellation propagates.

Metrics use low-cardinality outcomes for requests, duration, provider calls, retries, token
usage, correction attempts, validation failures, and abstentions. Structured logs contain
investigation IDs, statuses, categories, and measurements only; they omit prompt and evidence
payloads and provider exception bodies.

## Limitations

Pattern redaction cannot discover every secret. Prompt-injection resistance is layered
instruction handling and tool isolation, not a proof that hostile text cannot influence a
model. Model-reported confidence is not calibrated probability. No live provider call,
accuracy claim, or recovery behavior is included in this milestone. The synthetic ten-case
set is a development fixture, not a representative benchmark.
