from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError, ConflictError, NotFoundError
from app.models.audit import Job
from app.models.pipeline import Pipeline, PipelineRun, PipelineTask, TaskRun
from app.schemas.pipeline import (
    ACTIVE_RUN_STATUSES,
    PipelineCreateRequest,
    PipelineRunCreateRequest,
)
from app.security.redaction import bounded_json, redact_text
from app.services import jobs as job_service
from app.services.incidents import FAILED_RUN_STATUSES
from app.services.task_graph import topological_order, validate_task_definitions
from app.services.tenant import get_organization_resource, scoped_select
from app.workers.handlers.incidents import PIPELINE_FAILURE_EVENT_JOB
from app.workers.queue import enqueue_job_safely


async def _schedule_failure_event_job(
    session: AsyncSession, organization_id: UUID, run: PipelineRun
) -> UUID | None:
    """Create the durable failure-event job in the same transaction as the run update."""
    if run.status not in FAILED_RUN_STATUSES:
        return None
    payload = {"pipeline_run_id": str(run.id)}
    pending = await session.execute(
        select(Job.id)
        .where(
            Job.organization_id == organization_id,
            Job.job_type == PIPELINE_FAILURE_EVENT_JOB,
            Job.status.in_(("queued", "running")),
            Job.payload.contains(payload),
        )
        .limit(1)
    )
    if pending.scalar_one_or_none() is not None:
        return None
    job = await job_service.create_job(
        session,
        organization_id=organization_id,
        job_type=PIPELINE_FAILURE_EVENT_JOB,
        payload=payload,
    )
    await session.flush()
    return job.id


async def create_pipeline(
    session: AsyncSession,
    organization_id: UUID,
    payload: PipelineCreateRequest,
) -> tuple[Pipeline, list[PipelineTask]]:
    validate_task_definitions(
        [(task.external_task_id, task.depends_on_task_ids) for task in payload.tasks]
    )

    duplicate = await session.execute(
        scoped_select(Pipeline, organization_id).where(
            Pipeline.external_dag_id == payload.external_dag_id
        )
    )
    if duplicate.scalar_one_or_none() is not None:
        raise ConflictError(
            "A pipeline with this external DAG id already exists.",
            code="pipeline_exists",
        )

    pipeline = Pipeline(
        organization_id=organization_id,
        name=payload.name,
        orchestrator=payload.orchestrator,
        external_dag_id=payload.external_dag_id,
        external_connection_ref=payload.external_connection_ref,
        warehouse_type=payload.warehouse_type,
        metadata_=bounded_json(payload.metadata),
    )
    session.add(pipeline)
    await session.flush()

    tasks = [
        PipelineTask(
            organization_id=organization_id,
            pipeline_id=pipeline.id,
            external_task_id=task.external_task_id,
            task_type=task.task_type,
            depends_on_task_ids=list(task.depends_on_task_ids),
        )
        for task in payload.tasks
    ]
    session.add_all(tasks)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ConflictError(
            "A pipeline with this external DAG id already exists.",
            code="pipeline_exists",
        ) from None
    return pipeline, tasks


async def list_pipelines(session: AsyncSession, organization_id: UUID) -> list[Pipeline]:
    result = await session.execute(
        scoped_select(Pipeline, organization_id).order_by(
            Pipeline.created_at.desc(), Pipeline.id.asc()
        )
    )
    return list(result.scalars())


async def get_pipeline_tasks(
    session: AsyncSession,
    organization_id: UUID,
    pipeline_id: UUID,
) -> list[PipelineTask]:
    result = await session.execute(
        scoped_select(PipelineTask, organization_id)
        .where(PipelineTask.pipeline_id == pipeline_id)
        .order_by(PipelineTask.external_task_id.asc())
    )
    return list(result.scalars())


def ordered_task_ids(tasks: list[PipelineTask]) -> list[str]:
    return topological_order([(task.external_task_id, task.depends_on_task_ids) for task in tasks])


async def ingest_run(
    session: AsyncSession,
    organization_id: UUID,
    pipeline_id: UUID,
    payload: PipelineRunCreateRequest,
) -> tuple[PipelineRun, list[TaskRun]]:
    pipeline = await get_organization_resource(session, Pipeline, pipeline_id, organization_id)

    existing_run = await session.execute(
        scoped_select(PipelineRun, organization_id).where(
            PipelineRun.pipeline_id == pipeline.id,
            PipelineRun.external_run_id == payload.external_run_id,
        )
    )
    run = existing_run.scalar_one_or_none()
    if run is None:
        run = PipelineRun(
            organization_id=organization_id,
            pipeline_id=pipeline.id,
            external_run_id=payload.external_run_id,
            status=payload.status,
        )

    if payload.status in ACTIVE_RUN_STATUSES:
        active_stmt = scoped_select(PipelineRun, organization_id).where(
            PipelineRun.pipeline_id == pipeline.id,
            PipelineRun.status.in_(ACTIVE_RUN_STATUSES),
        )
        if run.id is not None:
            active_stmt = active_stmt.where(PipelineRun.id != run.id)
        active = await session.execute(active_stmt)
        if active.scalar_one_or_none() is not None:
            raise ConflictError(
                "The pipeline already has an active run.",
                code="active_run_exists",
            )

    tasks_result = await session.execute(
        scoped_select(PipelineTask, organization_id).where(PipelineTask.pipeline_id == pipeline.id)
    )
    tasks_by_external_id = {task.external_task_id: task for task in tasks_result.scalars()}

    run.status = payload.status
    if payload.started_at is not None:
        run.started_at = payload.started_at
    if payload.ended_at is not None:
        run.ended_at = payload.ended_at
    run.run_metadata = bounded_json(payload.run_metadata)
    session.add(run)
    await session.flush()

    existing_tasks_result = await session.execute(
        scoped_select(TaskRun, organization_id).where(TaskRun.pipeline_run_id == run.id)
    )
    task_runs_by_key = {
        (task_run.pipeline_task_id, task_run.external_task_run_id, task_run.try_number): task_run
        for task_run in existing_tasks_result.scalars()
    }

    touched: list[TaskRun] = []
    for item in payload.tasks:
        task = tasks_by_external_id.get(item.external_task_id)
        if task is None:
            raise AppError(
                f"Task '{item.external_task_id}' is not registered for this pipeline.",
                code="unknown_task",
                status_code=422,
            )
        external_task_run_id = item.external_task_run_id or (
            f"{payload.external_run_id}:{item.external_task_id}:{item.try_number}"
        )
        log_text = item.log_text
        task_run = task_runs_by_key.get((task.id, external_task_run_id, item.try_number))
        if task_run is None:
            task_run = TaskRun(
                organization_id=organization_id,
                pipeline_run_id=run.id,
                pipeline_task_id=task.id,
                external_task_run_id=external_task_run_id,
                try_number=item.try_number,
                status=item.status,
            )
            session.add(task_run)
            task_runs_by_key[(task.id, external_task_run_id, item.try_number)] = task_run
        task_run.status = item.status
        if item.started_at is not None:
            task_run.started_at = item.started_at
        if item.ended_at is not None:
            task_run.ended_at = item.ended_at
        if log_text is not None:
            task_run.log_text = redact_text(log_text, 1_000_000)
            task_run.log_size_bytes = len(log_text.encode())
        task_run.error_summary = (
            redact_text(item.error_summary, 4_000) if item.error_summary is not None else None
        )
        touched.append(task_run)
    failure_job_id = await _schedule_failure_event_job(session, organization_id, run)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ConflictError(
            "The run conflicts with an existing run.", code="run_conflict"
        ) from None
    if failure_job_id is not None:
        # Redis is only a wake-up signal; the DB job row is the source of truth.
        await enqueue_job_safely(failure_job_id)
    # Server-side onupdate values are expired after an UPDATE; reload the run for the response.
    await session.refresh(run)
    all_task_runs = await session.execute(
        scoped_select(TaskRun, organization_id).where(TaskRun.pipeline_run_id == run.id)
    )
    return run, list(all_task_runs.scalars())


async def get_run(
    session: AsyncSession,
    organization_id: UUID,
    pipeline_id: UUID,
    run_id: UUID,
) -> tuple[PipelineRun, list[TaskRun]]:
    pipeline = await get_organization_resource(session, Pipeline, pipeline_id, organization_id)
    result = await session.execute(
        scoped_select(PipelineRun, organization_id).where(
            PipelineRun.id == run_id,
            PipelineRun.pipeline_id == pipeline.id,
        )
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise NotFoundError("Resource not found.", code="resource_not_found")
    task_result = await session.execute(
        select(TaskRun)
        .where(
            TaskRun.organization_id == organization_id,
            TaskRun.pipeline_run_id == run.id,
        )
        .order_by(TaskRun.external_task_run_id.asc())
    )
    return run, list(task_result.scalars())
