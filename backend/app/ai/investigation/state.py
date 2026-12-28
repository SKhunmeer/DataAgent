"""Per-request LangGraph state; contains only projected, redacted context."""

from typing import Any, TypedDict


class InvestigationState(TypedDict, total=False):
    model_input: dict[str, Any]
    retrieved_knowledge: list[dict[str, Any]]
    retrieval_failed: bool
    evidence_handles: list[str]
    component_ids: list[str]
    lineage_targets: list[str]
    lineage_assessment_complete: bool
    correction_errors: list[str]
    correction_attempts: int
    draft: dict[str, Any] | None
    validation_errors: list[str]
    terminal_error_category: str | None
    usage_records: list[dict[str, Any]]
    final_status: str
