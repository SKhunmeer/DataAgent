"""Enforce job queue and identity invariants and add lease/dedupe/session indexes."""

import sqlalchemy as sa

from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "e9f0a1b2c3d4"
branch_labels = None
depends_on = None

_LOCK_CONSISTENCY = (
    "(status = 'running' AND locked_by IS NOT NULL AND locked_at IS NOT NULL) OR "
    "(status <> 'running' AND locked_by IS NULL AND locked_at IS NULL)"
)

# Base.metadata's naming convention prefixes check names with ck_<table>_.
_STATUS_CHECK = "status IN ('queued', 'running', 'succeeded', 'failed')"


def upgrade() -> None:
    # Normalize any legacy rows that violate lock consistency before adding constraints.
    op.execute(
        "UPDATE jobs SET locked_by = NULL, locked_at = NULL "
        "WHERE status <> 'running' AND (locked_by IS NOT NULL OR locked_at IS NOT NULL)"
    )
    op.execute(
        "UPDATE jobs SET locked_by = COALESCE(locked_by, 'recovered:migration'), "
        "locked_at = COALESCE(locked_at, created_at) "
        "WHERE status = 'running' AND (locked_by IS NULL OR locked_at IS NULL)"
    )
    op.create_check_constraint("status_allowed", "jobs", _STATUS_CHECK)
    op.create_check_constraint("attempts_nonnegative", "jobs", "attempts >= 0")
    op.create_check_constraint("max_attempts_positive", "jobs", "max_attempts >= 1")
    op.create_check_constraint("attempts_bounded", "jobs", "attempts <= max_attempts")
    op.create_check_constraint("lock_state_consistent", "jobs", _LOCK_CONSISTENCY)
    op.create_index(
        "ix_jobs_running_locked_at",
        "jobs",
        ["locked_at"],
        unique=False,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "ix_jobs_organization_id_type_status",
        "jobs",
        ["organization_id", "job_type", "status"],
        unique=False,
    )
    op.create_index(
        "ix_evidence_items_dedupe_lookup",
        "evidence_items",
        ["incident_id", "evidence_type", "source", "title"],
        unique=False,
    )
    op.create_check_constraint(
        "membership_role_allowed",
        "memberships",
        "role IN ('owner', 'admin', 'member', 'viewer')",
    )
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_sessions_expires_at", table_name="sessions")
    op.drop_constraint("membership_role_allowed", "memberships", type_="check")
    op.drop_index("ix_evidence_items_dedupe_lookup", table_name="evidence_items")
    op.drop_index("ix_jobs_organization_id_type_status", table_name="jobs")
    op.drop_index("ix_jobs_running_locked_at", table_name="jobs")
    op.drop_constraint("lock_state_consistent", "jobs", type_="check")
    op.drop_constraint("attempts_bounded", "jobs", type_="check")
    op.drop_constraint("max_attempts_positive", "jobs", type_="check")
    op.drop_constraint("attempts_nonnegative", "jobs", type_="check")
    op.drop_constraint("status_allowed", "jobs", type_="check")
