"""Application service for read-only pipeline investigations."""

import asyncio
import logging
import time
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.ai.investigation import PROMPT_VERSION
from app.ai.investigation.errors import InvestigationError
from app.ai.investigation.graph import build_investigation_graph
from app.ai.investigation.provider import InvestigationProvider, configured_provider
from app.ai.investigation.schemas import (
    DraftLocalization,
    InvestigationHypothesis,
    InvestigationResult,
    KnowledgeCitation,
    KnowledgeEvidenceClaim,
    ModelInvestigationDraft,
)
from app.config import Settings, get_settings
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY
from app.observability.metrics import metrics
from app.rag.schemas import RetrievedKnowledge
from app.schemas.investigation import InvestigationContext
from app.schemas.investigation_model_input import (
    ModelInputProjectionError,
    project_investigation_context,
)
from app.security.redaction import redact_text

logger = logging.getLogger("datasentinel.ai.investigation")


def _context_incident_id(context: InvestigationContext) -> UUID | None:
    value = context.incident.get("id")
    try:
        return UUID(str(value)) if value else None
    except (ValueError, TypeError, AttributeError):
        return None


def _failure_result(
    *,
    investigation_id: UUID,
    incident_id: UUID | None,
    model_name: str,
    category: str,
    latency_ms: float | None,
) -> InvestigationResult:
    return InvestigationResult(
        investigation_id=investigation_id,
        incident_id=incident_id,
        execution_status="failed",
        grounding_status="generation_failed",
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
        error_category=category,
        latency_ms=latency_ms,
        limitations=["No diagnosis was returned because investigation execution failed."],
    )


def _measured_usage(records: list[dict[str, object]], key: str, *, incomplete: bool) -> int | None:
    values = [record.get(key) for record in records]
    if incomplete or not values or any(not isinstance(value, int) for value in values):
        return None
    return sum(values)


def _build_success_result(
    *,
    investigation_id: UUID,
    incident_id: UUID | None,
    state: dict[str, object],
    evidence_handle_to_uuid: dict[str, UUID],
    retrieved_knowledge: list[RetrievedKnowledge],
    latency_ms: float,
    settings: Settings,
) -> InvestigationResult:
    draft = ModelInvestigationDraft.model_validate(state["draft"])
    causes = DEFAULT_ROOT_CAUSE_TAXONOMY.by_id()
    ranked = [
        InvestigationHypothesis(
            root_cause_id=item.root_cause_id,
            root_cause_label=causes[item.root_cause_id].label,
            explanation=redact_text(item.explanation, 1_000),
            confidence=item.confidence,
            rank=index,
            missing_information=[redact_text(item, 500) for item in item.missing_information],
        )
        for index, item in enumerate(draft.ranked_root_causes, start=1)
    ]
    live_claims = []
    knowledge_claims = []
    knowledge_by_handle = {item.evidence_handle: item for item in retrieved_knowledge}
    for claim in draft.evidence_claims:
        live_handles = [
            handle for handle in claim.evidence_handles if handle in evidence_handle_to_uuid
        ]
        knowledge_handles = [
            handle for handle in claim.evidence_handles if handle in knowledge_by_handle
        ]
        safe_reasoning = redact_text(claim.reasoning, 500)
        if live_handles:
            live_claims.append(
                {
                    "claim_id": f"{claim.claim_id}-incident"
                    if knowledge_handles
                    else claim.claim_id,
                    "root_cause_id": claim.root_cause_id,
                    "cited_evidence_ids": [
                        evidence_handle_to_uuid[handle] for handle in live_handles
                    ],
                    "relationship": claim.relationship,
                    "reasoning": safe_reasoning,
                }
            )
        if knowledge_handles:
            knowledge_claims.append(
                KnowledgeEvidenceClaim(
                    claim_id=f"{claim.claim_id}-historical" if live_handles else claim.claim_id,
                    root_cause_id=claim.root_cause_id,
                    cited_knowledge_ids=[
                        knowledge_by_handle[handle].chunk_id for handle in knowledge_handles
                    ],
                    relationship=claim.relationship,
                    reasoning=safe_reasoning,
                )
            )
    records = state.get("usage_records", [])
    if not isinstance(records, list):
        records = []
    usage_incomplete = bool(state.get("usage_incomplete", False))
    latest = records[-1] if records and isinstance(records[-1], dict) else {}
    model_versions = [
        item.get("model_version")
        for item in records
        if isinstance(item, dict) and isinstance(item.get("model_version"), str)
    ]
    limitations = list(draft.limitations)
    grounding_status = "supported"
    retrieval_failed = bool(state.get("retrieval_failed", False))
    if draft.abstained:
        grounding_status = "retrieval_failed" if retrieval_failed else "insufficient_evidence"
    elif draft.primary_root_cause_id is not None:
        primary_claims = [
            claim
            for claim in draft.evidence_claims
            if claim.root_cause_id == draft.primary_root_cause_id
        ]
        live_support = any(
            claim.relationship.value == "supports"
            and any(handle in evidence_handle_to_uuid for handle in claim.evidence_handles)
            for claim in primary_claims
        )
        knowledge_support = any(
            claim.relationship.value == "supports"
            and any(handle in knowledge_by_handle for handle in claim.evidence_handles)
            for claim in primary_claims
        )
        has_contradiction = any(
            claim.relationship.value == "contradicts" for claim in primary_claims
        )
        if live_support and has_contradiction:
            grounding_status = "partially_supported"
            limitations.append(
                "The primary hypothesis has both supporting and contradictory evidence claims."
            )
        elif not live_support and knowledge_support:
            grounding_status = "partially_supported"
            limitations.append(
                "Historical knowledge supports the primary hypothesis; live incident evidence "
                "does not independently support it."
            )
    if retrieval_failed:
        limitations.append(
            "Historical knowledge retrieval failed; the result uses only live incident evidence."
        )
    projected = state.get("model_input", {})
    if isinstance(projected, dict):
        missing = projected.get("missing_information", [])
        if isinstance(missing, list):
            limitations.extend(str(item) for item in missing)
    knowledge_citations = [
        KnowledgeCitation(
            evidence_id=item.chunk_id,
            source_reference=redact_text(item.source_reference, 1_000),
            title=redact_text(item.title, 500),
            document_version=item.document_version,
            section_path=[redact_text(section, 500) for section in item.section_path],
            location=redact_text(item.location, 200) if item.location else None,
            retrieval_method=item.retrieval_method,
            final_rank=item.final_rank,
        )
        for item in retrieved_knowledge
    ]
    return InvestigationResult(
        investigation_id=investigation_id,
        incident_id=incident_id,
        execution_status="success",
        grounding_status=grounding_status,
        ranked_root_causes=ranked,
        primary_root_cause_id=draft.primary_root_cause_id,
        overall_confidence=draft.overall_confidence,
        abstained=draft.abstained,
        insufficient_information=draft.insufficient_information,
        abstention_reason=(
            redact_text(draft.abstention_reason, 1_000)
            if draft.abstention_reason
            else (
                "The available evidence is insufficient to support a root-cause conclusion."
                if draft.abstained
                else None
            )
        ),
        investigation_summary=redact_text(draft.investigation_summary, 2_000),
        evidence_claims=live_claims,
        knowledge_claims=knowledge_claims,
        retrieved_knowledge=knowledge_citations,
        attributed_component_ids=draft.attributed_component_ids,
        localization=DraftLocalization(
            status=draft.localization.status,
            component_type=draft.localization.component_type,
            component_id=draft.localization.component_id,
            explanation=redact_text(draft.localization.explanation, 500),
        ),
        downstream_impact=draft.downstream_impact,
        limitations=sorted({redact_text(item, 500) for item in limitations if item}),
        model_name=(
            latest.get("model_name")
            if isinstance(latest.get("model_name"), str)
            else settings.openai_model
        ),
        model_version=model_versions[-1] if model_versions else None,
        input_tokens=_measured_usage(records, "input_tokens", incomplete=usage_incomplete),
        output_tokens=_measured_usage(records, "output_tokens", incomplete=usage_incomplete),
        estimated_cost_usd=None,
        latency_ms=latency_ms,
    )


async def investigate_context(
    context: InvestigationContext,
    *,
    incident_id: UUID | None = None,
    provider: InvestigationProvider | None = None,
    settings: Settings | None = None,
    retrieved_knowledge: list[RetrievedKnowledge] | None = None,
    retrieval_failed: bool = False,
) -> InvestigationResult:
    """Investigate an already-authorized context; no database access occurs here."""
    effective_settings = settings or get_settings()
    investigation_id = uuid4()
    context_incident_id = _context_incident_id(context)
    if (
        incident_id is not None
        and context_incident_id is not None
        and incident_id != context_incident_id
    ):
        return _failure_result(
            investigation_id=investigation_id,
            incident_id=context_incident_id,
            model_name=effective_settings.openai_model,
            category="invalid_context",
            latency_ms=0.0,
        )
    incident_id = incident_id or context_incident_id
    knowledge = retrieved_knowledge or []
    started = time.monotonic()
    metrics.incr("datasentinel_ai_investigations_total", outcome="started")
    logger.info(
        "AI investigation started",
        extra={"event": "ai.investigation.started", "investigation_id": str(investigation_id)},
    )
    try:
        projected = project_investigation_context(context)
    except ModelInputProjectionError:
        elapsed = max(0.0, (time.monotonic() - started) * 1_000)
        metrics.incr("datasentinel_ai_investigation_duration_ms_total", elapsed)
        result = _failure_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            model_name=effective_settings.openai_model,
            category="invalid_context",
            latency_ms=elapsed,
        )
        metrics.incr("datasentinel_ai_investigations_total", outcome="failed")
        return result

    try:
        selected_provider = provider or configured_provider(effective_settings)
    except InvestigationError as exc:
        elapsed = max(0.0, (time.monotonic() - started) * 1_000)
        metrics.incr("datasentinel_ai_investigation_duration_ms_total", elapsed)
        metrics.incr("datasentinel_ai_investigations_total", outcome="failed")
        logger.warning(
            "AI investigation provider unavailable",
            extra={"event": "ai.investigation.failed", "category": exc.category},
        )
        return _failure_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            model_name=effective_settings.openai_model,
            category=exc.category,
            latency_ms=elapsed,
        )

    graph = build_investigation_graph(selected_provider)
    initial_state = {
        "model_input": projected.model_input.model_dump(mode="json"),
        "retrieved_knowledge": [item.model_dump(mode="json") for item in knowledge],
        "retrieval_failed": retrieval_failed,
    }
    try:
        state = await asyncio.wait_for(
            graph.ainvoke(
                initial_state,
                config={"recursion_limit": 8},
            ),
            timeout=effective_settings.ai_investigation_timeout_seconds,
        )
    except asyncio.CancelledError:
        elapsed = max(0.0, (time.monotonic() - started) * 1_000)
        metrics.incr("datasentinel_ai_investigation_duration_ms_total", elapsed)
        metrics.incr("datasentinel_ai_investigations_total", outcome="cancelled")
        logger.info(
            "AI investigation cancelled",
            extra={
                "event": "ai.investigation.cancelled",
                "investigation_id": str(investigation_id),
            },
        )
        raise
    except TimeoutError:
        elapsed = max(0.0, (time.monotonic() - started) * 1_000)
        metrics.incr("datasentinel_ai_investigations_total", outcome="failed")
        metrics.incr("datasentinel_ai_investigation_duration_ms_total", elapsed)
        return _failure_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            model_name=effective_settings.openai_model,
            category="provider_timeout",
            latency_ms=elapsed,
        )
    except Exception as exc:
        elapsed = max(0.0, (time.monotonic() - started) * 1_000)
        metrics.incr("datasentinel_ai_investigations_total", outcome="failed")
        metrics.incr("datasentinel_ai_investigation_duration_ms_total", elapsed)
        logger.error(
            "AI investigation workflow failed",
            extra={
                "event": "ai.investigation.failed",
                "investigation_id": str(investigation_id),
                "category": "internal_error",
                "exception_type": type(exc).__name__,
            },
        )
        return _failure_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            model_name=effective_settings.openai_model,
            category="internal_error",
            latency_ms=elapsed,
        )

    elapsed = max(0.0, (time.monotonic() - started) * 1_000)
    metrics.incr("datasentinel_ai_investigation_duration_ms_total", elapsed)
    if state.get("final_status") != "success":
        category = state.get("terminal_error_category") or "invalid_model_output"
        metrics.incr("datasentinel_ai_investigations_total", outcome="failed")
        if category == "invalid_model_output":
            metrics.incr("datasentinel_ai_validation_failures_total")
        logger.warning(
            "AI investigation did not produce a verified result",
            extra={
                "event": "ai.investigation.failed",
                "investigation_id": str(investigation_id),
                "category": category,
                "correction_attempts": state.get("correction_attempts", 0),
            },
        )
        return _failure_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            model_name=effective_settings.openai_model,
            category=str(category),
            latency_ms=elapsed,
        )

    try:
        result = _build_success_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            state=state,
            evidence_handle_to_uuid=projected.evidence_handle_to_uuid,
            retrieved_knowledge=knowledge,
            latency_ms=elapsed,
            settings=effective_settings,
        )
    except (KeyError, TypeError, ValidationError):
        metrics.incr("datasentinel_ai_investigations_total", outcome="failed")
        metrics.incr("datasentinel_ai_validation_failures_total")
        return _failure_result(
            investigation_id=investigation_id,
            incident_id=incident_id,
            model_name=effective_settings.openai_model,
            category="invalid_model_output",
            latency_ms=elapsed,
        )

    metrics.incr("datasentinel_ai_investigations_total", outcome="success")
    if result.abstained:
        metrics.incr("datasentinel_ai_investigations_total", outcome="abstained")
    logger.info(
        "AI investigation completed",
        extra={
            "event": "ai.investigation.completed",
            "investigation_id": str(investigation_id),
            "execution_status": result.execution_status,
            "abstained": result.abstained,
            "latency_ms": elapsed,
            "input_tokens": result.input_tokens,
            "output_tokens": result.output_tokens,
        },
    )
    return result
