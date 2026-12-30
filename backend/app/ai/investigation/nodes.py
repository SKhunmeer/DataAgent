"""Context, model, verification, correction, and finalization graph nodes."""

import json
from typing import Any, Literal

from pydantic import ValidationError

from app.ai.investigation.errors import InvestigationError, ProviderResponseError
from app.ai.investigation.provider import InvestigationProvider
from app.ai.investigation.schemas import (
    DraftLocalization,
    ModelInvestigationDraft,
    ProviderResponse,
)
from app.ai.investigation.state import InvestigationPlan, InvestigationState
from app.evaluation.schemas import DownstreamImpact
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY
from app.observability.metrics import metrics
from app.rag.schemas import RetrievedKnowledge
from app.schemas.investigation_model_input import (
    MAX_MODEL_INPUT_BYTES,
    InvestigationModelInput,
)

MAX_RETRIEVED_KNOWLEDGE_BYTES = 64_000
SECTION_NAMES = (
    "pipeline",
    "failed_run",
    "failed_tasks",
    "errors",
    "logs",
    "configuration",
    "historical_runs",
    "schema_context",
    "lineage_context",
)


def _walk(value: Any, key: str = "") -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            if child_key in {"task_id", "component_id", "target_key", "name", "task_name"}:
                if isinstance(child_value, str) and child_value:
                    found.add(child_value)
            found.update(_walk(child_value, child_key))
    elif isinstance(value, list):
        for item in value:
            found.update(_walk(item, key))
    return found


def _lineage_targets(context: InvestigationModelInput) -> set[str]:
    found: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"target_key", "downstream_targets"}:
                    if isinstance(item, str):
                        found.add(item)
                    elif isinstance(item, list):
                        found.update(str(target) for target in item if isinstance(target, str))
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit([item for item in context.lineage_context.items])
    return found


def _lineage_assessment_complete(context: InvestigationModelInput) -> bool:
    def visit(value: Any) -> bool:
        if isinstance(value, dict):
            return value.get("impact_assessment_complete") is True or any(
                visit(item) for item in value.values()
            )
        if isinstance(value, list):
            return any(visit(item) for item in value)
        return False

    return visit(context.lineage_context.items)


def prepare_context(state: InvestigationState) -> InvestigationState:
    try:
        context = InvestigationModelInput.model_validate(state["model_input"])
        serialized = json.dumps(
            context.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )
        if len(serialized.encode("utf-8")) > MAX_MODEL_INPUT_BYTES:
            return {"terminal_error_category": "invalid_context"}
        handles = [item.id for item in context.evidence_references]
        knowledge = [
            RetrievedKnowledge.model_validate(item) for item in state.get("retrieved_knowledge", [])
        ]
        knowledge_size = len(
            json.dumps(
                [item.model_dump(mode="json") for item in knowledge],
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        if knowledge_size > MAX_RETRIEVED_KNOWLEDGE_BYTES:
            return {"terminal_error_category": "invalid_context"}
        handles.extend(item.evidence_handle for item in knowledge)
        if len(handles) != len(set(handles)):
            return {"terminal_error_category": "invalid_context"}
        component_ids = _walk(context.model_dump(mode="json"))
        return {
            "model_input": context.model_dump(mode="json"),
            "retrieved_knowledge": [item.model_dump(mode="json") for item in knowledge],
            "evidence_handles": handles,
            "component_ids": sorted(component_ids),
            "lineage_targets": sorted(_lineage_targets(context)),
            "lineage_assessment_complete": _lineage_assessment_complete(context),
            "retrieval_failed": bool(state.get("retrieval_failed", False)),
            "correction_attempts": 0,
            "correction_errors": [],
            "validation_errors": [],
            "usage_records": [],
        }
    except (ValidationError, KeyError, TypeError, ValueError):
        return {"terminal_error_category": "invalid_context"}


def plan_investigation(state: InvestigationState) -> InvestigationState:
    """Build a deterministic plan and short-circuit when no usable evidence exists."""
    if state.get("terminal_error_category"):
        return {}
    try:
        context = InvestigationModelInput.model_validate(state["model_input"])
    except (ValidationError, KeyError, TypeError, ValueError):
        return {"terminal_error_category": "invalid_context"}
    available_sections = [
        name for name in SECTION_NAMES if getattr(context, name).status == "available"
    ]
    missing_sections = [name for name in SECTION_NAMES if name not in available_sections]
    section_evidence_available = any(
        bool(getattr(context, name).items) for name in available_sections
    )
    knowledge_count = len(state.get("retrieved_knowledge", []))
    handles = state.get("evidence_handles", [])
    requires_abstention = not handles or (not section_evidence_available and not knowledge_count)
    abstention_reason = (
        "No usable incident evidence or historical knowledge was available."
        if requires_abstention
        else None
    )
    plan: InvestigationPlan = {
        "available_sections": available_sections,
        "missing_sections": missing_sections,
        "missing_information": list(context.missing_information),
        "evidence_handle_count": len(handles),
        "historical_knowledge_count": knowledge_count,
        "requires_abstention": requires_abstention,
        "abstention_reason": abstention_reason,
    }
    update: InvestigationState = {
        "plan": plan,
        "terminal_abstention": requires_abstention,
    }
    if abstention_reason:
        update["abstention_reason"] = abstention_reason
    return update


def abstain(state: InvestigationState) -> InvestigationState:
    """Produce a valid structured abstention when planning finds no usable evidence."""
    if state.get("terminal_error_category"):
        return {}
    reason = state.get("abstention_reason") or (
        "No usable incident evidence or historical knowledge was available."
    )
    draft = ModelInvestigationDraft(
        ranked_root_causes=[],
        primary_root_cause_id=None,
        overall_confidence=0.0,
        abstained=True,
        insufficient_information=True,
        abstention_reason=reason,
        investigation_summary=reason,
        evidence_claims=[],
        localization=DraftLocalization(status="unknown"),
        downstream_impact=DownstreamImpact(status="unknown"),
        attributed_component_ids=[],
        limitations=["No root cause is asserted because no usable evidence was available."],
    )
    return {
        "draft": draft.model_dump(mode="json"),
        "abstention_reason": reason,
    }


def _usage_record(response: ProviderResponse) -> dict[str, Any]:
    return {
        "model_name": response.model_name,
        "model_version": response.model_version,
        "input_tokens": response.input_tokens,
        "output_tokens": response.output_tokens,
        "request_latency_ms": response.request_latency_ms,
        "retries": response.retries,
    }


async def investigate(
    state: InvestigationState,
    provider: InvestigationProvider,
) -> InvestigationState:
    context = InvestigationModelInput.model_validate(state["model_input"])
    knowledge = [
        RetrievedKnowledge.model_validate(item) for item in state.get("retrieved_knowledge", [])
    ]
    try:
        response = (
            await provider.investigate(context, retrieved_knowledge=knowledge)
            if knowledge
            else await provider.investigate(context)
        )
    except ProviderResponseError:
        return {
            "draft": None,
            "correction_attempts": 0,
            "correction_errors": ["Provider returned malformed structured output."],
            "validation_errors": ["Provider returned malformed structured output."],
            "usage_incomplete": True,
        }
    except InvestigationError as exc:
        return {"terminal_error_category": exc.category, "usage_incomplete": True}
    return {
        "draft": response.draft.model_dump(mode="json"),
        "usage_records": [*state.get("usage_records", []), _usage_record(response)],
        "usage_incomplete": bool(state.get("usage_incomplete", False) or response.retries),
    }


def verify_draft(state: InvestigationState) -> InvestigationState:
    if state.get("terminal_error_category"):
        return {"validation_errors": []}
    draft_data = state.get("draft")
    if draft_data is None:
        issues = state.get("correction_errors") or ["Structured investigation output is missing."]
        if state.get("correction_attempts", 0) >= 1:
            return {"validation_errors": issues, "terminal_error_category": "invalid_model_output"}
        return {"validation_errors": issues}

    try:
        draft = ModelInvestigationDraft.model_validate(draft_data)
    except ValidationError:
        issues = ["Structured investigation output failed schema validation."]
        if state.get("correction_attempts", 0) >= 1:
            return {"validation_errors": issues, "terminal_error_category": "invalid_model_output"}
        return {"validation_errors": issues, "correction_errors": issues}

    issues: list[str] = []
    taxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY.by_id()
    ranked_ids = {item.root_cause_id for item in draft.ranked_root_causes}
    for cause_id in ranked_ids:
        if cause_id not in taxonomy:
            issues.append("A hypothesis uses an unknown root cause ID.")
    available_handles = set(state.get("evidence_handles", []))
    for claim in draft.evidence_claims:
        if claim.root_cause_id not in taxonomy:
            issues.append("An evidence claim uses an unknown root cause ID.")
        if any(handle not in available_handles for handle in claim.evidence_handles):
            issues.append("An evidence claim references an unknown evidence handle.")
    for cause_id in ranked_ids:
        if not any(claim.root_cause_id == cause_id for claim in draft.evidence_claims):
            issues.append("Every ranked hypothesis requires an evidence claim.")
    if not draft.abstained and draft.primary_root_cause_id is not None:
        if not any(
            claim.root_cause_id == draft.primary_root_cause_id
            and claim.relationship.value == "supports"
            for claim in draft.evidence_claims
        ):
            issues.append("Primary hypothesis requires at least one supporting evidence claim.")
    if draft.localization.status != "unknown":
        if draft.localization.component_id not in set(state.get("component_ids", [])):
            issues.append("Localization references a component absent from the supplied context.")
    component_ids = set(state.get("component_ids", []))
    if any(item not in component_ids for item in draft.attributed_component_ids):
        issues.append("An attributed component is absent from the supplied context.")
    if draft.downstream_impact.status == "known":
        if any(
            target not in set(state.get("lineage_targets", []))
            for target in draft.downstream_impact.affected_targets
        ):
            issues.append("Downstream impact names a target absent from lineage evidence.")
    if draft.downstream_impact.status == "no_impact" and not state.get(
        "lineage_assessment_complete", False
    ):
        issues.append("No downstream impact requires an explicit complete lineage assessment.")

    if issues:
        unique_issues = sorted(set(issues))
        if state.get("correction_attempts", 0) >= 1:
            return {
                "validation_errors": unique_issues,
                "terminal_error_category": "invalid_model_output",
            }
        return {"validation_errors": unique_issues, "correction_errors": unique_issues}
    return {"draft": draft.model_dump(mode="json"), "validation_errors": []}


async def correct_once(
    state: InvestigationState,
    provider: InvestigationProvider,
) -> InvestigationState:
    if state.get("correction_attempts", 0) >= 1:
        return {"terminal_error_category": "invalid_model_output"}
    metrics.incr("datasentinel_ai_correction_attempts_total")
    context = InvestigationModelInput.model_validate(state["model_input"])
    knowledge = [
        RetrievedKnowledge.model_validate(item) for item in state.get("retrieved_knowledge", [])
    ]
    previous = state.get("draft")
    try:
        correction_kwargs: dict[str, Any] = {
            "correction_errors": state.get("correction_errors", []),
            "prior_draft": previous,
        }
        if knowledge:
            correction_kwargs["retrieved_knowledge"] = knowledge
        response = await provider.investigate(context, **correction_kwargs)
    except InvestigationError as exc:
        return {
            "draft": None,
            "correction_attempts": 1,
            "terminal_error_category": (
                "invalid_model_output" if isinstance(exc, ProviderResponseError) else exc.category
            ),
            "validation_errors": ["Bounded correction attempt failed."],
            "usage_incomplete": True,
        }
    return {
        "draft": response.draft.model_dump(mode="json"),
        "correction_attempts": 1,
        "correction_errors": [],
        "usage_records": [*state.get("usage_records", []), _usage_record(response)],
        "usage_incomplete": bool(state.get("usage_incomplete", False) or response.retries),
    }


def route_after_preparation(state: InvestigationState) -> Literal["plan", "finalize"]:
    return "finalize" if state.get("terminal_error_category") else "plan"


def route_after_plan(
    state: InvestigationState,
) -> Literal["investigate", "abstain", "finalize"]:
    if state.get("terminal_error_category"):
        return "finalize"
    return "abstain" if state.get("terminal_abstention") else "investigate"


def route_after_verification(state: InvestigationState) -> Literal["correct", "finalize"]:
    if state.get("terminal_error_category") or not state.get("validation_errors"):
        return "finalize"
    if state.get("correction_attempts", 0) < 1:
        return "correct"
    return "finalize"


def finalize(state: InvestigationState) -> InvestigationState:
    return {"final_status": "failed" if state.get("terminal_error_category") else "success"}
