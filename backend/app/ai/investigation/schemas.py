"""Versioned result and provider-output contracts for investigations."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.ai.investigation import PROMPT_VERSION, RESULT_CONTRACT_VERSION
from app.evaluation.schemas import (
    DownstreamImpact,
    EvaluationPrediction,
    EvidenceClaim,
    EvidenceRelationship,
    RankedRootCause,
)
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY, RootCauseTaxonomy


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DraftHypothesis(StrictModel):
    root_cause_id: str = Field(min_length=3, max_length=100)
    explanation: str = Field(min_length=1, max_length=1_000)
    confidence: float = Field(ge=0, le=1)
    missing_information: list[str] = Field(default_factory=list, max_length=20)


EvidenceHandle = Annotated[str, Field(pattern=r"^(ev|rk)_[0-9a-f]{24}$")]


class DraftEvidenceClaim(StrictModel):
    claim_id: str = Field(min_length=1, max_length=80)
    root_cause_id: str = Field(min_length=3, max_length=100)
    evidence_handles: list[EvidenceHandle] = Field(min_length=1, max_length=50)
    relationship: EvidenceRelationship
    reasoning: str = Field(min_length=1, max_length=500)

    @field_validator("evidence_handles")
    @classmethod
    def unique_evidence_handles(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("evidence_handles must be unique within a claim")
        return value


class DraftLocalization(StrictModel):
    status: Literal["confirmed", "uncertain", "unknown"]
    component_type: Literal["pipeline", "task", "dataset", "service"] | None = None
    component_id: str | None = Field(default=None, max_length=200)
    explanation: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def status_has_matching_component(self) -> "DraftLocalization":
        if self.status == "unknown" and (self.component_type or self.component_id):
            raise ValueError("unknown localization cannot name a component")
        if self.status != "unknown" and not (self.component_type and self.component_id):
            raise ValueError("confirmed or uncertain localization requires a component")
        return self


class ModelInvestigationDraft(StrictModel):
    """Provider-facing schema; evidence references are opaque model-input handles."""

    ranked_root_causes: list[DraftHypothesis] = Field(max_length=5)
    primary_root_cause_id: str | None = Field(default=None, max_length=100)
    overall_confidence: float = Field(ge=0, le=1)
    abstained: bool
    insufficient_information: bool
    abstention_reason: str | None = Field(default=None, max_length=1_000)
    investigation_summary: str = Field(min_length=1, max_length=2_000)
    evidence_claims: list[DraftEvidenceClaim] = Field(default_factory=list, max_length=100)
    localization: DraftLocalization
    downstream_impact: DownstreamImpact
    attributed_component_ids: list[str] = Field(default_factory=list, max_length=100)
    limitations: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("ranked_root_causes")
    @classmethod
    def unique_root_causes(cls, value: list[DraftHypothesis]) -> list[DraftHypothesis]:
        ids = [item.root_cause_id for item in value]
        if len(ids) != len(set(ids)):
            raise ValueError("ranked root causes must be unique")
        return value

    @field_validator("attributed_component_ids")
    @classmethod
    def unique_components(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("attributed_component_ids must be unique")
        return value

    @field_validator("evidence_claims")
    @classmethod
    def unique_claims(cls, value: list[DraftEvidenceClaim]) -> list[DraftEvidenceClaim]:
        claim_ids = [claim.claim_id for claim in value]
        signatures = [
            (claim.root_cause_id, claim.relationship, tuple(sorted(claim.evidence_handles)))
            for claim in value
        ]
        if len(claim_ids) != len(set(claim_ids)):
            raise ValueError("evidence claim IDs must be unique")
        if len(signatures) != len(set(signatures)):
            raise ValueError("duplicate evidence claims are not allowed")
        return value

    @model_validator(mode="after")
    def primary_and_abstention_match_hypotheses(self) -> "ModelInvestigationDraft":
        cause_ids = {item.root_cause_id for item in self.ranked_root_causes}
        if self.abstained:
            if self.primary_root_cause_id is not None:
                raise ValueError("abstention cannot name a primary root cause")
        elif self.primary_root_cause_id not in cause_ids:
            raise ValueError("primary root cause must be a ranked hypothesis")
        if self.insufficient_information and not self.abstained:
            raise ValueError("insufficient information requires abstention")
        if self.abstention_reason is not None and not self.abstained:
            raise ValueError("abstention reason requires abstention")
        if any(claim.root_cause_id not in cause_ids for claim in self.evidence_claims):
            raise ValueError("evidence claim must reference a ranked root cause")
        return self


class InvestigationHypothesis(StrictModel):
    root_cause_id: str
    root_cause_label: str
    explanation: str
    confidence: float = Field(ge=0, le=1)
    rank: int = Field(ge=1, le=5)
    missing_information: list[str]


class KnowledgeEvidenceClaim(StrictModel):
    claim_id: str
    root_cause_id: str
    cited_knowledge_ids: list[UUID]
    relationship: EvidenceRelationship
    reasoning: str


class KnowledgeCitation(StrictModel):
    evidence_id: UUID
    source_reference: str
    title: str
    document_version: int
    section_path: list[str]
    location: str | None = None
    retrieval_method: str
    final_rank: int


class InvestigationResult(StrictModel):
    result_version: Literal["investigation-result-v1.1"] = RESULT_CONTRACT_VERSION
    investigation_id: UUID
    incident_id: UUID | None = None
    prompt_version: Literal[
        "datasentinel-investigation-v1.1", "datasentinel-investigation-v1.2"
    ] = PROMPT_VERSION
    execution_status: Literal["success", "failed"]
    grounding_status: Literal[
        "supported",
        "partially_supported",
        "insufficient_evidence",
        "retrieval_failed",
        "generation_failed",
    ] = "supported"
    ranked_root_causes: list[InvestigationHypothesis] = Field(default_factory=list)
    primary_root_cause_id: str | None = None
    overall_confidence: float | None = Field(default=None, ge=0, le=1)
    abstained: bool = False
    insufficient_information: bool = False
    abstention_reason: str | None = None
    investigation_summary: str = ""
    evidence_claims: list[EvidenceClaim] = Field(default_factory=list)
    knowledge_claims: list[KnowledgeEvidenceClaim] = Field(default_factory=list)
    retrieved_knowledge: list[KnowledgeCitation] = Field(default_factory=list)
    attributed_component_ids: list[str] = Field(default_factory=list)
    localization: DraftLocalization = Field(
        default_factory=lambda: DraftLocalization(status="unknown")
    )
    downstream_impact: DownstreamImpact = Field(
        default_factory=lambda: DownstreamImpact(status="unknown")
    )
    limitations: list[str] = Field(default_factory=list)
    model_name: str
    model_version: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0)
    latency_ms: float | None = Field(default=None, ge=0)
    error_category: str | None = None

    @model_validator(mode="after")
    def valid_success_result(self) -> "InvestigationResult":
        if self.execution_status == "success":
            if self.error_category is not None:
                raise ValueError("successful result cannot contain error_category")
            cause_ids = {item.root_cause_id for item in self.ranked_root_causes}
            if self.abstained:
                if self.primary_root_cause_id is not None:
                    raise ValueError("abstained result cannot name a primary cause")
            elif self.primary_root_cause_id not in cause_ids:
                raise ValueError("primary cause must correspond to a ranked hypothesis")
            if self.overall_confidence is None:
                raise ValueError("successful result requires overall_confidence")
        elif not self.error_category:
            raise ValueError("failed result requires error_category")
        return self

    def to_evaluation_prediction(
        self,
        scenario_id: str,
        taxonomy: RootCauseTaxonomy = DEFAULT_ROOT_CAUSE_TAXONOMY,
    ) -> EvaluationPrediction:
        """Map a validated result into evaluation schema 1.0 without filling measurements."""
        hypotheses = [
            RankedRootCause(
                root_cause_id=item.root_cause_id,
                root_cause_label=item.root_cause_label,
                rank=item.rank,
            )
            for item in self.ranked_root_causes
        ]
        citations = sorted(
            {
                evidence_id
                for claim in self.evidence_claims
                for evidence_id in claim.cited_evidence_ids
            },
            key=str,
        )
        return EvaluationPrediction(
            schema_version="1.0",
            scenario_id=scenario_id,
            predicted_root_cause_id=self.primary_root_cause_id,
            predicted_root_cause_label=(
                taxonomy.by_id()[self.primary_root_cause_id].label
                if self.primary_root_cause_id in taxonomy.by_id()
                else None
            ),
            ranked_root_causes=hypotheses,
            cited_evidence_ids=citations,
            claims=self.evidence_claims,
            failure_localization_id=(
                self.localization.component_id if self.localization.status == "confirmed" else None
            ),
            attributed_component_ids=self.attributed_component_ids,
            downstream_impact=self.downstream_impact,
            confidence=self.overall_confidence,
            abstained=self.abstained,
            model_name=self.model_name,
            model_version=self.model_version,
            prompt_version=self.prompt_version,
            latency_ms=self.latency_ms,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            estimated_cost_usd=self.estimated_cost_usd,
            execution_status=self.execution_status,
            error_category=self.error_category,
        )


class ProviderResponse(StrictModel):
    draft: ModelInvestigationDraft
    model_name: str
    model_version: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    retries: int = Field(default=0, ge=0)
    request_latency_ms: float = Field(ge=0)
