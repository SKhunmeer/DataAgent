from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

PIPELINE_RUN_STATUSES = frozenset(
    {"queued", "running", "success", "failed", "upstream_failed", "skipped"}
)
TASK_RUN_STATUSES = frozenset(
    {"queued", "running", "success", "failed", "upstream_failed", "skipped", "retry"}
)
ACTIVE_RUN_STATUSES = frozenset({"queued", "running"})


class TaskDefinitionIn(BaseModel):
    external_task_id: str = Field(min_length=1, max_length=200)
    task_type: str | None = Field(default=None, max_length=100)
    depends_on_task_ids: list[str] = Field(default_factory=list)


class PipelineCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    external_dag_id: str = Field(min_length=1, max_length=200)
    external_connection_ref: str = Field(min_length=1, max_length=200)
    orchestrator: str = Field(default="airflow", max_length=50)
    warehouse_type: str = Field(default="postgres", max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)
    tasks: list[TaskDefinitionIn] = Field(default_factory=list)


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    external_task_id: str
    task_type: str | None
    depends_on_task_ids: list[str]


class PipelineOut(BaseModel):
    id: UUID
    name: str
    orchestrator: str
    external_dag_id: str
    external_connection_ref: str
    warehouse_type: str
    is_active: bool
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class PipelineDetailOut(PipelineOut):
    tasks: list[TaskOut]
    task_order: list[str]


class TaskRunIn(BaseModel):
    external_task_id: str = Field(min_length=1, max_length=200)
    external_task_run_id: str | None = Field(default=None, max_length=200)
    try_number: int = Field(default=1, ge=1)
    status: str
    started_at: datetime | None = None
    ended_at: datetime | None = None
    log_text: str | None = Field(default=None, max_length=1_000_000)
    error_summary: str | None = Field(default=None, max_length=4000)

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: str) -> str:
        if value not in TASK_RUN_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(TASK_RUN_STATUSES))}")
        return value


class PipelineRunCreateRequest(BaseModel):
    external_run_id: str = Field(min_length=1, max_length=200)
    status: str
    started_at: datetime | None = None
    ended_at: datetime | None = None
    run_metadata: dict[str, Any] = Field(default_factory=dict)
    tasks: list[TaskRunIn] = Field(default_factory=list)

    @field_validator("status")
    @classmethod
    def _check_status(cls, value: str) -> str:
        if value not in PIPELINE_RUN_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(PIPELINE_RUN_STATUSES))}")
        return value


class TaskRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    pipeline_task_id: UUID
    external_task_run_id: str
    try_number: int
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    log_size_bytes: int | None
    error_summary: str | None


class PipelineRunOut(BaseModel):
    id: UUID
    organization_id: UUID
    pipeline_id: UUID
    external_run_id: str
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    run_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    task_runs: list[TaskRunOut] = Field(default_factory=list)
