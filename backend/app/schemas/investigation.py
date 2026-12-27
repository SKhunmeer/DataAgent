"""Stable, factual contract returned to future investigation workflows."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ContextSection(BaseModel):
    status: Literal["available", "unavailable", "incomplete", "failed", "omitted"]
    items: list[dict[str, Any]] = Field(default_factory=list)
    reason: str | None = None


class EvidenceReference(BaseModel):
    id: UUID
    evidence_type: str
    source: str
    source_ref: str | None
    observed_at: datetime | None
    collected_at: datetime


class InvestigationContext(BaseModel):
    """Bounded versioned investigation facts; contains no generated conclusions."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    incident: dict[str, Any]
    pipeline: ContextSection
    failed_run: ContextSection
    failed_tasks: ContextSection
    errors: ContextSection
    logs: ContextSection
    configuration: ContextSection
    historical_runs: ContextSection
    schema_context: ContextSection
    lineage_context: ContextSection
    evidence_summary: dict[str, Any]
    evidence_references: list[EvidenceReference]
    missing_information: list[str]
    collection_metadata: dict[str, Any]
