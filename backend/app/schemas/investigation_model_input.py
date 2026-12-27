"""Explicit versioned projection from production context to model-visible facts."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.investigation import InvestigationContext
from app.security.redaction import contains_sensitive_key, redact_text

MODEL_INPUT_VERSION = "model-input-v1"
MAX_MODEL_INPUT_BYTES = 128_000
_UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_OMIT_KEYS = frozenset(
    {
        "id",
        "organization_id",
        "org_id",
        "org_uuid",
        "organization_uuid",
        "tenant_id",
        "tenant_uuid",
        "tenant_slug",
        "tenant_name",
        "tenant",
        "workspace_id",
        "account_id",
        "incident_id",
        "pipeline_id",
        "pipeline_run_id",
        "failed_task_run_id",
        "task_run_id",
        "run_id",
        "external_run_id",
        "external_task_run_id",
        "external_dag_id",
        "resource_id",
        "resource_identifier",
        "resource_arn",
        "external_resource_id",
        "config_id",
        "edge_id",
        "source_ref",
        "content_ref",
        "collection_metadata",
    }
)


class ModelInputSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["available", "unavailable", "incomplete", "failed", "omitted"]
    items: list[dict[str, Any]] = Field(default_factory=list)
    reason: str | None = None


class ModelEvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^ev_[0-9a-f]{24}$")
    evidence_type: str
    source: str
    observed_at: datetime | None
    collected_at: datetime


class InvestigationModelInput(BaseModel):
    """Only diagnostic facts and opaque evidence handles; no tenant/row identifiers."""

    model_config = ConfigDict(extra="forbid")

    projection_version: Literal["model-input-v1"] = MODEL_INPUT_VERSION
    source_context_version: Literal["1.0"] = "1.0"
    incident: dict[str, Any]
    pipeline: ModelInputSection
    failed_run: ModelInputSection
    failed_tasks: ModelInputSection
    errors: ModelInputSection
    logs: ModelInputSection
    configuration: ModelInputSection
    historical_runs: ModelInputSection
    schema_context: ModelInputSection
    lineage_context: ModelInputSection
    evidence_summary: dict[str, Any]
    evidence_references: list[ModelEvidenceReference]
    missing_information: list[str]


@dataclass(frozen=True)
class ProjectedInvestigationContext:
    """Projection plus local-only ID map; pass only ``model_input`` to a model."""

    model_input: InvestigationModelInput
    evidence_handle_to_uuid: dict[str, UUID] = field(repr=False)


class ModelInputProjectionError(ValueError):
    """Input context is invalid or cannot fit the model-input size contract."""


def evidence_handle(evidence_id: UUID) -> str:
    digest = hashlib.sha256(f"datasentinel-evidence-v1:{evidence_id}".encode()).hexdigest()
    return f"ev_{digest[:24]}"


def _safe_value(value: Any, *, key: str = "", evidence_map: dict[str, UUID]) -> Any:
    if key in _OMIT_KEYS:
        return None
    if key == "evidence_id":
        try:
            raw_id = UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None
        handle = evidence_handle(raw_id)
        evidence_map[handle] = raw_id
        return handle
    if contains_sensitive_key(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for child_key, child_value in value.items():
            safe = _safe_value(child_value, key=str(child_key), evidence_map=evidence_map)
            if safe is not None:
                result[str(child_key)] = safe
        return result
    if isinstance(value, list):
        return [
            safe
            for item in value[:500]
            if (safe := _safe_value(item, evidence_map=evidence_map)) is not None
        ]
    if isinstance(value, str):
        text = _UUID_PATTERN.sub("[INTERNAL_ID]", value)
        return redact_text(text, max_length=8_000)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return redact_text(str(value), max_length=8_000)


def project_investigation_context(
    context: InvestigationContext | dict[str, Any],
) -> ProjectedInvestigationContext:
    """Validate, redact, pseudonymize evidence IDs and remove unnecessary internal IDs."""
    try:
        validated = (
            context
            if isinstance(context, InvestigationContext)
            else InvestigationContext.model_validate(context)
        )
        raw = validated.model_dump(mode="json")
    except Exception as exc:
        raise ModelInputProjectionError("Investigation context failed schema validation.") from exc

    encoded = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_MODEL_INPUT_BYTES:
        raise ModelInputProjectionError("Investigation context exceeds the model-input size limit.")

    evidence_map: dict[str, UUID] = {}
    incident_raw = raw["incident"]
    incident = {
        key: _safe_value(value, key=key, evidence_map=evidence_map)
        for key, value in incident_raw.items()
        if key
        in {
            "title",
            "description",
            "status",
            "severity",
            "source",
            "failure_classification",
            "opened_at",
        }
    }

    sections: dict[str, ModelInputSection] = {}
    section_names = (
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
    for name in section_names:
        section = raw[name]
        safe_items = _safe_value(section["items"], evidence_map=evidence_map)
        sections[name] = ModelInputSection(
            status=section["status"],
            items=safe_items,
            reason=_safe_value(section.get("reason"), evidence_map=evidence_map),
        )

    references = []
    for reference in raw["evidence_references"]:
        original_id = UUID(reference["id"])
        handle = evidence_handle(original_id)
        if handle in evidence_map and evidence_map[handle] != original_id:
            raise ModelInputProjectionError("Evidence handle collision detected.")
        evidence_map[handle] = original_id
        references.append(
            ModelEvidenceReference(
                id=handle,
                evidence_type=reference["evidence_type"],
                source=redact_text(reference["source"], 120),
                observed_at=reference["observed_at"],
                collected_at=reference["collected_at"],
            )
        )

    projection = InvestigationModelInput(
        incident=incident,
        **sections,
        evidence_summary=_safe_value(raw["evidence_summary"], evidence_map=evidence_map),
        evidence_references=references,
        missing_information=raw["missing_information"],
    )
    serialized = json.dumps(
        projection.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    if len(serialized.encode("utf-8")) > MAX_MODEL_INPUT_BYTES:
        raise ModelInputProjectionError("Projected context exceeds the model-input size limit.")
    return ProjectedInvestigationContext(
        model_input=projection,
        evidence_handle_to_uuid=evidence_map,
    )
