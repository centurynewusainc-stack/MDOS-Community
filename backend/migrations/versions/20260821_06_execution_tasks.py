"""execution_tasks + execution_audit_logs

Revision ID: 20260821_06
Revises: 20260821_05
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_06"
down_revision = "20260821_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── execution_tasks ──
    op.create_table(
        "execution_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "daily_action_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("daily_actions.id"),
            nullable=True,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id"),
            nullable=True,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column(
            "assignee_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("priority", sa.String(10), server_default="P2"),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("draft_type", sa.String(30), nullable=True),
        sa.Column("draft_content", postgresql.JSON, nullable=True),
        sa.Column("draft_status", sa.String(20), nullable=True),
        sa.Column(
            "approved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.Column("status", sa.String(20), server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_execution_tasks_org", "execution_tasks", ["organization_id"])
    op.create_index("ix_execution_tasks_status", "execution_tasks", ["status"])
    op.create_index("ix_execution_tasks_daily_action", "execution_tasks", ["daily_action_id"])

    # ── execution_audit_logs ──
    op.create_table(
        "execution_audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "execution_task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("execution_tasks.id"),
            nullable=True,
        ),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("detail", sa.Text, nullable=True),
        sa.Column("snapshot", postgresql.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_execution_audit_task", "execution_audit_logs", ["execution_task_id"])
    op.create_index("ix_execution_audit_org", "execution_audit_logs", ["organization_id"])


def downgrade() -> None:
    op.drop_table("execution_audit_logs")
    op.drop_table("execution_tasks")
