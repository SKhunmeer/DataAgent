"""Tenant-owned RAG source documents and versioned parent-child chunks."""

import uuid
from datetime import datetime
from typing import Any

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
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, TimestampMixin, UUIDPkMixin


class KnowledgeDocument(UUIDPkMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "knowledge_documents"

    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_reference: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="ready", server_default="ready"
    )
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_hash: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default="{}"
    )
    access_roles: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_error_category: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("organization_id", "source_reference", name="uq_knowledge_org_source"),
        CheckConstraint("version >= 1", name="knowledge_document_version_positive"),
        CheckConstraint("status IN ('ready','failed')", name="knowledge_document_status_allowed"),
        Index("ix_knowledge_documents_org_status", "organization_id", "status"),
        Index("ix_knowledge_documents_org_type", "organization_id", "source_type"),
    )


class KnowledgeChunk(UUIDPkMixin, TenantMixin, CreatedAtMixin, Base):
    __tablename__ = "knowledge_chunks"

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False
    )
    document_version: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("knowledge_chunks.id", ondelete="CASCADE"), nullable=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    is_parent: Mapped[bool] = mapped_column(nullable=False, default=False, server_default="false")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    section_path: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    location: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_kind: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict, server_default="{}"
    )
    embedding: Mapped[list[float] | None] = mapped_column(JSONB, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    search_vector: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)

    __table_args__ = (
        UniqueConstraint("document_id", "document_version", "sequence"),
        CheckConstraint("document_version >= 1", name="knowledge_chunk_version_positive"),
        CheckConstraint("sequence >= 0", name="knowledge_chunk_sequence_nonnegative"),
        Index("ix_knowledge_chunks_org_document", "organization_id", "document_id"),
        Index("ix_knowledge_chunks_document_parent", "document_id", "parent_id"),
        Index("ix_knowledge_chunks_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_knowledge_chunks_org_embedding",
            "organization_id",
            "is_parent",
            "embedding_model",
            "embedding_dimensions",
            "id",
        ),
    )
