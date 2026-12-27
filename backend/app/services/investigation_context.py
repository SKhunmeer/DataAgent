"""Tenant-scoped, bounded preparation of factual incident investigation context."""

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import NotFoundError
from app.models.incident import EvidenceItem, LineageEdge
from app.models.pipeline import Pipeline, PipelineConfig, PipelineRun, PipelineTask, TaskRun
from app.observability.metrics import metrics
from app.schemas.investigation import ContextSection, EvidenceReference, InvestigationContext
from app.security.redaction import bounded_json, redact_text
from app.services.incidents import get_incident
from app.services.tenant import scoped_select

logger = logging.getLogger("datasentinel.investigation_context")

MAX_EVIDENCE_ITEMS = 40
MAX_TASK_RUNS = 100
MAX_HISTORY_RUNS = 10
MAX_CONFIGS = 5
MAX_LOG_CHARS = 8_000
MAX_CONTEXT_BYTES = 128_000


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    normalized = _utc(value)
    return normalized.isoformat() if normalized else None


def _duration(start: datetime | None, end: datetime | None) -> float | None:
    start_utc, end_utc = _utc(start), _utc(end)
    if start_utc is None or end_utc is None:
        return None
    return max(0.0, (end_utc - start_utc).total_seconds())


def _bounded_data(data: dict[str, Any]) -> dict[str, Any]:
    safe = bounded_json(data)
    encoded = json.dumps(safe, sort_keys=True, separators=(",", ":"), default=str)
    if len(encoded) <= 1_500:
        return safe
    return {"_truncated": True, "preview": encoded[:1_400]}


def _section(items: list[dict[str, Any]], reason: str | None = None) -> ContextSection:
    return ContextSection(
        status="available" if items else "unavailable",
        items=items,
        reason=reason if not items else None,
    )


async def build_investigation_context(
    session: AsyncSession, organization_id: UUID, incident_id: UUID
) -> InvestigationContext:
    """Build deterministic factual context while enforcing tenant filters in SQL."""
    started = time.monotonic()
    metrics.incr("datasentinel_investigation_context_build_attempts_total")
    try:
        incident = await get_incident(session, organization_id, incident_id)
        pipeline_result = await session.execute(
            scoped_select(Pipeline, organization_id).where(Pipeline.id == incident.pipeline_id)
        )
        pipeline = pipeline_result.scalar_one_or_none()
        if pipeline is None:
            raise NotFoundError("Resource not found.", code="resource_not_found")

        run: PipelineRun | None = None
        if incident.pipeline_run_id is not None:
            run_result = await session.execute(
                scoped_select(PipelineRun, organization_id).where(
                    PipelineRun.id == incident.pipeline_run_id,
                    PipelineRun.pipeline_id == pipeline.id,
                )
            )
            run = run_result.scalar_one_or_none()

        task_rows: list[tuple[TaskRun, PipelineTask]] = []
        if run is not None:
            task_result = await session.execute(
                select(TaskRun, PipelineTask)
                .join(PipelineTask, PipelineTask.id == TaskRun.pipeline_task_id)
                .where(
                    TaskRun.organization_id == organization_id,
                    TaskRun.pipeline_run_id == run.id,
                    PipelineTask.organization_id == organization_id,
                )
                .order_by(TaskRun.started_at.asc().nulls_last(), TaskRun.id.asc())
                .limit(MAX_TASK_RUNS + 1)
            )
            task_rows = list(task_result.all())
        tasks_truncated = len(task_rows) > MAX_TASK_RUNS
        task_rows = task_rows[:MAX_TASK_RUNS]

        evidence_result = await session.execute(
            scoped_select(EvidenceItem, organization_id)
            .where(EvidenceItem.incident_id == incident.id)
            .order_by(EvidenceItem.created_at.asc(), EvidenceItem.id.asc())
            .limit(MAX_EVIDENCE_ITEMS + 1)
        )
        evidence = list(evidence_result.scalars())
        evidence_truncated = len(evidence) > MAX_EVIDENCE_ITEMS
        evidence = evidence[:MAX_EVIDENCE_ITEMS]

        config_result = await session.execute(
            scoped_select(PipelineConfig, organization_id)
            .where(PipelineConfig.pipeline_id == pipeline.id, PipelineConfig.is_current.is_(True))
            .order_by(PipelineConfig.target_type.asc(), PipelineConfig.target_key.asc())
            .limit(MAX_CONFIGS + 1)
        )
        configs = list(config_result.scalars())
        config_truncated = len(configs) > MAX_CONFIGS
        configs = configs[:MAX_CONFIGS]

        histories: list[PipelineRun] = []
        if run is not None:
            history_result = await session.execute(
                scoped_select(PipelineRun, organization_id)
                .where(
                    PipelineRun.pipeline_id == pipeline.id,
                    PipelineRun.id != run.id,
                )
                .order_by(PipelineRun.started_at.desc().nulls_last(), PipelineRun.id.asc())
                .limit(MAX_HISTORY_RUNS)
            )
            histories = list(history_result.scalars())

        historical_task_map: dict[UUID, list[dict[str, Any]]] = {}
        if histories:
            history_task_result = await session.execute(
                select(TaskRun, PipelineTask)
                .join(PipelineTask, PipelineTask.id == TaskRun.pipeline_task_id)
                .where(
                    TaskRun.organization_id == organization_id,
                    TaskRun.pipeline_run_id.in_([item.id for item in histories]),
                    PipelineTask.organization_id == organization_id,
                )
                .order_by(TaskRun.pipeline_run_id.asc(), TaskRun.id.asc())
                .limit(MAX_TASK_RUNS)
            )
            for task, definition in history_task_result.all():
                if task.status in {"failed", "upstream_failed"}:
                    historical_task_map.setdefault(task.pipeline_run_id, []).append(
                        {
                            "task_id": definition.external_task_id,
                            "status": task.status,
                            "try_number": task.try_number,
                            "error": redact_text(task.error_summary, 500)
                            if task.error_summary
                            else None,
                        }
                    )

        lineage_result = await session.execute(
            scoped_select(LineageEdge, organization_id)
            .where(LineageEdge.pipeline_id == pipeline.id)
            .order_by(LineageEdge.created_at.asc(), LineageEdge.id.asc())
            .limit(MAX_EVIDENCE_ITEMS)
        )
        lineage_edges = list(lineage_result.scalars())

        task_items = [
            {
                "task_run_id": str(task.id),
                "task_id": definition.external_task_id,
                "task_name": definition.external_task_id,
                "task_type": definition.task_type,
                "status": task.status,
                "started_at": _iso(task.started_at),
                "ended_at": _iso(task.ended_at),
                "duration_seconds": _duration(task.started_at, task.ended_at),
                "dependencies": definition.depends_on_task_ids,
                "try_number": task.try_number,
                "external_task_run_id": redact_text(task.external_task_run_id, 300),
                "failed": task.status in {"failed", "upstream_failed"},
            }
            for task, definition in task_rows
        ]
        errors = [
            {
                "task_run_id": str(task.id),
                "task_id": definition.external_task_id,
                "error_type": "reported_error",
                "message": redact_text(task.error_summary, 4_000),
                "classification": incident.failure_classification,
                "source": "task_run",
                "source_ref": redact_text(task.external_task_run_id, 300),
            }
            for task, definition in task_rows
            if task.error_summary
        ]
        errors.extend(
            {
                "evidence_id": str(item.id),
                "error_type": item.evidence_type,
                "message": redact_text(item.content, 4_000) if item.content else None,
                "source": redact_text(item.source, 120),
                "source_ref": redact_text(item.source_ref, 300) if item.source_ref else None,
                "data": _bounded_data(item.data),
            }
            for item in evidence
            if item.evidence_type in {"error_message", "stack_trace"}
        )
        log_items = [
            {
                "task_run_id": str(task.id),
                "task_id": definition.external_task_id,
                "source": "task_run",
                "source_ref": redact_text(task.external_task_run_id, 300),
                "excerpt": "tail",
                "content": redact_text(task.log_text[-MAX_LOG_CHARS:], MAX_LOG_CHARS),
                "truncated": len(task.log_text) > MAX_LOG_CHARS,
                "full_log_size_bytes": task.log_size_bytes,
            }
            for task, definition in task_rows
            if task.log_text is not None
        ]
        log_items.extend(
            {
                "evidence_id": str(item.id),
                "source": redact_text(item.source, 120),
                "source_ref": redact_text(item.source_ref, 300) if item.source_ref else None,
                "excerpt": "evidence",
                "content": redact_text(item.content[-MAX_LOG_CHARS:], MAX_LOG_CHARS)
                if item.content
                else None,
                "truncated": bool(item.content and len(item.content) > MAX_LOG_CHARS),
                "data": _bounded_data(item.data),
            }
            for item in evidence
            if item.evidence_type == "pipeline_logs"
        )

        history_items = [
            {
                "run_id": str(history.id),
                "external_run_id": redact_text(history.external_run_id, 300),
                "status": history.status,
                "started_at": _iso(history.started_at),
                "ended_at": _iso(history.ended_at),
                "duration_seconds": _duration(history.started_at, history.ended_at),
                "failed_tasks": historical_task_map.get(history.id, []),
            }
            for history in histories
        ]
        config_items = [
            {
                "config_id": str(config.id),
                "target_type": config.target_type,
                "target_key": redact_text(config.target_key, 300),
                "version": config.version,
                "content_hash": config.content_hash,
                "is_current": True,
                "content": redact_text(config.content, 4_000),
                "historical_for_failed_run": False,
            }
            for config in configs
        ]

        schema_items = [
            {
                "evidence_id": str(item.id),
                "source_ref": item.source_ref,
                "data": _bounded_data(item.data),
            }
            for item in evidence
            if item.evidence_type == "schema_snapshot"
        ]
        lineage_items = [
            {
                "evidence_id": str(item.id),
                "source_ref": item.source_ref,
                "data": _bounded_data(item.data),
            }
            for item in evidence
            if item.evidence_type == "lineage"
        ]
        lineage_items.extend(
            {
                "edge_id": str(edge.id),
                "source_type": edge.source_type,
                "source_key": redact_text(edge.source_key, 300),
                "target_type": edge.target_type,
                "target_key": redact_text(edge.target_key, 300),
                "edge_type": edge.edge_type,
                "metadata": _bounded_data(edge.metadata_),
            }
            for edge in lineage_edges
        )
        # Schema snapshots have no pipeline-to-dataset relation, so only attached
        # snapshots can be tied to this incident without guessing.
        references = [
            EvidenceReference(
                id=item.id,
                evidence_type=item.evidence_type,
                source=redact_text(item.source, 120),
                source_ref=redact_text(item.source_ref, 300) if item.source_ref else None,
                observed_at=_utc(item.collected_at),
                collected_at=_utc(item.created_at) or datetime.now(UTC),
            )
            for item in evidence
        ]

        context = InvestigationContext(
            incident={
                "id": str(incident.id),
                "organization_id": str(incident.organization_id),
                "pipeline_id": str(incident.pipeline_id),
                "pipeline_run_id": (
                    str(incident.pipeline_run_id) if incident.pipeline_run_id else None
                ),
                "failed_task_run_id": str(incident.failed_task_run_id)
                if incident.failed_task_run_id
                else None,
                "title": redact_text(incident.title, 300),
                "description": redact_text(incident.description, 4_000)
                if incident.description
                else None,
                "status": incident.status,
                "severity": incident.severity,
                "source": redact_text(incident.source, 120),
                "failure_classification": incident.failure_classification,
                "opened_at": _iso(incident.opened_at),
                "created_at": _iso(incident.created_at),
            },
            pipeline=_section(
                [
                    {
                        "id": str(pipeline.id),
                        "name": redact_text(pipeline.name, 300),
                        "orchestrator": pipeline.orchestrator,
                        "external_dag_id": redact_text(pipeline.external_dag_id, 300),
                        "warehouse_type": pipeline.warehouse_type,
                        "metadata": _bounded_data(pipeline.metadata_),
                    }
                ]
            ),
            failed_run=_section(
                [
                    {
                        "id": str(run.id),
                        "external_run_id": redact_text(run.external_run_id, 300),
                        "status": run.status,
                        "started_at": _iso(run.started_at),
                        "ended_at": _iso(run.ended_at),
                        "duration_seconds": _duration(run.started_at, run.ended_at),
                        "metadata": _bounded_data(run.run_metadata),
                    }
                ]
                if run
                else [],
                "Incident has no linked pipeline run." if run is None else None,
            ),
            failed_tasks=ContextSection(
                status=(
                    "incomplete"
                    if tasks_truncated
                    else ("available" if task_items else "unavailable")
                ),
                items=task_items,
                reason="Task result limit reached." if tasks_truncated else None,
            ),
            errors=_section(errors, "No error details were collected."),
            logs=ContextSection(
                status=(
                    "incomplete"
                    if any(x["truncated"] for x in log_items)
                    else ("available" if log_items else "unavailable")
                ),
                items=log_items,
                reason="Log excerpts were truncated to the configured character limit."
                if any(x["truncated"] for x in log_items)
                else ("No log text was collected." if not log_items else None),
            ),
            configuration=ContextSection(
                status=(
                    "incomplete"
                    if config_truncated
                    else ("available" if config_items else "unavailable")
                ),
                items=config_items,
                reason=(
                    "Only currently stored configuration is available; it is not asserted as "
                    "the failed run's historical configuration."
                )
                if config_items
                else "No configuration records are available.",
            ),
            historical_runs=ContextSection(
                status="available" if history_items else "unavailable",
                items=history_items,
                reason=None if history_items else "No previous pipeline runs are available.",
            ),
            schema_context=_section(
                schema_items, "No schema evidence is attached to this incident."
            ),
            lineage_context=_section(
                lineage_items, "No lineage evidence is attached to this incident."
            ),
            evidence_summary={
                "count": len(evidence),
                "truncated": evidence_truncated,
                "by_type": {
                    key: sum(1 for item in evidence if item.evidence_type == key)
                    for key in sorted({item.evidence_type for item in evidence})
                },
            },
            evidence_references=references,
            missing_information=[
                name
                for name, available in (
                    ("pipeline_run", run is not None),
                    ("task_run_details", bool(task_items)),
                    ("error_details", bool(errors)),
                    ("logs", bool(log_items)),
                    ("configuration", bool(config_items)),
                    ("historical_runs", bool(history_items)),
                    ("schema_snapshot", bool(schema_items)),
                    ("lineage", bool(lineage_items)),
                )
                if not available
            ],
            collection_metadata={
                "built_at": datetime.now(UTC).isoformat(),
                "evidence_limit": MAX_EVIDENCE_ITEMS,
                "task_run_limit": MAX_TASK_RUNS,
                "historical_run_limit": MAX_HISTORY_RUNS,
                "log_excerpt_limit_chars": MAX_LOG_CHARS,
                "pattern_redaction": "enabled; not complete secret detection",
            },
        )
        encoded = json.dumps(context.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        if len(encoded.encode()) > MAX_CONTEXT_BYTES:
            # Logs are the largest untrusted section; omit them explicitly until the
            # serialized contract fits rather than returning an oversized payload.
            context.logs = ContextSection(
                status="omitted", items=[], reason="Context payload size limit reached."
            )
            encoded = json.dumps(
                context.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            )
            if len(encoded.encode()) > MAX_CONTEXT_BYTES:
                context.evidence_references = context.evidence_references[:10]
                context.evidence_summary["references_truncated"] = True
                encoded = json.dumps(
                    context.model_dump(mode="json"),
                    sort_keys=True,
                    separators=(",", ":"),
                )
            if len(encoded.encode()) > MAX_CONTEXT_BYTES:
                for section_name in (
                    "failed_tasks",
                    "errors",
                    "configuration",
                    "historical_runs",
                    "schema_context",
                    "lineage_context",
                ):
                    setattr(
                        context,
                        section_name,
                        ContextSection(
                            status="omitted",
                            items=[],
                            reason="Context payload size limit reached.",
                        ),
                    )
                context.evidence_references = []
                context.evidence_summary["details_omitted_for_size"] = True
        metrics.incr("datasentinel_investigation_context_builds_total", outcome="success")
        metrics.incr("datasentinel_investigation_context_evidence_count", amount=len(evidence))
        return context
    except Exception:
        metrics.incr("datasentinel_investigation_context_builds_total", outcome="failure")
        logger.exception(
            "Investigation context build failed", extra={"event": "context.build_failed"}
        )
        raise
    finally:
        metrics.incr(
            "datasentinel_investigation_context_build_duration_seconds",
            amount=time.monotonic() - started,
        )
