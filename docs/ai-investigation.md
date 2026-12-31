# DataSentinel AI investigation v1.2

Status: implemented as an optional read-only model-backed workflow with deterministic
evidence-sufficiency abstention and tenant-scoped historical knowledge retrieval. Diagnostic
quality has not been measured against a live model. There is no remediation or autonomous
recovery.

## Request boundary

The web UI uses the background job API. `POST /api/v1/incidents/{incident_id}/investigations`
returns `202` with a safe `JobOut` (`status=queued`), commits the job before signaling the
worker, and audits `investigation.ai.queued`. Repeated requests while an investigation job for
the same incident is queued or running return the existing job. Clients read
`GET /api/v1/jobs/{job_id}` for status and `GET /api/v1/incidents/{incident_id}/investigation-job`
for the latest job. The handler in `backend/app/workers/handlers/investigations.py` persists
the structured result and audits `investigation.ai.completed`; a failed result is stored and
fails the job permanently (no retries), while an abstention is a successful job with
`abstained=true`. Job status values are `queued`, `running`, `succeeded`, `failed`; there is
no cancelled state.

The synchronous endpoint `POST /api/v1/incidents/{incident_id}/investigate` remains for
backwards compatibility and existing clients. Both endpoints require an authenticated
organization member and use the existing tenant-scoped investigation-context builder, which
returns 404 for an incident outside the caller's organization. The engine receives only that
already authorized `InvestigationContext`; it has no database session, tenant query, or tools.
Audit events record execution status and safe identifiers without logging context or evidence
content. Verified results are persisted tenant-scoped and returned. The frontend polls the
job endpoint every 1.5 seconds, stops on terminal status, and reloads saved results when the
job finishes; transient polling failures retry a bounded number of times.

When `OPENAI_API_KEY` is empty, provider use is disabled and the API returns a structured
failed result with `provider_unavailable`. The configured `OPENAI_BASE_URL` supports the
existing OpenAI-compatible setting. Timeout, retry count, exponential retry base, model,
and temperature come from backend settings. The example environment leaves the key empty.

## Graph

The per-request LangGraph uses typed state and a bounded path:

1. `prepare_context` validates the projected context and retrieved knowledge, bounds total
   size, and extracts the allowed opaque evidence handles, component names, lineage targets,
   and explicit lineage-completeness marker. Duplicate or oversized inputs fail closed as
   `invalid_context`.
2. `plan_investigation` records available and missing context sections plus evidence counts.
   When no opaque handles or no usable incident/knowledge evidence exist, it deterministically
   routes to `abstain` without calling the provider.
3. `abstain` emits a valid structured abstention (`abstained=true`,
   `insufficient_information=true`, no primary cause, no claims) with a stable reason.
4. `investigate` makes one structured model request that analyzes evidence and returns ranked
   taxonomy causes, claims, localization, impact, uncertainty, and limitations.
5. `verify_evidence` independently validates taxonomy IDs, evidence-handle shape and
   provenance, claim-to-cause links, primary-cause support, component references, and
   lineage-backed impact. It also allows one bounded correction when verification fails.
6. `correct_once` permits one model correction with static validation messages and the
   redacted prior structured result. A second invalid result fails closed.
7. `finalize` marks the graph successful only when verification passes; otherwise it sets a
   terminal error category.

The model call has no tools. Evidence and logs are untrusted user data, separated into
delimited user-message blocks under a fixed system instruction, with delimiter characters
escaped in JSON content. Historical knowledge from tenant-scoped RAG is passed as a separate
untrusted block with `rk_` handles and never treated as independent proof of current-incident
facts. The model receives taxonomy definitions but no evaluation scenario, ground truth,
expected citations, or ground-truth explanation.

## Contracts and evidence

The engine applies `model-input-v1`, which removes tenant and internal row IDs, redacts common
credential patterns, and maps evidence UUIDs to deterministic opaque handles. The local
handle-to-UUID map stays outside LangGraph state and provider input. Verified output claims
are mapped back to UUIDs only after the graph finishes.

The provider draft uses `ModelInvestigationDraft`; every cited handle must match
`^(ev|rk)_[0-9a-f]{24}$` and exist in the supplied context. `InvestigationResult` is
versioned as `investigation-result-v1.1`, exposes ranked taxonomy IDs and concise summaries
rather than chain-of-thought, records support, contradiction, and contextual claims, and
carries a redacted `abstention_reason` whenever the workflow abstains. A valid handle is a
provenance check; it does not prove that the cited text semantically supports the claim.

Localization distinguishes `confirmed`, `uncertain`, and `unknown`. Downstream impact uses
the evaluation contract's `known`, `no_impact`, and `unknown` values. Known targets must exist
in lineage evidence. `no_impact` requires an explicit complete lineage assessment; missing
lineage remains unknown. Abstention is a first-class outcome when evidence is absent,
insufficient, or conflicting, when citations cannot be validated, or when structured output
remains invalid after the single correction attempt.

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

Background investigation jobs cannot be cancelled from the API or UI. Aborted or cancelled is
not a supported investigation state. Pattern redaction cannot discover every secret. Prompt-injection resistance is layered
instruction handling and tool isolation, not a proof that hostile text cannot influence a
model. Model-reported confidence is not calibrated probability. No live provider call,
accuracy claim, or recovery behavior is included in this milestone. The synthetic ten-case
set is a development fixture, not a representative benchmark.
