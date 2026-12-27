"""Tenant-scoped incident lifecycle, evidence, and automatic failure processing."""

import hashlib
import json
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, ForbiddenError, InvalidTransitionError, NotFoundError
from app.models.audit import AuditLog
from app.models.incident import (
    INCIDENT_SEVERITIES,
    INCIDENT_STATUSES,
    EvidenceItem,
    Incident,
)
from app.models.pipeline import Pipeline, PipelineConfig, PipelineRun, TaskRun
from app.observability.metrics import metrics
from app.schemas.incidents import (
    MAX_DESCRIPTION_LENGTH,
    MAX_ERROR_SUMMARY_LENGTH,
    MAX_EVIDENCE_CONTENT_LENGTH,
    MAX_EVIDENCE_DATA_LENGTH,
    MAX_TITLE_LENGTH,
    EvidenceCreateRequest,
    IncidentCreateRequest,
    IncidentUpdateRequest,
)
from app.services.tenant import get_organization_resource, scoped_select

logger = logging.getLogger("datasentinel.incidents")

FAILED_RUN_STATUSES = frozenset({"failed", "upstream_failed"})
FAILED_TASK_STATUSES = frozenset({"failed"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "new": frozenset({"investigating", "needs_info", "closed"}),
    "investigating": frozenset(
        {"needs_info", "awaiting_approval", "resolved", "needs_attention", "closed"}
    ),
    "needs_info": frozenset({"investigating", "closed"}),
    "awaiting_approval": frozenset({"approved", "rejected", "investigating"}),
    "approved": frozenset({"recovering", "rejected"}),
    "rejected": frozenset({"investigating", "closed"}),
    "recovering": frozenset({"resolved", "needs_attention"}),
    "needs_attention": frozenset({"investigating", "recovering", "closed"}),
    "resolved": frozenset({"closed", "investigating"}),
    "closed": frozenset(),
}

# All incident writes and status transitions are restricted to owner/admin roles.
# Sensitive transitions (approval, recovery, resolution, closure) therefore require
# the same elevated role; ordinary members and viewers have read-only access.
WRITE_ROLES = frozenset({"owner", "admin"})
SYSTEM_ACTOR = "system:pipeline_failure_detector"

_SECRET_KEY_PATTERN = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|credential|private[_-]?key|"
    r"access[_-]?key|client[_-]?secret|connection[_-]?string)"
)
_SECRET_PATTERN = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|credential|private[_-]?key|"
    r"access[_-]?key|client[_-]?secret|connection[_-]?string)"
    r"\s*[:=]\s*[\"']?[^\s\"',;]+"
)
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_PRIVATE_KEY_PATTERN = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
)
_URL_CREDENTIAL_PATTERN = re.compile(r"(?i)(://[^:/\s]+:)[^@/\s]+(@)")
_AWS_ACCESS_KEY_PATTERN = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_MAX_SNAPSHOT_LENGTH = 500
_MAX_HISTORICAL_RUNS = 10


def validate_transition(current: str, target: str) -> None:
    """Validate a status transition or raise a domain-specific error."""
    if current not in ALLOWED_TRANSITIONS or target not in INCIDENT_STATUSES:
        raise InvalidTransitionError(
            f"Unknown incident status: '{current}' -> '{target}'.",
            code="invalid_status_transition",
        )
    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidTransitionError(
            f"Cannot transition incident from '{current}' to '{target}'.",
            code="invalid_status_transition",
            details={"from": current, "to": target},
        )


def _redact_text(value: str, max_length: int = _MAX_SNAPSHOT_LENGTH) -> str:
    redacted = _PRIVATE_KEY_PATTERN.sub("[REDACTED_PRIVATE_KEY]", value)
    redacted = _BEARER_PATTERN.sub(r"\1 [REDACTED]", redacted)
    redacted = _URL_CREDENTIAL_PATTERN.sub(r"\1[REDACTED]\2", redacted)
    redacted = _AWS_ACCESS_KEY_PATTERN.sub("[REDACTED_AWS_KEY]", redacted)
    redacted = _SECRET_PATTERN.sub("[REDACTED]", redacted)
    if len(redacted) > max_length:
        return redacted[:max_length] + "…[truncated]"
    return redacted


def _redact_json(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in list(value.items())[:50]:
            if _SECRET_KEY_PATTERN.search(str(key)):
                result[str(key)] = "[REDACTED]"
            else:
                result[str(key)] = _redact_json(item, depth + 1)
        if len(value) > 50:
            result["_truncated_keys"] = len(value) - 50
        return result
    if isinstance(value, list):
        return [_redact_json(item, depth + 1) for item in value[:50]]
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)


def _bounded_json(data: dict[str, Any]) -> dict[str, Any]:
    safe = _redact_json(data)
    encoded = json.dumps(safe, default=str)
    if len(encoded) > MAX_EVIDENCE_DATA_LENGTH:
        safe = {"_truncated": True, "preview": encoded[: MAX_EVIDENCE_DATA_LENGTH // 2]}
    return safe


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def record_audit(
    session: AsyncSession,
    organization_id: UUID,
    *,
    action: str,
    entity_type: str,
    entity_id: UUID | None,
    payload: dict[str, Any] | None = None,
    actor_type: str = "user",
    actor_id: UUID | None = None,
    incident_id: UUID | None = None,
) -> AuditLog:
    """Write an append-only audit entry in the caller's transaction."""
    entry = AuditLog(
        organization_id=organization_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        incident_id=incident_id,
        payload=_bounded_json(payload or {}),
    )
    session.add(entry)
    await session.flush()
    return entry


async def get_incident(
    session: AsyncSession, organization_id: UUID, incident_id: UUID
) -> Incident:
    return await get_organization_resource(session, Incident, incident_id, organization_id)


async def list_incidents(
    session: AsyncSession,
    organization_id: UUID,
    *,
    status: str | None = None,
    severity: str | None = None,
    pipeline_id: UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Incident], int]:
    conditions = [Incident.organization_id == organization_id]
    if status is not None:
        conditions.append(Incident.status == status)
    if severity is not None:
        conditions.append(Incident.severity == severity)
    if pipeline_id is not None:
        conditions.append(Incident.pipeline_id == pipeline_id)
    if created_from is not None:
        conditions.append(Incident.created_at >= created_from)
    if created_to is not None:
        conditions.append(Incident.created_at <= created_to)

    count_result = await session.execute(
        select(func.count()).select_from(Incident).where(*conditions)
    )
    total = int(count_result.scalar_one())
    result = await session.execute(
        select(Incident)
        .where(*conditions)
        .order_by(Incident.created_at.desc(), Incident.id.asc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars()), total


async def _validate_relationships(
    session: AsyncSession,
    organization_id: UUID,
    *,
    pipeline_id: UUID,
    pipeline_run_id: UUID | None,
    failed_task_run_id: UUID | None,
) -> tuple[Pipeline, PipelineRun | None, TaskRun | None]:
    pipeline = await get_organization_resource(session, Pipeline, pipeline_id, organization_id)
    run: PipelineRun | None = None
    task_run: TaskRun | None = None
    if pipeline_run_id is not None:
        run = await get_organization_resource(
            session, PipelineRun, pipeline_run_id, organization_id
        )
        if run.pipeline_id != pipeline.id:
            raise NotFoundError("Resource not found.", code="resource_not_found")
    if failed_task_run_id is not None:
        if run is None:
            raise AppError(
                "A pipeline run is required when specifying a failed task.",
                code="invalid_task_run",
                status_code=422,
            )
        task_run = await get_organization_resource(
            session, TaskRun, failed_task_run_id, organization_id
        )
        if task_run.pipeline_run_id != run.id:
            raise NotFoundError("Resource not found.", code="resource_not_found")
    return pipeline, run, task_run


async def _find_existing_incident(
    session: AsyncSession,
    organization_id: UUID,
    pipeline_run_id: UUID,
    failed_task_run_id: UUID | None,
) -> Incident | None:
    stmt = scoped_select(Incident, organization_id).where(
        Incident.pipeline_run_id == pipeline_run_id
    )
    if failed_task_run_id is None:
        stmt = stmt.where(Incident.failed_task_run_id.is_(None))
    else:
        stmt = stmt.where(Incident.failed_task_run_id == failed_task_run_id)
    result = await session.execute(stmt.limit(1))
    return result.scalar_one_or_none()


async def create_incident(
    session: AsyncSession,
    organization_id: UUID,
    payload: IncidentCreateRequest,
    *,
    actor_type: str = "user",
    actor_id: UUID | None = None,
    source: str | None = None,
    dedupe: bool = True,
    commit: bool = True,
) -> tuple[Incident, bool]:
    """Create an incident transactionally. Returns (incident, created).

    Automatic failure incidents are deduplicated by (organization, pipeline_run, failed_task)
    using a PostgreSQL partial unique index as the final integrity guarantee.
    """
    if payload.severity not in INCIDENT_SEVERITIES:
        raise AppError("Invalid severity.", code="invalid_severity", status_code=422)
    pipeline, run, task_run = await _validate_relationships(
        session,
        organization_id,
        pipeline_id=payload.pipeline_id,
        pipeline_run_id=payload.pipeline_run_id,
        failed_task_run_id=payload.failed_task_run_id,
    )

    existing: Incident | None = None
    if dedupe and payload.pipeline_run_id is not None:
        existing = await _find_existing_incident(
            session, organization_id, payload.pipeline_run_id, payload.failed_task_run_id
        )
        if existing is not None:
            metrics.incr(
                "datasentinel_incidents_deduplicated_total", source=source or payload.source
            )
            logger.info(
                "Duplicate incident skipped",
                extra={
                    "event": "incident.deduplicated",
                    "incident_id": str(existing.id),
                    "organization_id": str(organization_id),
                    "pipeline_run_id": str(payload.pipeline_run_id),
                },
            )
            return existing, False

    incident = Incident(
        organization_id=organization_id,
        pipeline_id=pipeline.id,
        pipeline_run_id=run.id if run is not None else None,
        failed_task_run_id=task_run.id if task_run is not None else None,
        title=_redact_text(payload.title.strip(), MAX_TITLE_LENGTH),
        description=(
            _redact_text(payload.description, MAX_DESCRIPTION_LENGTH)
            if payload.description is not None
            else None
        ),
        severity=payload.severity,
        status="new",
        source=_redact_text(source or payload.source, 100),
        external_ref=(
            _redact_text(payload.external_ref, 200) if payload.external_ref is not None else None
        ),
        error_summary=(
            _redact_text(payload.error_summary, MAX_ERROR_SUMMARY_LENGTH)
            if payload.error_summary is not None
            else None
        ),
        failure_classification=payload.failure_classification,
        opened_at=_utcnow(),
        metadata_=_bounded_json(payload.metadata),
    )
    try:
        async with session.begin_nested():
            session.add(incident)
            await session.flush()
    except IntegrityError:
        # A concurrent worker won the unique-index race; return its incident.
        if payload.pipeline_run_id is None:
            raise
        existing = await _find_existing_incident(
            session, organization_id, payload.pipeline_run_id, payload.failed_task_run_id
        )
        if existing is None:
            raise
        metrics.incr("datasentinel_incidents_deduplicated_total", source=source or payload.source)
        logger.info(
            "Duplicate incident skipped after unique constraint conflict",
            extra={
                "event": "incident.deduplicated",
                "incident_id": str(existing.id),
                "organization_id": str(organization_id),
            },
        )
        return existing, False

    await record_audit(
        session,
        organization_id,
        action="incident.created",
        entity_type="incident",
        entity_id=incident.id,
        incident_id=incident.id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={
            "status": incident.status,
            "severity": incident.severity,
            "source": incident.source,
            "pipeline_id": str(incident.pipeline_id),
            "pipeline_run_id": str(incident.pipeline_run_id) if incident.pipeline_run_id else None,
            "failed_task_run_id": (
                str(incident.failed_task_run_id) if incident.failed_task_run_id else None
            ),
        },
    )
    if commit:
        await session.commit()
        await session.refresh(incident)
    metrics.incr("datasentinel_incidents_created_total", source=incident.source)
    logger.info(
        "Incident created",
        extra={
            "event": "incident.created",
            "incident_id": str(incident.id),
            "organization_id": str(organization_id),
            "source": incident.source,
            "severity": incident.severity,
        },
    )
    return incident, True


async def update_incident(
    session: AsyncSession,
    organization_id: UUID,
    incident_id: UUID,
    payload: IncidentUpdateRequest,
    *,
    actor_id: UUID,
) -> Incident:
    """Update explicitly editable non-status fields."""
    incident = await get_incident(session, organization_id, incident_id)
    updates = payload.model_dump(exclude_unset=True)
    allowed = {
        "title",
        "description",
        "severity",
        "external_ref",
        "error_summary",
        "failure_classification",
        "metadata",
    }
    forbidden = set(updates) - allowed
    if forbidden:
        raise AppError(
            f"Fields cannot be updated: {', '.join(sorted(forbidden))}.",
            code="invalid_update",
            status_code=422,
        )
    previous = {
        field: getattr(incident, "metadata_" if field == "metadata" else field)
        for field in updates
    }
    for field, value in updates.items():
        if field == "metadata":
            incident.metadata_ = _bounded_json(value or {})
        elif field == "title":
            incident.title = _redact_text(value.strip(), MAX_TITLE_LENGTH)
        elif field == "external_ref" and value is not None:
            incident.external_ref = _redact_text(value, 200)
        elif field in {"description", "error_summary"} and value is not None:
            setattr(incident, field, _redact_text(value, MAX_DESCRIPTION_LENGTH))
        else:
            setattr(incident, field, value)
    await record_audit(
        session,
        organization_id,
        action="incident.updated",
        entity_type="incident",
        entity_id=incident.id,
        incident_id=incident.id,
        actor_id=actor_id,
        payload={"changed_fields": sorted(updates), "previous": _bounded_json(previous)},
    )
    await session.commit()
    await session.refresh(incident)
    logger.info(
        "Incident updated",
        extra={"event": "incident.updated", "incident_id": str(incident.id)},
    )
    return incident


async def change_incident_status(
    session: AsyncSession,
    organization_id: UUID,
    incident_id: UUID,
    target_status: str,
    *,
    actor_id: UUID,
    actor_role: str,
) -> Incident:
    incident = await get_incident(session, organization_id, incident_id)
    if actor_role not in WRITE_ROLES:
        raise ForbiddenError(
            "You do not have permission for this action.", code="insufficient_role"
        )

    previous_status = incident.status
    try:
        validate_transition(previous_status, target_status)
    except InvalidTransitionError:
        metrics.incr("datasentinel_incident_invalid_transitions_total")
        logger.warning(
            "Invalid incident status transition rejected",
            extra={
                "event": "incident.invalid_transition",
                "incident_id": str(incident.id),
                "from": previous_status,
                "to": target_status,
            },
        )
        raise

    now = _utcnow()
    incident.status = target_status
    if target_status == "resolved":
        incident.resolved_at = now
    elif previous_status == "resolved" and target_status == "investigating":
        incident.resolved_at = None
    if target_status == "closed":
        incident.closed_at = now

    actions = ["incident.status_changed"]
    if target_status == "resolved":
        actions.append("incident.resolved")
    if target_status == "closed":
        actions.append("incident.closed")
    for action in actions:
        await record_audit(
            session,
            organization_id,
            action=action,
            entity_type="incident",
            entity_id=incident.id,
            incident_id=incident.id,
            actor_id=actor_id,
            payload={"from": previous_status, "to": target_status},
        )
    await session.commit()
    await session.refresh(incident)
    metrics.incr("datasentinel_incident_status_changes_total", status=target_status)
    logger.info(
        "Incident status changed",
        extra={
            "event": "incident.status_changed",
            "incident_id": str(incident.id),
            "from": previous_status,
            "to": target_status,
        },
    )
    return incident


async def list_evidence(
    session: AsyncSession, organization_id: UUID, incident_id: UUID
) -> list[EvidenceItem]:
    await get_incident(session, organization_id, incident_id)
    result = await session.execute(
        scoped_select(EvidenceItem, organization_id)
        .where(EvidenceItem.incident_id == incident_id)
        .order_by(EvidenceItem.created_at.asc(), EvidenceItem.id.asc())
    )
    return list(result.scalars())


def _evidence_fingerprint(
    *,
    evidence_type: str,
    source: str,
    title: str,
    content: str | None,
    data: dict[str, Any],
) -> str:
    fingerprint = json.dumps(
        {
            "type": evidence_type,
            "source": source,
            "title": title,
            "content": content,
            "data": data,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(fingerprint.encode()).hexdigest()[:64]


async def attach_evidence(
    session: AsyncSession,
    organization_id: UUID,
    incident_id: UUID,
    payload: EvidenceCreateRequest,
    *,
    actor_type: str = "user",
    actor_id: UUID | None = None,
    commit: bool = True,
) -> tuple[EvidenceItem, bool]:
    """Attach redacted, size-bounded evidence idempotently."""
    await get_incident(session, organization_id, incident_id)
    data = _bounded_json(payload.data)
    content = (
        _redact_text(payload.content, MAX_EVIDENCE_CONTENT_LENGTH)
        if payload.content is not None
        else None
    )
    source = _redact_text(payload.source, 120)
    title = _redact_text(payload.title, 300)
    evidence_key = (
        _redact_text(payload.evidence_key, 200) if payload.evidence_key is not None else None
    )
    source_ref = _redact_text(payload.source_ref, 300) if payload.source_ref else None
    content_ref = _redact_text(payload.content_ref, 500) if payload.content_ref else None
    fingerprint = _evidence_fingerprint(
        evidence_type=payload.evidence_type,
        source=source,
        title=title,
        content=content,
        data=data,
    )
    key = evidence_key or fingerprint

    async def _find_duplicate() -> EvidenceItem | None:
        existing = await session.execute(
            scoped_select(EvidenceItem, organization_id).where(
                EvidenceItem.incident_id == incident_id
            )
        )
        for candidate in existing.scalars():
            if candidate.evidence_key == key:
                return candidate
            if (
                candidate.evidence_type == payload.evidence_type
                and _evidence_fingerprint(
                    evidence_type=candidate.evidence_type,
                    source=candidate.source,
                    title=candidate.title,
                    content=candidate.content,
                    data=candidate.data,
                )
                == fingerprint
            ):
                return candidate
        return None

    duplicate = await _find_duplicate()
    if duplicate is not None:
        metrics.incr(
            "datasentinel_evidence_deduplicated_total", evidence_type=payload.evidence_type
        )
        return duplicate, False

    item = EvidenceItem(
        organization_id=organization_id,
        incident_id=incident_id,
        evidence_type=payload.evidence_type,
        evidence_key=key,
        source=source,
        source_ref=source_ref,
        title=title,
        content=content,
        content_ref=content_ref,
        data=data,
        collected_at=payload.collected_at or _utcnow(),
    )
    try:
        async with session.begin_nested():
            session.add(item)
            await session.flush()
    except IntegrityError:
        found = await _find_duplicate()
        if found is None:
            raise
        metrics.incr(
            "datasentinel_evidence_deduplicated_total", evidence_type=payload.evidence_type
        )
        return found, False

    await record_audit(
        session,
        organization_id,
        action="evidence.attached",
        entity_type="evidence_item",
        entity_id=item.id,
        incident_id=incident_id,
        actor_type=actor_type,
        actor_id=actor_id,
        payload={"evidence_type": item.evidence_type, "evidence_key": key, "source": item.source},
    )
    if commit:
        await session.commit()
        await session.refresh(item)
    metrics.incr("datasentinel_evidence_created_total", evidence_type=item.evidence_type)
    logger.info(
        "Evidence attached",
        extra={
            "event": "incident.evidence_attached",
            "incident_id": str(incident_id),
            "evidence_type": item.evidence_type,
        },
    )
    return item, True


def _classify_failure(error_summary: str) -> str:
    lowered = error_summary.lower()
    if any(word in lowered for word in ("schema", "column", "table", "relation")):
        return "schema_or_contract"
    if any(word in lowered for word in ("timeout", "timed out", "connection", "network")):
        return "infrastructure_or_connectivity"
    if any(word in lowered for word in ("permission", "access denied", "unauthorized")):
        return "access_control"
    if any(word in lowered for word in ("data", "null", "constraint", "duplicate", "type")):
        return "data_quality"
    return "execution_failure"


def _severity_for_failure(run: PipelineRun, failed_tasks: list[TaskRun]) -> str:
    errors = " ".join(filter(None, [task.error_summary or "" for task in failed_tasks]))
    combined = f"{errors} {json.dumps(run.run_metadata)}".lower()
    if any(word in combined for word in ("critical", "fatal", "data loss", "outage")):
        return "critical"
    if len(failed_tasks) > 1 or any(
        word in combined for word in ("schema", "permission", "access denied")
    ):
        return "high"
    return "medium"


async def _load_failure_context(
    session: AsyncSession, organization_id: UUID, pipeline_run_id: UUID
) -> tuple[PipelineRun, Pipeline, list[TaskRun]]:
    run = await get_organization_resource(session, PipelineRun, pipeline_run_id, organization_id)
    pipeline = await get_organization_resource(session, Pipeline, run.pipeline_id, organization_id)
    if run.status not in FAILED_RUN_STATUSES:
        raise AppError(
            f"Pipeline run is in status '{run.status}', not a failed state.",
            code="run_not_failed",
            status_code=409,
        )
    result = await session.execute(
        scoped_select(TaskRun, organization_id)
        .where(TaskRun.pipeline_run_id == run.id)
        .order_by(TaskRun.ended_at.desc(), TaskRun.created_at.asc(), TaskRun.id.asc())
    )
    tasks = list(result.scalars())
    failed_tasks = [task for task in tasks if task.status in FAILED_TASK_STATUSES]
    return run, pipeline, failed_tasks


async def _attach_failure_evidence(
    session: AsyncSession,
    incident: Incident,
    run: PipelineRun,
    pipeline: Pipeline,
    task_run: TaskRun | None,
    recent_runs: list[PipelineRun],
) -> None:
    context = {
        "external_run_id": run.external_run_id,
        "run_status": run.status,
        "pipeline_name": pipeline.name,
        "external_dag_id": pipeline.external_dag_id,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
    }
    await attach_evidence(
        session,
        incident.organization_id,
        incident.id,
        EvidenceCreateRequest(
            evidence_type="execution_metadata",
            evidence_key=f"run:{run.id}:metadata",
            source="pipeline_run",
            source_ref=run.external_run_id,
            title="Pipeline run execution metadata",
            data={**context, "run_metadata": run.run_metadata},
        ),
        actor_type="system",
        commit=False,
    )

    config_result = await session.execute(
        scoped_select(PipelineConfig, incident.organization_id)
        .where(
            PipelineConfig.pipeline_id == pipeline.id,
            PipelineConfig.is_current.is_(True),
        )
        .order_by(PipelineConfig.version.desc())
        .limit(5)
    )
    configs = list(config_result.scalars())
    if configs:
        await attach_evidence(
            session,
            incident.organization_id,
            incident.id,
            EvidenceCreateRequest(
                evidence_type="pipeline_configuration",
                evidence_key=f"run:{run.id}:config",
                source="pipeline_config",
                title="Current pipeline configuration references",
                data={
                    "configs": [
                        {
                            "id": str(config.id),
                            "target_type": config.target_type,
                            "target_key": config.target_key,
                            "version": config.version,
                            "content_hash": config.content_hash,
                        }
                        for config in configs
                    ]
                },
            ),
            actor_type="system",
            commit=False,
        )

    if recent_runs:
        await attach_evidence(
            session,
            incident.organization_id,
            incident.id,
            EvidenceCreateRequest(
                evidence_type="historical_runs",
                evidence_key=f"run:{run.id}:history",
                source="pipeline_runs",
                title="Recent pipeline run history",
                data={
                    "runs": [
                        {
                            "id": str(history.id),
                            "external_run_id": history.external_run_id,
                            "status": history.status,
                            "started_at": history.started_at.isoformat()
                            if history.started_at
                            else None,
                        }
                        for history in recent_runs
                    ]
                },
            ),
            actor_type="system",
            commit=False,
        )

    if task_run is not None:
        external_task_run_id = task_run.external_task_run_id
        task_status = task_run.status
        try_number = task_run.try_number
        await attach_evidence(
            session,
            incident.organization_id,
            incident.id,
            EvidenceCreateRequest(
                evidence_type="task_failure",
                evidence_key=f"task_run:{task_run.id}:failure",
                source="task_run",
                source_ref=external_task_run_id,
                title=f"Task failure details ({external_task_run_id})",
                data={
                    "task_run_id": str(task_run.id),
                    "status": task_status,
                    "try_number": try_number,
                    "started_at": task_run.started_at.isoformat() if task_run.started_at else None,
                    "ended_at": task_run.ended_at.isoformat() if task_run.ended_at else None,
                    "log_size_bytes": task_run.log_size_bytes,
                    "error_summary": task_run.error_summary,
                },
            ),
            actor_type="system",
            commit=False,
        )
        if task_run.error_summary:
            await attach_evidence(
                session,
                incident.organization_id,
                incident.id,
                EvidenceCreateRequest(
                    evidence_type="error_message",
                    evidence_key=f"task_run:{task_run.id}:error",
                    source="task_run",
                    source_ref=external_task_run_id,
                    title="Task failure error message",
                    content=task_run.error_summary[:MAX_EVIDENCE_CONTENT_LENGTH],
                ),
                actor_type="system",
                commit=False,
            )
        if task_run.log_text:
            await attach_evidence(
                session,
                incident.organization_id,
                incident.id,
                EvidenceCreateRequest(
                    evidence_type="pipeline_logs",
                    evidence_key=f"task_run:{task_run.id}:log_tail",
                    source="task_run",
                    source_ref=external_task_run_id,
                    title="Task execution log excerpt",
                    content=task_run.log_text[-MAX_EVIDENCE_CONTENT_LENGTH:],
                    data={"full_log_size_bytes": task_run.log_size_bytes, "excerpt": "tail"},
                ),
                actor_type="system",
                commit=False,
            )


async def process_pipeline_failure_event(
    session: AsyncSession, organization_id: UUID, pipeline_run_id: UUID
) -> list[UUID]:
    """Load authoritative failure data and create idempotent incidents + evidence.

    One transaction commits all incidents, evidence, and audit records together, so a
    retry after a transient failure can safely re-run the entire handler.
    """
    started = time.monotonic()
    outcome = "success"
    try:
        run, pipeline, failed_tasks = await _load_failure_context(
            session, organization_id, pipeline_run_id
        )
        history_result = await session.execute(
            scoped_select(PipelineRun, organization_id)
            .where(
                PipelineRun.pipeline_id == pipeline.id,
                PipelineRun.id != run.id,
            )
            .order_by(PipelineRun.created_at.desc())
            .limit(_MAX_HISTORICAL_RUNS)
        )
        recent_runs = list(history_result.scalars())

        targets: list[TaskRun | None] = list(failed_tasks) if failed_tasks else [None]
        severity = _severity_for_failure(run, failed_tasks)
        incident_ids: list[UUID] = []
        for task_run in targets:
            error_summary = task_run.error_summary if task_run is not None else None
            classification = _classify_failure(error_summary or run.status)
            task_ref = (
                f"task '{task_run.external_task_run_id}'" if task_run is not None else "run"
            )
            title = f"{pipeline.name} failed: {task_ref} ({run.external_run_id})"[
                :MAX_TITLE_LENGTH
            ]
            description = (
                f"Pipeline '{pipeline.name}' (external DAG '{pipeline.external_dag_id}') "
                f"run '{run.external_run_id}' entered status '{run.status}'. "
                f"Failure detected on {task_ref}."
            )
            payload = IncidentCreateRequest(
                pipeline_id=pipeline.id,
                pipeline_run_id=run.id,
                failed_task_run_id=task_run.id if task_run is not None else None,
                title=title,
                description=description,
                severity=severity,
                source="pipeline_failure_event",
                external_ref=run.external_run_id,
                error_summary=error_summary,
                failure_classification=classification,
                metadata={
                    "run_status": run.status,
                    "task_status": task_run.status if task_run is not None else None,
                    "failure_classification": classification,
                },
            )
            incident, _created = await create_incident(
                session,
                organization_id,
                payload,
                actor_type="system",
                source="pipeline_failure_event",
                commit=False,
            )
            incident_ids.append(incident.id)
            await _attach_failure_evidence(
                session, incident, run, pipeline, task_run, recent_runs
            )
        await session.commit()
        metrics.incr("datasentinel_incident_failure_events_total", outcome="success")
        logger.info(
            "Processed pipeline failure event",
            extra={
                "event": "incident.failure_event_processed",
                "organization_id": str(organization_id),
                "pipeline_run_id": str(pipeline_run_id),
                "incident_count": len(incident_ids),
            },
        )
        return incident_ids
    except Exception as exc:
        outcome = "failure"
        reason = getattr(exc, "code", type(exc).__name__)
        if isinstance(reason, str) and reason in {"run_not_failed", "resource_not_found"}:
            metrics.incr("datasentinel_incident_processing_failures_total", reason=reason)
            logger.warning(
                "Permanent incident processing failure",
                extra={
                    "event": "incident.failure_event_permanent_error",
                    "organization_id": str(organization_id),
                    "pipeline_run_id": str(pipeline_run_id),
                    "reason": reason,
                },
            )
            from app.errors import PermanentJobError

            raise PermanentJobError(
                f"Cannot process pipeline failure event: {reason}", code=reason
            ) from exc
        metrics.incr("datasentinel_incident_processing_failures_total", reason="unexpected")
        raise
    finally:
        metrics.incr(
            "datasentinel_incident_processing_duration_seconds",
            amount=time.monotonic() - started,
            outcome=outcome,
        )
