"""parse artifacts and ingestion job telemetry"""

revision = "20260808_01"
down_revision = "20260807_05"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "ingestion_jobs",
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
    )
    op.add_column("ingestion_jobs", sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ingestion_jobs", sa.Column("duration_ms", sa.Integer(), nullable=True))

    op.create_table(
        "parse_artifacts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("source_file_id", sa.UUID(), nullable=True),
        sa.Column("ingestion_job_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="completed", nullable=False),
        sa.Column("parser_name", sa.String(length=80), nullable=False),
        sa.Column("parser_version", sa.String(length=40), nullable=False),
        sa.Column("source_extension", sa.String(length=20), nullable=False),
        sa.Column("source_mime_type", sa.String(length=120), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=True),
        sa.Column("quality_score", sa.Float(), server_default=sa.text("1.0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ingestion_job_id"], ["ingestion_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_file_id"], ["source_files.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_parse_artifacts_content_hash"), "parse_artifacts", ["content_hash"], unique=False)
    op.create_index(op.f("ix_parse_artifacts_document_id"), "parse_artifacts", ["document_id"], unique=False)
    op.create_index(op.f("ix_parse_artifacts_ingestion_job_id"), "parse_artifacts", ["ingestion_job_id"], unique=False)
    op.create_index(op.f("ix_parse_artifacts_organization_id"), "parse_artifacts", ["organization_id"], unique=False)
    op.create_index(op.f("ix_parse_artifacts_source_file_id"), "parse_artifacts", ["source_file_id"], unique=False)


def downgrade():
    op.drop_index(op.f("ix_parse_artifacts_source_file_id"), table_name="parse_artifacts")
    op.drop_index(op.f("ix_parse_artifacts_organization_id"), table_name="parse_artifacts")
    op.drop_index(op.f("ix_parse_artifacts_ingestion_job_id"), table_name="parse_artifacts")
    op.drop_index(op.f("ix_parse_artifacts_document_id"), table_name="parse_artifacts")
    op.drop_index(op.f("ix_parse_artifacts_content_hash"), table_name="parse_artifacts")
    op.drop_table("parse_artifacts")
    op.drop_column("ingestion_jobs", "duration_ms")
    op.drop_column("ingestion_jobs", "last_attempt_at")
    op.drop_column("ingestion_jobs", "max_attempts")
    op.drop_column("ingestion_jobs", "attempt_count")
