"""bind continuity candidates and items to immutable evidence identity

Revision ID: 20260827_04
Revises: 20260827_03
Create Date: 2026-08-27
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260827_04"
down_revision = "20260827_03"
branch_labels = None
depends_on = None


def _identity_state_would_be_lost() -> bool:
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM continuity_threads "
                "WHERE canonical_key IS NOT NULL UNION ALL "
                "SELECT 1 FROM continuity_thread_items WHERE "
                "document_version IS NOT NULL OR document_content_hash IS NOT NULL "
                "OR index_generation IS NOT NULL)"
            )
        )
        .scalar()
    )


def upgrade() -> None:
    op.add_column(
        "continuity_threads", sa.Column("canonical_key", sa.String(64), nullable=True)
    )
    op.create_index(
        "uq_continuity_threads_candidate_identity",
        "continuity_threads",
        ["organization_id", "canonical_key"],
        unique=True,
        postgresql_where=sa.text("canonical_key IS NOT NULL"),
    )
    op.add_column(
        "continuity_thread_items",
        sa.Column("document_version", sa.Integer(), nullable=True),
    )
    op.add_column(
        "continuity_thread_items",
        sa.Column("document_content_hash", sa.String(64), nullable=True),
    )
    op.add_column(
        "continuity_thread_items",
        sa.Column(
            "index_generation", postgresql.UUID(as_uuid=True), nullable=True
        ),
    )


def downgrade() -> None:
    if _identity_state_would_be_lost():
        raise RuntimeError(
            "cannot downgrade Stage E while continuity evidence identity exists"
        )
    op.drop_column("continuity_thread_items", "index_generation")
    op.drop_column("continuity_thread_items", "document_content_hash")
    op.drop_column("continuity_thread_items", "document_version")
    op.drop_index(
        "uq_continuity_threads_candidate_identity",
        table_name="continuity_threads",
    )
    op.drop_column("continuity_threads", "canonical_key")
