"""Strict, versioned schemas for offline investigation evaluation."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class GroundTruth(StrictModel):
    primary_root_cause: str = Field(min_length=1, max_length=200)
    acceptable_root_causes: list[str] = Field(default_factory=list, max_length=10)
    explanation: str = Field(min_length=1, max_length=2_000)
    expected_evidence_ids: list[UUID] = Field(min_length=1, max_length=50)


class EvaluationScenario(StrictModel):
    scenario_id: str = Field(min_length=1, max_length=100)
    dataset_version: str = Field(pattern=r"^v[1-9][0-9]*$")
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
        """Return the production context only; never include dataset labels."""
        return self.investigation_context.model_dump(mode="json")


class EvaluationDataset(StrictModel):
    dataset_version: str = Field(pattern=r"^v[1-9][0-9]*$")
    scenarios: list[EvaluationScenario] = Field(min_length=1, max_length=1_000)


class RankedRootCause(StrictModel):
    root_cause: str = Field(min_length=1, max_length=200)
    rank: int = Field(ge=1, le=100)


class EvaluationPrediction(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    scenario_id: str = Field(min_length=1, max_length=100)
    predicted_root_cause: str | None = Field(default=None, max_length=200)
    ranked_root_causes: list[RankedRootCause] = Field(default_factory=list, max_length=100)
    cited_evidence_ids: list[UUID] = Field(default_factory=list, max_length=100)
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
        causes = [item.root_cause.casefold() for item in value]
        if len(ranks) != len(set(ranks)):
            raise ValueError("ranked_root_causes must have unique ranks")
        if len(causes) != len(set(causes)):
            raise ValueError("ranked_root_causes must not repeat a root cause")
        return value

    @model_validator(mode="after")
    def abstention_has_no_primary_cause(self) -> "EvaluationPrediction":
        if self.abstained and self.predicted_root_cause is not None:
            raise ValueError("abstained predictions cannot set predicted_root_cause")
        return self


class PredictionFile(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    dataset_version: str = Field(pattern=r"^v[1-9][0-9]*$")
    predictions: list[EvaluationPrediction] = Field(max_length=10_000)


class EvaluationReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    evaluator_version: str
    dataset_version: str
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
    abstention_rate: float | None
    average_latency_ms: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    total_input_tokens: int | None
    total_output_tokens: int | None
    total_tokens: int | None
    total_estimated_cost_usd: float | None
