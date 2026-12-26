import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, TimestampMixin, UUIDPkMixin


class ProposedFix(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "proposed_fixes"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    root_cause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("root_causes.id"), nullable=False
    )
    investigation_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("investigation_sessions.id"), nullable=False
    )
    fix_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    fix_hash: Mapped[str] = mapped_column(Text, nullable=False)
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    base_config_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("pipeline_configs.id"), nullable=True
    )
    action_type: Mapped[str] = mapped_column(Text, nullable=False)
    diff: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(Text, nullable=False)
    rollback_plan: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="draft", server_default="draft"
    )

    __table_args__ = (
        UniqueConstraint("incident_id", "fix_version"),
        CheckConstraint(
            "target_type IN ('sql_model','dag_config','task_config')",
            name="target_type_allowed",
        ),
        CheckConstraint(
            "action_type IN ('patch_sql','patch_dag_config','retry_task')",
            name="action_type_allowed",
        ),
        CheckConstraint(
            "risk_level IN ('low','medium','high')", name="risk_level_allowed"
        ),
        CheckConstraint(
            "status IN ('draft','policy_blocked','validating','validated','validation_failed',"
            "'awaiting_approval','approved','rejected','executed','failed')",
            name="status_allowed",
        ),
        Index("ix_proposed_fixes_incident_id_status", "incident_id", "status"),
        Index("ix_proposed_fixes_organization_id", "organization_id"),
    )


class ValidationResult(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "validation_results"

    proposed_fix_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("proposed_fixes.id"), nullable=False
    )
    fix_hash: Mapped[str] = mapped_column(Text, nullable=False)
    sandbox_run_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    checks: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    output_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('passed','failed','error','timeout')",
            name="status_allowed",
        ),
        Index("ix_validation_results_proposed_fix_id", "proposed_fix_id"),
        Index("ix_validation_results_organization_id", "organization_id"),
    )


class Approval(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "approvals"

    proposed_fix_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("proposed_fixes.id"), nullable=False
    )
    fix_hash: Mapped[str] = mapped_column(Text, nullable=False)
    validation_result_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("validation_results.id"), nullable=True
    )
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    decided_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("decision IN ('approved','rejected')", name="decision_allowed"),
        Index("ix_approvals_proposed_fix_id_decided_at", "proposed_fix_id", "decided_at"),
        Index("ix_approvals_organization_id", "organization_id"),
    )


class RecoveryExecution(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "recovery_executions"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("incidents.id"), nullable=False
    )
    proposed_fix_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("proposed_fixes.id"), nullable=False
    )
    approval_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("approvals.id"), nullable=False
    )
    action_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    external_action_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    result_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    verification_checks: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    verification_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed','verification_failed')",
            name="status_allowed",
        ),
        CheckConstraint(
            "verification_status IS NULL OR verification_status IN ('passed','failed','not_run')",
            name="verification_status_allowed",
        ),
        Index("ix_recovery_executions_incident_id_created_at", "incident_id", "created_at"),
        Index("ix_recovery_executions_organization_id", "organization_id"),
    )
