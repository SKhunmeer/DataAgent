"""Backfill metadata identifiers into RAG search vectors and add a dense-scan index."""

import sqlalchemy as sa

from alembic import op

revision: str = "e9f0a1b2c3d4"
down_revision: str | None = "d7e8f9a0b1c2"
branch_labels = None
depends_on = None

_METADATA_TEXT = (
    "COALESCE(d.metadata->>'pipeline_identifier', '') || ' ' || "
    "COALESCE(d.metadata->>'dataset_identifier', '') || ' ' || "
    "COALESCE(d.metadata->>'schema_identifier', '')"
)


def upgrade() -> None:
    op.create_index(
        "ix_knowledge_chunks_org_embedding",
        "knowledge_chunks",
        ["organization_id", "is_parent", "embedding_model", "embedding_dimensions", "id"],
    )
    op.execute(
        sa.text(
            f"""
            UPDATE knowledge_chunks AS c
            SET search_vector = to_tsvector(
                'simple',
                d.title || ' ' || c.content || ' ' || {_METADATA_TEXT}
            )
            FROM knowledge_documents AS d
            WHERE c.document_id = d.id AND c.organization_id = d.organization_id
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE knowledge_chunks AS c
            SET search_vector = to_tsvector('simple', d.title || ' ' || c.content)
            FROM knowledge_documents AS d
            WHERE c.document_id = d.id AND c.organization_id = d.organization_id
            """
        )
    )
    op.drop_index("ix_knowledge_chunks_org_embedding", table_name="knowledge_chunks")
