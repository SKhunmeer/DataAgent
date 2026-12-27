from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status

from app.auth.dependencies import CurrentContext, SessionDep, require_roles
from app.models.pipeline import Pipeline, PipelineRun, TaskRun
from app.schemas.pipeline import (
    PipelineCreateRequest,
    PipelineDetailOut,
    PipelineOut,
    PipelineRunCreateRequest,
    PipelineRunOut,
    TaskRunOut,
)
from app.services import pipelines as pipeline_service
from app.services.auth import SessionContext
from app.services.tenant import get_organization_resource

router = APIRouter(prefix="/pipelines", tags=["pipelines"])

WriteContext = Annotated[SessionContext, Depends(require_roles("owner", "admin"))]


def _pipeline_out(pipeline: Pipeline) -> dict[str, object]:
    return {
        "id": pipeline.id,
        "name": pipeline.name,
        "orchestrator": pipeline.orchestrator,
        "external_dag_id": pipeline.external_dag_id,
        "external_connection_ref": pipeline.external_connection_ref,
        "warehouse_type": pipeline.warehouse_type,
        "is_active": pipeline.is_active,
        "metadata": pipeline.metadata_,
        "created_at": pipeline.created_at,
        "updated_at": pipeline.updated_at,
    }


def _run_out(run: PipelineRun, task_runs: list[TaskRun]) -> dict[str, object]:
    return {
        "id": run.id,
        "organization_id": run.organization_id,
        "pipeline_id": run.pipeline_id,
        "external_run_id": run.external_run_id,
        "status": run.status,
        "started_at": run.started_at,
        "ended_at": run.ended_at,
        "run_metadata": run.run_metadata,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "task_runs": [TaskRunOut.model_validate(task_run) for task_run in task_runs],
    }


@router.post("", response_model=PipelineDetailOut, status_code=status.HTTP_201_CREATED)
async def create_pipeline(
    payload: PipelineCreateRequest,
    context: WriteContext,
    session: SessionDep,
) -> PipelineDetailOut:
    pipeline, tasks = await pipeline_service.create_pipeline(
        session, context.organization.id, payload
    )
    return PipelineDetailOut(
        **_pipeline_out(pipeline),
        tasks=tasks,  # type: ignore[arg-type]
        task_order=pipeline_service.ordered_task_ids(tasks),
    )


@router.get("", response_model=list[PipelineOut])
async def list_pipelines(context: CurrentContext, session: SessionDep) -> list[PipelineOut]:
    pipelines = await pipeline_service.list_pipelines(session, context.organization.id)
    return [PipelineOut(**_pipeline_out(pipeline)) for pipeline in pipelines]


@router.get("/{pipeline_id}", response_model=PipelineDetailOut)
async def get_pipeline(
    pipeline_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> PipelineDetailOut:
    pipeline = await get_organization_resource(
        session, Pipeline, pipeline_id, context.organization.id
    )
    tasks = await pipeline_service.get_pipeline_tasks(
        session, context.organization.id, pipeline_id
    )
    return PipelineDetailOut(
        **_pipeline_out(pipeline),
        tasks=tasks,  # type: ignore[arg-type]
        task_order=pipeline_service.ordered_task_ids(tasks),
    )


@router.post(
    "/{pipeline_id}/runs",
    response_model=PipelineRunOut,
    status_code=status.HTTP_201_CREATED,
)
async def ingest_run(
    pipeline_id: UUID,
    payload: PipelineRunCreateRequest,
    context: WriteContext,
    session: SessionDep,
) -> PipelineRunOut:
    run, task_runs = await pipeline_service.ingest_run(
        session, context.organization.id, pipeline_id, payload
    )
    return PipelineRunOut(**_run_out(run, task_runs))  # type: ignore[arg-type]


@router.get("/{pipeline_id}/runs/{run_id}", response_model=PipelineRunOut)
async def get_run(
    pipeline_id: UUID,
    run_id: UUID,
    context: CurrentContext,
    session: SessionDep,
) -> PipelineRunOut:
    run, task_runs = await pipeline_service.get_run(
        session, context.organization.id, pipeline_id, run_id
    )
    return PipelineRunOut(**_run_out(run, task_runs))  # type: ignore[arg-type]
