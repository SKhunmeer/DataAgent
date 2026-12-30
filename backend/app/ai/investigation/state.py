"""Per-request LangGraph state; contains only projected, redacted context."""

from typing import Any, TypedDict


class InvestigationPlan(TypedDict):
    available_sections: list[str]
    missing_sections: list[str]
    missing_information: list[str]
    evidence_handle_count: int
    historical_knowledge_count: int
    requires_abstention: bool
    abstention_reason: str | None


class InvestigationState(TypedDict, total=False):
    model_input: dict[str, Any]
    retrieved_knowledge: list[dict[str, Any]]
    retrieval_failed: bool
    evidence_handles: list[str]
    component_ids: list[str]
    lineage_targets: list[str]
    lineage_assessment_complete: bool
    plan: InvestigationPlan
    terminal_abstention: bool
    abstention_reason: str | None
    correction_errors: list[str]
    correction_attempts: int
    draft: dict[str, Any] | None
    validation_errors: list[str]
    terminal_error_category: str | None
    usage_records: list[dict[str, Any]]
    usage_incomplete: bool
    final_status: str
