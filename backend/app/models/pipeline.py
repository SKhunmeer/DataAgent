import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, TimestampMixin, UUIDPkMixin


class Pipeline(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "pipelines"

    name: Mapped[str] = mapped_column(Text, nullable=False)
    orchestrator: Mapped[str] = mapped_column(
        Text, nullable=False, default="airflow", server_default="airflow"
    )
    external_dag_id: Mapped[str] = mapped_column(Text, nullable=False)
    external_connection_ref: Mapped[str] = mapped_column(Text, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="postgres", server_default="postgres"
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    metadata_: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default="{}"
    )

    __table_args__ = (
        UniqueConstraint("organization_id", "external_dag_id"),
        Index("ix_pipelines_organization_id", "organization_id"),
    )


class PipelineTask(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "pipeline_tasks"

    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipelines.id"), nullable=False
    )
    external_task_id: Mapped[str] = mapped_column(Text, nullable=False)
    task_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    depends_on_task_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )

    __table_args__ = (
        UniqueConstraint("pipeline_id", "external_task_id"),
        Index("ix_pipeline_tasks_organization_id", "organization_id"),
    )


class PipelineConfig(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "pipeline_configs"

    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipelines.id"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("pipeline_id", "target_type", "target_key", "version"),
        Index("ix_pipeline_configs_organization_id", "organization_id"),
    )


class PipelineRun(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "pipeline_runs"

    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipelines.id"), nullable=False
    )
    external_run_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    run_metadata: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    __table_args__ = (
        UniqueConstraint("pipeline_id", "external_run_id"),
        Index("ix_pipeline_runs_organization_id", "organization_id"),
        Index("ix_pipeline_runs_pipeline_id_started_at", "pipeline_id", text("started_at DESC")),
        Index(
            "uq_pipeline_runs_active_per_pipeline",
            "pipeline_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )


class TaskRun(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "task_runs"

    pipeline_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipeline_runs.id"), nullable=False
    )
    pipeline_task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipeline_tasks.id"), nullable=False
    )
    external_task_run_id: Mapped[str] = mapped_column(Text, nullable=False)
    try_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    log_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    log_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "pipeline_run_id", "pipeline_task_id", "external_task_run_id", "try_number"
        ),
        Index("ix_task_runs_pipeline_run_id_status", "pipeline_run_id", "status"),
    )
