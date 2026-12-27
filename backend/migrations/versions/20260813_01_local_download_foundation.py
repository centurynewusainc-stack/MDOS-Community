"""add local download foundation"""

revision = "20260813_01"
down_revision = "20260808_06"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column("data_sources", sa.Column("device_id", sa.String(length=255), nullable=True))
    op.add_column(
        "data_sources",
        sa.Column("sync_mode", sa.String(length=32), server_default="local_only", nullable=False),
    )
    op.add_column(
        "data_sources",
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "data_sources",
        sa.Column("ai_content_policy", sa.String(length=20), server_default="inherit", nullable=False),
    )
    op.create_index("ix_data_sources_device_id", "data_sources", ["device_id"])
    op.create_check_constraint(
        "ck_data_sources_ai_content_policy",
        "data_sources",
        "ai_content_policy IN ('inherit', 'allow_cloud', 'local_only')",
    )

    op.add_column(
        "source_files",
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_source_files_missing_since", "source_files", ["missing_since"])

    op.add_column("ingestion_jobs", sa.Column("retry_of_id", sa.UUID(), nullable=True))
    op.add_column("ingestion_jobs", sa.Column("root_job_id", sa.UUID(), nullable=True))
    op.add_column(
        "ingestion_jobs",
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column(
        "ingestion_jobs",
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_ingestion_jobs_retry_of_id",
        "ingestion_jobs",
        "ingestion_jobs",
        ["retry_of_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ingestion_jobs_root_job_id",
        "ingestion_jobs",
        "ingestion_jobs",
        ["root_job_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_ingestion_jobs_retry_of_id", "ingestion_jobs", ["retry_of_id"])
    op.create_index("ix_ingestion_jobs_root_job_id", "ingestion_jobs", ["root_job_id"])
    op.create_unique_constraint(
        "uq_ingestion_jobs_root_attempt",
        "ingestion_jobs",
        ["root_job_id", "attempt"],
    )

    op.add_column(
        "documents",
        sa.Column("visibility", sa.String(length=32), server_default="organization", nullable=False),
    )
    op.add_column(
        "documents",
        sa.Column("allowed_user_ids", sa.JSON(), server_default=sa.text("'[]'::json"), nullable=False),
    )
    op.add_column("documents", sa.Column("project_id", sa.UUID(), nullable=True))
    op.add_column("documents", sa.Column("department", sa.String(length=100), nullable=True))
    op.add_column(
        "documents",
        sa.Column("ai_content_policy", sa.String(length=20), server_default="inherit", nullable=False),
    )
    op.create_foreign_key(
        "fk_documents_project_id",
        "documents",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_documents_project_id", "documents", ["project_id"])
    op.create_check_constraint(
        "ck_documents_ai_content_policy",
        "documents",
        "ai_content_policy IN ('inherit', 'allow_cloud', 'local_only')",
    )

    op.add_column(
        "folders",
        sa.Column("ai_content_policy", sa.String(length=20), server_default="inherit", nullable=False),
    )
    op.create_check_constraint(
        "ck_folders_ai_content_policy",
        "folders",
        "ai_content_policy IN ('inherit', 'allow_cloud', 'local_only')",
    )

    op.add_column(
        "organization_settings",
        sa.Column("ai_mode", sa.String(length=20), server_default="disabled", nullable=False),
    )
    op.add_column(
        "organization_settings",
        sa.Column("local_ai_base_url", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "organization_settings",
        sa.Column("local_ai_model", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "organization_settings",
        sa.Column("local_ai_api_key", sa.String(length=1200), nullable=True),
    )


def downgrade():
    op.drop_column("organization_settings", "local_ai_api_key")
    op.drop_column("organization_settings", "local_ai_model")
    op.drop_column("organization_settings", "local_ai_base_url")
    op.drop_column("organization_settings", "ai_mode")

    op.drop_constraint("ck_folders_ai_content_policy", "folders", type_="check")
    op.drop_column("folders", "ai_content_policy")

    op.drop_constraint("ck_documents_ai_content_policy", "documents", type_="check")
    op.drop_index("ix_documents_project_id", table_name="documents")
    op.drop_constraint("fk_documents_project_id", "documents", type_="foreignkey")
    op.drop_column("documents", "ai_content_policy")
    op.drop_column("documents", "department")
    op.drop_column("documents", "project_id")
    op.drop_column("documents", "allowed_user_ids")
    op.drop_column("documents", "visibility")

    op.drop_constraint("uq_ingestion_jobs_root_attempt", "ingestion_jobs", type_="unique")
    op.drop_index("ix_ingestion_jobs_root_job_id", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_retry_of_id", table_name="ingestion_jobs")
    op.drop_constraint("fk_ingestion_jobs_root_job_id", "ingestion_jobs", type_="foreignkey")
    op.drop_constraint("fk_ingestion_jobs_retry_of_id", "ingestion_jobs", type_="foreignkey")
    op.drop_column("ingestion_jobs", "last_success_at")
    op.drop_column("ingestion_jobs", "attempt")
    op.drop_column("ingestion_jobs", "root_job_id")
    op.drop_column("ingestion_jobs", "retry_of_id")

    op.drop_index("ix_source_files_missing_since", table_name="source_files")
    op.drop_column("source_files", "missing_since")

    op.drop_constraint("ck_data_sources_ai_content_policy", "data_sources", type_="check")
    op.drop_index("ix_data_sources_device_id", table_name="data_sources")
    op.drop_column("data_sources", "ai_content_policy")
    op.drop_column("data_sources", "last_heartbeat_at")
    op.drop_column("data_sources", "sync_mode")
    op.drop_column("data_sources", "device_id")
