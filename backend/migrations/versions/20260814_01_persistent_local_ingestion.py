"""make local ingestion leases and parse attempts durable"""

from alembic import op
import sqlalchemy as sa

revision = "20260814_01"
down_revision = "20260813_01"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("active_index_generation", sa.UUID(), nullable=True))
    op.add_column("document_chunks", sa.Column("index_generation", sa.UUID(), nullable=True))
    op.add_column("source_files", sa.Column("local_device", sa.BigInteger(), nullable=True))
    op.add_column("source_files", sa.Column("local_inode", sa.BigInteger(), nullable=True))
    op.add_column("source_files", sa.Column("historical_path", sa.String(length=2000), nullable=True))
    op.create_index("ix_source_files_local_identity", "source_files", ["source_id", "local_device", "local_inode"])
    op.add_column("ingestion_jobs", sa.Column("lease_owner", sa.String(length=255), nullable=True))
    op.add_column("ingestion_jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_ingestion_jobs_lease_owner", "ingestion_jobs", ["lease_owner"])
    op.create_index("ix_ingestion_jobs_lease_expires_at", "ingestion_jobs", ["lease_expires_at"])
    op.add_column("parse_artifacts", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.add_column("parse_artifacts", sa.Column("error", sa.JSON(), nullable=True))
    op.alter_column("parse_artifacts", "document_id", existing_type=sa.UUID(), nullable=True)


def downgrade():
    bind = op.get_bind()
    # Dropping either generation fence would make invisible staged Qdrant rows
    # readable by the old code. Refuse before the first DDL statement.
    generation_exists = bind.execute(sa.text("""
        SELECT EXISTS (
            SELECT 1 FROM documents WHERE active_index_generation IS NOT NULL
        ) OR EXISTS (
            SELECT 1 FROM document_chunks WHERE index_generation IS NOT NULL
        )
    """)).scalar()
    if generation_exists:
        raise RuntimeError(
            "cannot downgrade 20260814_01 while an active index generation exists; "
            "remove generation-aware SQL and Qdrant index state through an audited recovery first"
        )
    # Failed parse attempts intentionally have no Document. Refuse a lossy
    # rollback rather than deleting audit evidence just to restore NOT NULL.
    if bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM parse_artifacts WHERE document_id IS NULL)")).scalar():
        raise RuntimeError(
            "cannot downgrade 20260814_01 while parse_artifacts.document_id contains NULL failed-attempt audit rows"
        )
    op.alter_column("parse_artifacts", "document_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("parse_artifacts", "error")
    op.drop_column("parse_artifacts", "duration_ms")
    op.drop_index("ix_ingestion_jobs_lease_expires_at", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_lease_owner", table_name="ingestion_jobs")
    op.drop_column("ingestion_jobs", "lease_expires_at")
    op.drop_column("ingestion_jobs", "lease_owner")
    op.drop_index("ix_source_files_local_identity", table_name="source_files")
    op.drop_column("source_files", "historical_path")
    op.drop_column("source_files", "local_inode")
    op.drop_column("source_files", "local_device")
    op.drop_column("document_chunks", "index_generation")
    op.drop_column("documents", "active_index_generation")
