"""incident management foundation

Revision ID: b7e4c2d9a1f0
Revises: 7c1a2b3d4e5f
Create Date: 2026-12-27 09:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b7e4c2d9a1f0"
down_revision: str | None = "7c1a2b3d4e5f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = (
    "status IN ('new','investigating','needs_info','awaiting_approval','approved',"
    "'rejected','recovering','resolved','needs_attention','closed')"
)
_NEW_STATUSES = _OLD_STATUSES


def _replace_status_check(name: str, sql: str) -> None:
    # The initial schema created this constraint as ck_incidents_status_allowed, but some
    # naming-convention environments expose a double-prefixed name. Drop either safely.
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_incidents_status_allowed') THEN
                    ALTER TABLE incidents DROP CONSTRAINT ck_incidents_status_allowed;
                ELSIF EXISTS (
                    SELECT 1 FROM pg_constraint WHERE conname = 'ck_incidents_ck_incidents_status_allowed'
                ) THEN
                    ALTER TABLE incidents DROP CONSTRAINT ck_incidents_ck_incidents_status_allowed;
                END IF;
            END $$;
            """
        )
    )
    op.create_check_constraint(name, "incidents", sql)


def upgrade() -> None:
    op.add_column("incidents", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("incidents", sa.Column("error_summary", sa.Text(), nullable=True))
    op.add_column(
        "incidents", sa.Column("failure_classification", sa.Text(), nullable=True)
    )

    # Reconcile any legacy/WIP values before tightening the check constraint.
    op.execute(sa.text("UPDATE incidents SET status = 'new' WHERE status = 'open'"))
    op.execute(
        sa.text(
            "UPDATE incidents SET status = 'closed', closed_at = COALESCE(closed_at, now()) "
            "WHERE status = 'dismissed'"
        )
    )

    op.alter_column(
        "incidents",
        "status",
        server_default="new",
        existing_type=sa.Text(),
        existing_nullable=False,
    )
    _replace_status_check("ck_incidents_status_allowed", _NEW_STATUSES)

    op.create_index("ix_incidents_organization_id", "incidents", ["organization_id"])
    op.create_index(
        "ix_incidents_organization_id_severity", "incidents", ["organization_id", "severity"]
    )
    op.create_index(
        "uq_incidents_org_run_no_task",
        "incidents",
        ["organization_id", "pipeline_run_id"],
        unique=True,
        postgresql_where=sa.text("pipeline_run_id IS NOT NULL AND failed_task_run_id IS NULL"),
    )
    op.create_index(
        "uq_incidents_org_run_task",
        "incidents",
        ["organization_id", "pipeline_run_id", "failed_task_run_id"],
        unique=True,
        postgresql_where=sa.text(
            "pipeline_run_id IS NOT NULL AND failed_task_run_id IS NOT NULL"
        ),
    )

    op.add_column("evidence_items", sa.Column("evidence_key", sa.Text(), nullable=True))
    op.create_index(
        "ix_evidence_items_incident_id_created_at",
        "evidence_items",
        ["incident_id", "created_at"],
    )
    op.create_index(
        "uq_evidence_items_organization_incident_evidence_key",
        "evidence_items",
        ["organization_id", "incident_id", "evidence_key"],
        unique=True,
        postgresql_where=sa.text("evidence_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_evidence_items_organization_incident_evidence_key", table_name="evidence_items"
    )
    op.drop_index("ix_evidence_items_incident_id_created_at", table_name="evidence_items")
    op.drop_column("evidence_items", "evidence_key")

    op.drop_index("uq_incidents_org_run_task", table_name="incidents")
    op.drop_index("uq_incidents_org_run_no_task", table_name="incidents")
    op.drop_index("ix_incidents_organization_id_severity", table_name="incidents")
    op.drop_index("ix_incidents_organization_id", table_name="incidents")

    _replace_status_check("ck_incidents_status_allowed", _OLD_STATUSES)
    op.alter_column(
        "incidents",
        "status",
        server_default="new",
        existing_type=sa.Text(),
        existing_nullable=False,
    )
    op.drop_column("incidents", "failure_classification")
    op.drop_column("incidents", "error_summary")
    op.drop_column("incidents", "closed_at")
