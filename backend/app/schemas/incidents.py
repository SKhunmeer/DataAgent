from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.incident import INCIDENT_SEVERITIES, INCIDENT_STATUSES

EVIDENCE_TYPES = frozenset(
    {
        "pipeline_logs",
        "task_failure",
        "error_message",
        "stack_trace",
        "execution_metadata",
        "pipeline_configuration",
        "historical_runs",
        "schema_snapshot",
        "lineage",
        "manual_note",
    }
)
MAX_EVIDENCE_CONTENT_LENGTH = 8_000
MAX_EVIDENCE_DATA_LENGTH = 32_000
MAX_TITLE_LENGTH = 300
MAX_DESCRIPTION_LENGTH = 4_000
MAX_ERROR_SUMMARY_LENGTH = 4_000


class IncidentCreateRequest(BaseModel):
    pipeline_id: UUID
    pipeline_run_id: UUID | None = None
    failed_task_run_id: UUID | None = None
    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    severity: str = "medium"
    source: str = Field(default="manual", min_length=1, max_length=100)
    external_ref: str | None = Field(default=None, max_length=200)
    error_summary: str | None = Field(default=None, max_length=MAX_ERROR_SUMMARY_LENGTH)
    failure_classification: str | None = Field(default=None, max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("severity")
    @classmethod
    def _check_severity(cls, value: str) -> str:
        if value not in INCIDENT_SEVERITIES:
            raise ValueError(f"severity must be one of: {', '.join(INCIDENT_SEVERITIES)}")
        return value


class IncidentUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE_LENGTH)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    severity: str | None = None
    external_ref: str | None = Field(default=None, max_length=200)
    error_summary: str | None = Field(default=None, max_length=MAX_ERROR_SUMMARY_LENGTH)
    failure_classification: str | None = Field(default=None, max_length=100)
    metadata: dict[str, Any] | None = None

    @field_validator("severity")
    @classmethod
    def _check_severity(cls, value: str | None) -> str | None:
        if value is not None and value not in INCIDENT_SEVERITIES:
            raise ValueError(f"severity must be one of: {', '.join(INCIDENT_SEVERITIES)}")
        return value


class IncidentStatusChangeRequest(BaseModel):
    status: str

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: str) -> str:
        if value not in INCIDENT_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(INCIDENT_STATUSES)}")
        return value


class EvidenceCreateRequest(BaseModel):
    evidence_type: str
    evidence_key: str | None = Field(default=None, max_length=200)
    source: str = Field(min_length=1, max_length=120)
    source_ref: str | None = Field(default=None, max_length=300)
    title: str = Field(min_length=1, max_length=300)
    content: str | None = Field(default=None, max_length=MAX_EVIDENCE_CONTENT_LENGTH)
    content_ref: str | None = Field(default=None, max_length=500)
    data: dict[str, Any] = Field(default_factory=dict)
    collected_at: datetime | None = None

    @field_validator("evidence_type")
    @classmethod
    def _check_evidence_type(cls, value: str) -> str:
        if value not in EVIDENCE_TYPES:
            raise ValueError(f"evidence_type must be one of: {', '.join(sorted(EVIDENCE_TYPES))}")
        return value


class IncidentOut(BaseModel):
    id: UUID
    organization_id: UUID
    pipeline_id: UUID
    pipeline_run_id: UUID | None
    failed_task_run_id: UUID | None
    title: str
    description: str | None
    severity: str
    status: str
    source: str
    external_ref: str | None
    error_summary: str | None
    failure_classification: str | None
    opened_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_model(cls, incident: Any) -> "IncidentOut":
        return cls(
            id=incident.id,
            organization_id=incident.organization_id,
            pipeline_id=incident.pipeline_id,
            pipeline_run_id=incident.pipeline_run_id,
            failed_task_run_id=incident.failed_task_run_id,
            title=incident.title,
            description=incident.description,
            severity=incident.severity,
            status=incident.status,
            source=incident.source,
            external_ref=incident.external_ref,
            error_summary=incident.error_summary,
            failure_classification=incident.failure_classification,
            opened_at=incident.opened_at,
            resolved_at=incident.resolved_at,
            closed_at=incident.closed_at,
            metadata=incident.metadata_,
            created_at=incident.created_at,
            updated_at=incident.updated_at,
        )


class EvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    incident_id: UUID
    evidence_type: str
    evidence_key: str | None
    source: str
    source_ref: str | None
    title: str
    content: str | None
    content_ref: str | None
    data: dict[str, Any]
    collected_at: datetime
    created_at: datetime


class IncidentDetailOut(IncidentOut):
    evidence: list[EvidenceOut] = Field(default_factory=list)


class IncidentPage(BaseModel):
    items: list[IncidentOut]
    total: int
    limit: int
    offset: int
