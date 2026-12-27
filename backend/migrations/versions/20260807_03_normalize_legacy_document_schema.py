"""normalize legacy document schema

This compatibility migration converges databases previously shaped by startup
DDL with the reconstructed baseline.  Downgrade intentionally keeps the safer
constraints instead of restoring nullable/orphan-prone legacy behavior.
"""

revision = "20260807_03"
down_revision = "20260807_02"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def _ensure_fk(table: str, columns: list[str], target: str, name: str, ondelete: str) -> None:
    inspector = sa.inspect(op.get_bind())
    existing = next(
        (item for item in inspector.get_foreign_keys(table) if item.get("constrained_columns") == columns),
        None,
    )
    if existing:
        actual_delete = str((existing.get("options") or {}).get("ondelete") or "").upper()
        if existing.get("referred_table") == target and actual_delete == ondelete.upper():
            return
        op.drop_constraint(existing["name"], table, type_="foreignkey")
    op.create_foreign_key(name, table, target, columns, ["id"], ondelete=ondelete)


def _has_index(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return any(item.get("name") == name for item in inspector.get_indexes(table))


def upgrade():
    op.execute("UPDATE document_versions SET title = '未命名版本' WHERE title IS NULL")
    op.execute("UPDATE document_versions SET file_size = 0 WHERE file_size IS NULL")
    op.execute("UPDATE document_versions SET created_at = now() WHERE created_at IS NULL")

    op.alter_column("document_versions", "title", existing_type=sa.String(500), nullable=False)
    op.alter_column("document_versions", "content", existing_type=sa.Text(), nullable=True)
    op.alter_column(
        "document_versions", "file_size", existing_type=sa.Integer(), nullable=False, server_default=None
    )
    op.alter_column(
        "document_versions",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )

    for table, column in (
        ("organization_settings", "ai_calls_used"),
        ("organization_settings", "smtp_port"),
        ("organization_settings", "smtp_tls"),
        ("organization_settings", "digest_enabled"),
        ("organization_settings", "digest_hour"),
        ("project_tasks", "order_index"),
    ):
        op.alter_column(table, column, server_default=None)

    if not _has_index("document_versions", "ix_document_versions_document_id"):
        op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
    if not _has_index("task_comments", "ix_task_comments_task_id"):
        op.create_index("ix_task_comments_task_id", "task_comments", ["task_id"])

    _ensure_fk("document_chunks", ["document_id"], "documents", "fk_document_chunks_document_compat", "CASCADE")
    _ensure_fk("document_versions", ["document_id"], "documents", "fk_document_versions_document_compat", "CASCADE")
    _ensure_fk("document_versions", ["created_by"], "users", "fk_document_versions_creator_compat", "SET NULL")


def downgrade():
    # Do not re-introduce nullable fields, missing foreign keys, or schema
    # drift.  This migration is an idempotent compatibility boundary.
    pass
