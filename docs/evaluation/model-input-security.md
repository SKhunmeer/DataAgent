# Investigation model-input security boundary

The production `InvestigationContext` v1.0 remains unchanged. Any future external model
adapter should call `project_investigation_context` and serialize only the returned
`ProjectedInvestigationContext.model_input`. The companion UUID lookup map is local adapter
state used to translate opaque evidence handles back to production evidence references; it
must never be serialized, logged, or sent to a provider.

## Projection contract

The projection is deterministic and versioned as `model-input-v1`. It validates the source
context, checks its byte size, recursively sanitizes content, and enforces a second size
check after projection.

| Data | Treatment | Reason |
| --- | --- | --- |
| Incident title, description, state, severity, source, classification, opened time | Retained and pattern-redacted | Failure symptoms and timing can help diagnosis. |
| Pipeline/task names, task IDs, statuses, dependency and execution facts | Retained; free text is redacted | Stable task IDs support failure localization; tenant and DB row IDs are unnecessary. |
| Evidence UUIDs | Replaced with deterministic opaque `ev_…` handles | References remain stable within context without exposing database identifiers. |
| Evidence source/type and observed/collected times | Retained and source text redacted | Provenance and chronology matter for evidence-grounded analysis. |
| Organization/tenant/workspace/account, incident, pipeline-run, task-run, config, edge and external resource IDs | Removed | These internal identifiers are not needed for diagnosis and can reveal tenancy or infrastructure layout. |
| Task IDs and lineage `target_key` values | Retained | Task IDs localize failure. Dataset/lineage endpoint names support downstream impact reasoning and are not database row IDs. |
| External source/content references and collection metadata | Removed | They can expose internal URLs, storage locations, or implementation details. |
| Credential-like keys and common secret patterns | Replaced with redaction markers | Prevent common credentials from entering future model input. |
| Ground truth and evaluation labels | Not part of the production context and never accepted as projection input | Evaluation metadata must remain offline-only. |

Task and component identifiers inside diagnostic facts are retained where they are required
to locate a failure. The projection does not claim complete secret or prompt-injection
detection. Logs, configuration, error messages, and evidence descriptions remain untrusted
text and require clear delimiting and instruction hierarchy in any future prompt. The
projection has no provider calls and does not implement LLM safeguards.
