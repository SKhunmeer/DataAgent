"""Live orchestration that connects synthetic scenarios to the production investigator."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.investigation import PROMPT_VERSION
from app.ai.investigation.errors import InvestigationError
from app.ai.investigation.provider import InvestigationProvider, configured_provider
from app.ai.investigation.schemas import InvestigationResult
from app.ai.investigation.service import investigate_context
from app.config import Settings, get_settings
from app.evaluation import EVALUATOR_VERSION
from app.evaluation.loader import load_dataset, validate_dataset
from app.evaluation.metrics import evaluate_predictions
from app.evaluation.schemas import (
    EvaluationDataset,
    EvaluationPrediction,
    EvaluationReport,
    EvaluationScenario,
    PredictionFile,
    ScenarioEvaluationResult,
)
from app.schemas.investigation import InvestigationContext
from app.schemas.investigation_model_input import (
    ModelInputProjectionError,
    project_investigation_context,
)
from app.security.redaction import redact_text

logger = logging.getLogger("datasentinel.evaluation.live")
LIVE_REPORT_VERSION = "live-evaluation-run-v1"


class EvaluationConfigurationError(RuntimeError):
    """Safe, typed preflight or provider-construction failure."""

    def __init__(self, code: str, missing_settings: list[str] | None = None) -> None:
        self.code = code
        self.missing_settings = missing_settings or []
        super().__init__(code)


class ProviderReadiness(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["openai-compatible"] = "openai-compatible"
    model_name: str
    ready: bool
    missing_settings: list[str] = Field(default_factory=list)


class LiveScenarioReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    expected_root_cause_id: str | None
    expected_acceptable_root_cause_ids: list[str]
    predicted_root_cause_ids: list[str]
    root_cause_correct: bool | None
    abstained: bool
    invalid_cited_evidence_ids: list[str]
    citation_validity: float | None
    localization_status: str | None
    localization_component_id: str | None
    downstream_impact_status: str | None
    downstream_impact_targets: list[str]
    latency_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    execution_status: Literal["success", "failed"]
    error_category: str | None
    observed_summary: str
    prediction: EvaluationPrediction
    evaluation: ScenarioEvaluationResult


class LiveEvaluationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    report_version: Literal["live-evaluation-run-v1"] = LIVE_REPORT_VERSION
    provider: Literal["openai-compatible"] = "openai-compatible"
    model_name: str
    dataset_version: str
    evaluator_version: str = EVALUATOR_VERSION
    root_cause_taxonomy_version: str
    execution_timestamp: datetime
    total_evaluation_duration_ms: float = Field(ge=0)
    total_scenarios: int = Field(ge=0)
    successful_investigations: int = Field(ge=0)
    failed_investigations: int = Field(ge=0)
    missing_predictions: int = Field(ge=0)
    offline_evaluation: EvaluationReport
    scenarios: list[LiveScenarioReport]


Investigator = Callable[..., Awaitable[InvestigationResult]]


def check_provider_readiness(settings: Settings | None = None) -> ProviderReadiness:
    """Check only non-secret configuration presence; never expose credential values."""
    current = settings or get_settings()
    missing: list[str] = []
    if not current.openai_api_key.strip():
        missing.append("OPENAI_API_KEY")
    if not current.openai_base_url.strip():
        missing.append("OPENAI_BASE_URL")
    if not current.openai_model.strip():
        missing.append("OPENAI_MODEL")
    return ProviderReadiness(
        model_name=current.openai_model or "unconfigured",
        ready=not missing,
        missing_settings=missing,
    )


def load_live_dataset(path: str | Path) -> EvaluationDataset:
    """Load and validate dataset before any provider is constructed."""
    return load_dataset(path)


def _prediction_for_runner_failure(scenario_id: str, model_name: str) -> EvaluationPrediction:
    return EvaluationPrediction(
        scenario_id=scenario_id,
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
        execution_status="failed",
        error_category="runner_error",
    )


def _sanitize_prediction(prediction: EvaluationPrediction) -> EvaluationPrediction:
    """Reapply shared pattern redaction to generated text before it reaches report files."""
    data = prediction.model_dump(mode="json")
    for field_name in (
        "model_name",
        "model_version",
        "predicted_root_cause_label",
        "predicted_root_cause",
        "failure_localization_id",
        "error_category",
    ):
        value = data.get(field_name)
        if isinstance(value, str):
            data[field_name] = redact_text(value, 500)
    data["attributed_component_ids"] = [
        redact_text(value, 500) for value in prediction.attributed_component_ids
    ]
    data["model_version"] = (
        redact_text(prediction.model_version, 200) if prediction.model_version else None
    )
    data["claims"] = [
        {
            **claim.model_dump(mode="json"),
            "claim_id": redact_text(claim.claim_id, 100),
            "reasoning": redact_text(claim.reasoning, 1_000),
        }
        for claim in prediction.claims
    ]
    return EvaluationPrediction.model_validate(data)


def _scenario_context(scenario: EvaluationScenario) -> InvestigationContext:
    """Build production context from model-visible fields and prevalidate projection."""
    context = InvestigationContext.model_validate(scenario.model_visible_context())
    project_investigation_context(context)
    return context


def _scenario_report(
    scenario: EvaluationScenario,
    prediction: EvaluationPrediction,
    scored: ScenarioEvaluationResult,
    result: InvestigationResult | None,
) -> LiveScenarioReport:
    context_evidence = {item.id for item in scenario.investigation_context.evidence_references}
    cited = set(prediction.cited_evidence_ids)
    for claim in prediction.claims:
        cited.update(claim.cited_evidence_ids)
    invalid = sorted(str(item) for item in cited - context_evidence)
    if prediction.execution_status == "success":
        observed = (
            "Abstained from diagnosis as requested by model output."
            if prediction.abstained
            else (
                "Predicted an accepted root-cause identity."
                if scored.root_cause_correct
                else f"Predicted {scored.predicted_root_cause_id or 'no cause'}; expected "
                f"{scored.expected_root_cause_id or 'no labelled cause'}."
            )
        )
    else:
        observed = f"Investigation failed ({prediction.error_category or 'unknown'})."
    return LiveScenarioReport(
        scenario_id=scenario.scenario_id,
        expected_root_cause_id=scored.expected_root_cause_id,
        expected_acceptable_root_cause_ids=scenario.ground_truth.acceptable_root_cause_ids,
        predicted_root_cause_ids=[
            item.root_cause_id or item.root_cause or "unknown"
            for item in prediction.ranked_root_causes
        ],
        root_cause_correct=scored.root_cause_correct,
        abstained=prediction.abstained,
        invalid_cited_evidence_ids=invalid,
        citation_validity=scored.evidence_citation_validity,
        localization_status=(result.localization.status if result is not None else None),
        localization_component_id=(
            result.localization.component_id if result is not None else None
        ),
        downstream_impact_status=(
            prediction.downstream_impact.status if prediction.downstream_impact else None
        ),
        downstream_impact_targets=(
            prediction.downstream_impact.affected_targets if prediction.downstream_impact else []
        ),
        latency_ms=prediction.latency_ms,
        input_tokens=prediction.input_tokens,
        output_tokens=prediction.output_tokens,
        execution_status=prediction.execution_status,
        error_category=prediction.error_category,
        observed_summary=observed,
        prediction=prediction,
        evaluation=scored,
    )


async def run_live_evaluation(
    dataset: EvaluationDataset,
    *,
    settings: Settings | None = None,
    provider: InvestigationProvider | None = None,
    investigator: Investigator | None = None,
    execution_timestamp: datetime | None = None,
    top_k: int = 3,
) -> LiveEvaluationReport:
    """Run every scenario through the production investigation service sequentially."""
    current = settings or get_settings()
    validate_dataset(dataset)
    if top_k < 1:
        raise ValueError("top_k must be at least 1")
    readiness = check_provider_readiness(current)
    if not readiness.ready:
        raise EvaluationConfigurationError(
            "provider_configuration_missing", readiness.missing_settings
        )

    if provider is None:
        try:
            provider = configured_provider(current)
        except InvestigationError as exc:
            raise EvaluationConfigurationError("provider_initialization_failed") from exc

    selected_investigator = investigator or investigate_context
    timestamp = execution_timestamp or datetime.now(UTC)
    if timestamp.tzinfo is None:
        raise ValueError("execution_timestamp must be timezone-aware")

    contexts: dict[str, InvestigationContext | None] = {}
    for scenario in dataset.scenarios:
        try:
            contexts[scenario.scenario_id] = _scenario_context(scenario)
        except (ValueError, ModelInputProjectionError):
            contexts[scenario.scenario_id] = None

    started = time.perf_counter()
    predictions: list[EvaluationPrediction] = []
    results: dict[str, InvestigationResult | None] = {}
    for scenario in dataset.scenarios:
        context = contexts[scenario.scenario_id]
        if context is None:
            predictions.append(
                _prediction_for_runner_failure(scenario.scenario_id, current.openai_model)
            )
            results[scenario.scenario_id] = None
            logger.warning(
                "Live evaluation scenario context failed validation",
                extra={
                    "event": "evaluation.live.scenario_failed",
                    "scenario_id": scenario.scenario_id,
                },
            )
            continue
        try:
            result = await selected_investigator(context, provider=provider, settings=current)
            prediction = _sanitize_prediction(result.to_evaluation_prediction(scenario.scenario_id))
            results[scenario.scenario_id] = result
        except Exception as exc:
            logger.warning(
                "Live evaluation scenario failed",
                extra={
                    "event": "evaluation.live.scenario_failed",
                    "scenario_id": scenario.scenario_id,
                    "exception_type": type(exc).__name__,
                },
            )
            prediction = _prediction_for_runner_failure(scenario.scenario_id, current.openai_model)
            results[scenario.scenario_id] = None
        predictions.append(prediction)

    duration_ms = max(0.0, (time.perf_counter() - started) * 1_000)
    prediction_file = PredictionFile(
        dataset_version=dataset.dataset_version,
        root_cause_taxonomy_version=dataset.root_cause_taxonomy_version,
        predictions=predictions,
    )
    scored_report = evaluate_predictions(
        dataset,
        prediction_file,
        top_k=top_k,
        evaluated_at=timestamp,
    )
    scores = {item.scenario_id: item for item in scored_report.scenario_results}
    scenario_reports = [
        _scenario_report(
            scenario,
            prediction,
            scores[scenario.scenario_id],
            results[scenario.scenario_id],
        )
        for scenario, prediction in zip(dataset.scenarios, predictions, strict=True)
    ]
    return LiveEvaluationReport(
        model_name=current.openai_model,
        dataset_version=dataset.dataset_version,
        root_cause_taxonomy_version=dataset.root_cause_taxonomy_version,
        execution_timestamp=timestamp,
        total_evaluation_duration_ms=duration_ms,
        total_scenarios=len(dataset.scenarios),
        successful_investigations=sum(item.execution_status == "success" for item in predictions),
        failed_investigations=sum(item.execution_status == "failed" for item in predictions),
        missing_predictions=scored_report.missing_predictions,
        offline_evaluation=scored_report,
        scenarios=scenario_reports,
    )


def predictions_from_live_report(report: LiveEvaluationReport) -> PredictionFile:
    """Extract the versioned prediction file for the existing standalone evaluator."""
    return PredictionFile(
        dataset_version=report.dataset_version,
        root_cause_taxonomy_version=report.root_cause_taxonomy_version,
        predictions=[item.prediction for item in report.scenarios],
    )


def serialize_live_report(report: LiveEvaluationReport) -> str:
    """Stable JSON encoding for a fixed report object."""
    import json

    return (
        json.dumps(report.model_dump(mode="json"), sort_keys=True, indent=2, ensure_ascii=False)
        + "\n"
    )


def render_live_summary(report: LiveEvaluationReport) -> str:
    score = report.offline_evaluation

    def percent(value: float | None) -> str:
        return "not measured" if value is None else f"{value:.1%}"

    total_input = score.total_input_tokens
    total_output = score.total_output_tokens
    total_cost = score.total_estimated_cost_usd
    lines = [
        f"DataSentinel live evaluation {report.report_version}",
        f"Provider/model: {report.provider} / {report.model_name}",
        f"Dataset/evaluator: {report.dataset_version} / {report.evaluator_version}",
        f"Scenarios: {report.total_scenarios}; successful: {report.successful_investigations}; "
        f"failed: {report.failed_investigations}; missing: {report.missing_predictions}",
        f"Root-cause accuracy: {percent(score.root_cause_accuracy)}; "
        f"top-{score.top_k}: {percent(score.top_k_accuracy)}",
        f"Evidence precision/recall/F1: {percent(score.evidence_precision)} / "
        f"{percent(score.evidence_recall)} / {percent(score.evidence_f1)}",
        f"Attribution F1: {percent(score.evidence_attribution_f1)}; "
        f"localization: {percent(score.failure_localization_accuracy)}; "
        f"downstream impact: {percent(score.downstream_impact_accuracy)}",
        f"Abstention rate/correctness: {percent(score.abstention_rate)} / "
        f"{percent(score.abstention_accuracy)}",
        f"Duration: {report.total_evaluation_duration_ms:.1f} ms; tokens input/output: "
        f"{total_input if total_input is not None else 'not reported'} / "
        f"{total_output if total_output is not None else 'not reported'}; "
        f"estimated cost: {total_cost if total_cost is not None else 'not reported'}",
        "",
        "Scenario results:",
    ]
    for item in report.scenarios:
        lines.append(
            f"- {item.scenario_id}: expected={item.expected_root_cause_id or 'unknown'}, "
            f"predicted={','.join(item.predicted_root_cause_ids) or 'none'}, "
            f"status={item.execution_status}, correct={item.root_cause_correct}, "
            f"abstained={item.abstained}, latency_ms={item.latency_ms}, "
            f"tokens={item.input_tokens}/{item.output_tokens}; {item.observed_summary}"
        )
    return "\n".join(lines)
