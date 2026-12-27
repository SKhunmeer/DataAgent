"""add active pipeline run unique index

Revision ID: 7c1a2b3d4e5f
Revises: 920d4820ac1e
Create Date: 2026-12-27 00:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7c1a2b3d4e5f"
down_revision: str | None = "920d4820ac1e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_pipeline_runs_active_per_pipeline",
        "pipeline_runs",
        ["pipeline_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_index("uq_pipeline_runs_active_per_pipeline", table_name="pipeline_runs")
