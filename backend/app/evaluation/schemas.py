"""Strict, versioned dataset, claim, prediction, and report contracts."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.evaluation.taxonomy import ROOT_CAUSE_TAXONOMY_VERSION
from app.models.incident import INCIDENT_SEVERITIES
from app.schemas.investigation import InvestigationContext


class FailureCategory(StrEnum):
    SCHEMA_DRIFT = "schema_drift"
    MISSING_UPSTREAM_DATA = "missing_upstream_data"
    PERMISSION_FAILURE = "permission_failure"
    DATABASE_CONNECTIVITY = "database_connectivity"
    RESOURCE_EXHAUSTION = "resource_exhaustion"
    DEPENDENCY_FAILURE = "dependency_failure"
    MALFORMED_INPUT = "malformed_input"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    DATA_CONTRACT_VIOLATION = "data_contract_violation"
    CONFIGURATION_ERROR = "configuration_error"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceRelationship(StrEnum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    CONTEXTUAL = "contextual"


class ExpectedEvidenceAttribution(StrictModel):
    root_cause_id: str = Field(min_length=3, max_length=100)
    evidence_id: UUID
    relationship: EvidenceRelationship


class FailureLocalizationGroundTruth(StrictModel):
    component_type: Literal["pipeline", "task", "dataset", "service"]
    component_id: str = Field(min_length=1, max_length=200)


class DownstreamImpact(StrictModel):
    status: Literal["known", "no_impact", "unknown"]
    affected_targets: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def status_matches_targets(self) -> "DownstreamImpact":
        if self.status == "known" and not self.affected_targets:
            raise ValueError("known downstream impact requires affected_targets")
        if self.status != "known" and self.affected_targets:
            raise ValueError("only known downstream impact may list affected_targets")
        if len(self.affected_targets) != len(set(self.affected_targets)):
            raise ValueError("affected_targets must be unique")
        return self


class GroundTruth(StrictModel):
    primary_root_cause_id: str | None = Field(default=None, min_length=3, max_length=100)
    primary_root_cause_label: str | None = Field(default=None, min_length=1, max_length=200)
    acceptable_root_cause_ids: list[str] = Field(default_factory=list, max_length=10)
    # Legacy fields remain readable while old locally saved v1 fixtures are migrated.
    primary_root_cause: str | None = Field(default=None, max_length=200)
    acceptable_root_causes: list[str] = Field(default_factory=list, max_length=10)
    explanation: str = Field(min_length=1, max_length=2_000)
    expected_evidence_ids: list[UUID] = Field(min_length=1, max_length=50)
    expected_evidence_attributions: list[ExpectedEvidenceAttribution] = Field(
        default_factory=list, max_length=200
    )
    failure_localization: FailureLocalizationGroundTruth | None = None
    known_healthy_component_ids: list[str] = Field(default_factory=list, max_length=100)
    downstream_impact: DownstreamImpact = Field(
        default_factory=lambda: DownstreamImpact(status="unknown")
    )
    should_abstain: bool | None = None

    @model_validator(mode="after")
    def has_primary_identity(self) -> "GroundTruth":
        if self.primary_root_cause_id is None and self.primary_root_cause is None:
            raise ValueError("ground truth requires primary_root_cause_id")
        return self


class EvaluationScenario(StrictModel):
    scenario_id: str = Field(min_length=1, max_length=100)
    dataset_version: str = Field(pattern=r"^v[1-9][0-9]*$")
    root_cause_taxonomy_version: str = ROOT_CAUSE_TAXONOMY_VERSION
    failure_category: FailureCategory
    severity: str
    scenario_description: str = Field(min_length=1, max_length=2_000)
    investigation_context: InvestigationContext
    ground_truth: GroundTruth
    expected_evidence_ids: list[UUID] = Field(min_length=1, max_length=50)
    tags: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("severity")
    @classmethod
    def valid_severity(cls, value: str) -> str:
        if value not in INCIDENT_SEVERITIES:
            raise ValueError(f"severity must be one of: {', '.join(INCIDENT_SEVERITIES)}")
        return value

    def model_visible_context(self) -> dict[str, Any]:
        """Return production context only, never dataset descriptions or labels."""
        return self.investigation_context.model_dump(mode="json")


class EvaluationDataset(StrictModel):
    dataset_version: str = Field(pattern=r"^v[1-9][0-9]*$")
    root_cause_taxonomy_version: str = ROOT_CAUSE_TAXONOMY_VERSION
    scenarios: list[EvaluationScenario] = Field(min_length=1, max_length=1_000)


class RankedRootCause(StrictModel):
    root_cause_id: str | None = Field(default=None, min_length=3, max_length=100)
    root_cause: str | None = Field(default=None, max_length=200)  # legacy ID or display text
    root_cause_label: str | None = Field(default=None, max_length=200)
    rank: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def require_identity(self) -> "RankedRootCause":
        if self.root_cause_id is None and self.root_cause is None:
            raise ValueError("ranked root cause requires root_cause_id")
        return self


class EvidenceClaim(StrictModel):
    claim_id: str = Field(min_length=1, max_length=100)
    root_cause_id: str = Field(min_length=3, max_length=100)
    cited_evidence_ids: list[UUID] = Field(default_factory=list, max_length=100)
    relationship: EvidenceRelationship
    reasoning: str = Field(min_length=1, max_length=1_000)

    @field_validator("cited_evidence_ids")
    @classmethod
    def unique_claim_evidence(cls, value: list[UUID]) -> list[UUID]:
        if len(value) != len(set(value)):
            raise ValueError("claim evidence IDs must be unique")
        return value


class EvidenceAttributionResult(StrictModel):
    root_cause_id: str
    evidence_id: UUID
    relationship: EvidenceRelationship


class EvaluationPrediction(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scenario_id: str = Field(min_length=1, max_length=100)
    predicted_root_cause_id: str | None = Field(default=None, max_length=100)
    predicted_root_cause_label: str | None = Field(default=None, max_length=200)
    predicted_root_cause: str | None = Field(default=None, max_length=200)  # legacy
    ranked_root_causes: list[RankedRootCause] = Field(default_factory=list, max_length=100)
    cited_evidence_ids: list[UUID] = Field(default_factory=list, max_length=100)
    claims: list[EvidenceClaim] = Field(default_factory=list, max_length=200)
    failure_localization_id: str | None = Field(default=None, max_length=200)
    attributed_component_ids: list[str] = Field(default_factory=list, max_length=200)
    downstream_impact: DownstreamImpact | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    abstained: bool = False
    model_name: str = Field(min_length=1, max_length=200)
    model_version: str | None = Field(default=None, max_length=200)
    prompt_version: str = Field(min_length=1, max_length=100)
    latency_ms: float | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0)
    execution_status: Literal["success", "failed"]
    error_category: str | None = Field(default=None, max_length=100)

    @field_validator("cited_evidence_ids")
    @classmethod
    def unique_citations(cls, value: list[UUID]) -> list[UUID]:
        if len(value) != len(set(value)):
            raise ValueError("cited_evidence_ids must not contain duplicates")
        return value

    @field_validator("ranked_root_causes")
    @classmethod
    def unique_ranks(cls, value: list[RankedRootCause]) -> list[RankedRootCause]:
        ranks = [item.rank for item in value]
        identities = [item.root_cause_id or item.root_cause for item in value]
        if len(ranks) != len(set(ranks)):
            raise ValueError("ranked_root_causes must have unique ranks")
        if len(identities) != len(set(identities)):
            raise ValueError("ranked_root_causes must not repeat a root cause")
        return value

    @field_validator("claims")
    @classmethod
    def unique_claim_ids(cls, value: list[EvidenceClaim]) -> list[EvidenceClaim]:
        ids = [item.claim_id for item in value]
        if len(ids) != len(set(ids)):
            raise ValueError("claim IDs must be unique")
        signatures = [
            (
                item.root_cause_id,
                item.relationship,
                tuple(sorted(item.cited_evidence_ids)),
            )
            for item in value
        ]
        if len(signatures) != len(set(signatures)):
            raise ValueError("duplicate evidence claims are not allowed")
        return value

    @model_validator(mode="after")
    def abstention_has_no_primary_cause(self) -> "EvaluationPrediction":
        if self.abstained and (
            self.predicted_root_cause_id is not None or self.predicted_root_cause is not None
        ):
            raise ValueError("abstained predictions cannot set a primary root cause")
        return self


class PredictionFile(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    dataset_version: str = Field(pattern=r"^v[1-9][0-9]*$")
    root_cause_taxonomy_version: str = ROOT_CAUSE_TAXONOMY_VERSION
    predictions: list[EvaluationPrediction] = Field(max_length=10_000)


class ScenarioEvaluationResult(StrictModel):
    scenario_id: str
    execution_status: Literal["success", "failed", "missing"]
    expected_root_cause_id: str | None
    predicted_root_cause_id: str | None
    root_cause_correct: bool | None
    evidence_citation_validity: float | None
    evidence_coverage: float | None
    evidence_attribution_precision: float | None
    evidence_attribution_recall: float | None
    evidence_attribution_f1: float | None
    prediction_validation_issues: list[str]
    expected_evidence_attributions: list[EvidenceAttributionResult]
    predicted_evidence_attributions: list[EvidenceAttributionResult]
    expected_failure_localization_id: str | None
    predicted_failure_localization_id: str | None
    failure_localization_correct: bool | None
    false_attributed_component_ids: list[str]
    expected_downstream_impact_status: Literal["known", "no_impact", "unknown"]
    expected_downstream_impact_targets: list[str]
    predicted_downstream_impact_status: Literal["known", "no_impact", "unknown"] | None
    predicted_downstream_impact_targets: list[str]
    downstream_impact_correct: bool | None
    abstention_correct: bool | None


class EvaluationReport(StrictModel):
    schema_version: Literal["1.1"] = "1.1"
    evaluator_version: str
    dataset_version: str
    root_cause_taxonomy_version: str
    evaluation_timestamp: datetime
    total_scenarios: int = Field(ge=0)
    successful_predictions: int = Field(ge=0)
    failed_predictions: int = Field(ge=0)
    failed_prediction_scenario_ids: list[str]
    missing_predictions: int = Field(ge=0)
    missing_prediction_scenario_ids: list[str]
    root_cause_accuracy: float | None
    top_k: int = Field(ge=1)
    top_k_accuracy: float | None
    evidence_precision: float | None
    evidence_recall: float | None
    evidence_f1: float | None
    evidence_citation_validity: float | None
    evidence_attribution_precision: float | None
    evidence_attribution_recall: float | None
    evidence_attribution_f1: float | None
    failure_localization_accuracy: float | None
    false_attribution_rate: float | None
    downstream_impact_accuracy: float | None
    abstention_rate: float | None
    abstention_accuracy: float | None
    average_latency_ms: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    total_input_tokens: int | None
    total_output_tokens: int | None
    total_tokens: int | None
    total_estimated_cost_usd: float | None
    unavailable_metric_reasons: dict[str, str]
    scenario_results: list[ScenarioEvaluationResult]
