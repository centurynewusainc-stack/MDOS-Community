"""add immutable document evidence for continuous memory

Revision ID: 20260824_01
Revises: 20260822_01
Create Date: 2026-08-24
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "20260824_01"
down_revision = "20260822_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "memories",
        sa.Column("canonical_key", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "memories",
        sa.Column(
            "created_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "uq_memories_org_canonical_key",
        "memories",
        ["organization_id", "canonical_key"],
        unique=True,
        postgresql_where=sa.text("canonical_key IS NOT NULL"),
    )

    op.create_table(
        "memory_evidence",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "memory_id",
            UUID(as_uuid=True),
            sa.ForeignKey("memories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("document_content_hash", sa.String(length=64), nullable=False),
        sa.Column("index_generation", UUID(as_uuid=True), nullable=True),
        sa.Column("source_quote", sa.Text(), nullable=False),
        sa.Column("quote_start", sa.Integer(), nullable=False),
        sa.Column("quote_end", sa.Integer(), nullable=False),
        sa.Column("quote_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "length(source_quote) > 0",
            name="ck_memory_evidence_source_quote_nonempty",
        ),
        sa.CheckConstraint(
            "quote_start >= 0",
            name="ck_memory_evidence_quote_start_nonnegative",
        ),
        sa.CheckConstraint(
            "quote_end > quote_start",
            name="ck_memory_evidence_quote_span",
        ),
    )
    op.create_index("ix_memory_evidence_memory", "memory_evidence", ["memory_id"])
    op.create_index("ix_memory_evidence_document", "memory_evidence", ["document_id"])
    op.create_index(
        "uq_memory_evidence_source",
        "memory_evidence",
        ["memory_id", "document_id", "document_version", "quote_hash"],
        unique=True,
    )


def downgrade() -> None:
    bind = op.get_bind()
    has_stage_b_data = bind.execute(
        sa.text(
            "SELECT "
            "EXISTS (SELECT 1 FROM memory_evidence LIMIT 1) "
            "OR EXISTS ("
            "SELECT 1 FROM memories "
            "WHERE canonical_key IS NOT NULL OR created_by IS NOT NULL LIMIT 1"
            ")"
        )
    ).scalar()
    if has_stage_b_data:
        raise RuntimeError(
            "cannot downgrade continuous-memory evidence while Stage B data exists"
        )

    op.drop_table("memory_evidence")
    op.drop_index("uq_memories_org_canonical_key", table_name="memories")
    op.drop_column("memories", "created_by")
    op.drop_column("memories", "canonical_key")
