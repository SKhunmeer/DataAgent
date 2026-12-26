import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, TimestampMixin, UUIDPkMixin

INCIDENT_STATUSES = (
    "new",
    "investigating",
    "needs_info",
    "awaiting_approval",
    "approved",
    "rejected",
    "recovering",
    "resolved",
    "needs_attention",
    "closed",
)


class Incident(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "incidents"

    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipelines.id"), nullable=False
    )
    pipeline_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipeline_runs.id"), nullable=True
    )
    failed_task_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("task_runs.id"), nullable=True
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(
        Text, nullable=False, default="medium", server_default="medium"
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="new", server_default="new")
    source: Mapped[str] = mapped_column(Text, nullable=False)
    external_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default="{}"
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('new','investigating','needs_info','awaiting_approval','approved',"
            "'rejected','recovering','resolved','needs_attention','closed')",
            name="status_allowed",
        ),
        CheckConstraint(
            "severity IN ('low','medium','high','critical')", name="severity_allowed"
        ),
        Index(
            "ix_incidents_organization_id_status_created_at",
            "organization_id",
            "status",
            text("created_at DESC"),
        ),
        Index(
            "ix_incidents_organization_id_pipeline_id_created_at",
            "organization_id",
            "pipeline_id",
            text("created_at DESC"),
        ),
    )


class EvidenceItem(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "evidence_items"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    investigation_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("investigation_sessions.id"), nullable=True
    )
    evidence_type: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    data: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_evidence_items_incident_id_evidence_type", "incident_id", "evidence_type"),
        Index("ix_evidence_items_organization_id", "organization_id"),
    )


class SchemaSnapshot(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "schema_snapshots"

    dataset_key: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    columns: Mapped[list] = mapped_column(JSONB, nullable=False)
    source_ref: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index(
            "ix_schema_snapshots_organization_id_dataset_key_snapshot_at",
            "organization_id",
            "dataset_key",
            text("snapshot_at DESC"),
        ),
    )


class LineageEdge(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "lineage_edges"

    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    edge_type: Mapped[str] = mapped_column(Text, nullable=False)
    pipeline_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipelines.id"), nullable=True
    )
    metadata_: Mapped[dict] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default="{}"
    )

    __table_args__ = (
        UniqueConstraint(
            "organization_id", "source_type", "source_key", "target_type", "target_key", "edge_type"
        ),
        Index(
            "ix_lineage_edges_organization_id_source_key",
            "organization_id",
            "source_key",
        ),
        Index(
            "ix_lineage_edges_organization_id_target_key",
            "organization_id",
            "target_key",
        ),
    )
