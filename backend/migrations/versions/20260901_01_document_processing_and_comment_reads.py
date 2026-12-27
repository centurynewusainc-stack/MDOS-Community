"""add document processing jobs and unique task comment read markers

Revision ID: 20260901_01
Revises: 20260828_04
Create Date: 2026-09-01
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "20260901_01"
down_revision = "20260828_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ingestion_jobs",
        sa.Column(
            "job_kind",
            sa.String(length=32),
            nullable=False,
            server_default="source_sync",
        ),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("document_id", UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_ingestion_jobs_document_id",
        "ingestion_jobs",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_ingestion_jobs_document_id",
        "ingestion_jobs",
        ["document_id"],
        unique=False,
    )

    # Historical duplicate rows carry the same read-marker identity. Preserve
    # the most recent timestamp and use UUID ordering as a deterministic tie
    # breaker before enforcing the one-marker contract.
    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT
                    id,
                    ROW_NUMBER() OVER (
                        PARTITION BY task_id, user_id
                        ORDER BY last_read_at DESC NULLS LAST, id DESC
                    ) AS row_number
                FROM task_comment_reads
            )
            DELETE FROM task_comment_reads AS marker
            USING ranked
            WHERE marker.id = ranked.id
              AND ranked.row_number > 1
            """
        )
    )
    op.create_unique_constraint(
        "uq_task_comment_reads_task_user",
        "task_comment_reads",
        ["task_id", "user_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_task_comment_reads_task_user",
        "task_comment_reads",
        type_="unique",
    )
    op.drop_index("ix_ingestion_jobs_document_id", table_name="ingestion_jobs")
    op.drop_constraint(
        "fk_ingestion_jobs_document_id",
        "ingestion_jobs",
        type_="foreignkey",
    )
    op.drop_column("ingestion_jobs", "document_id")
    op.drop_column("ingestion_jobs", "job_kind")
