"""add work secretary generation identity and action task draft link

Revision ID: 20260902_01
Revises: 20260901_01
Create Date: 2026-09-02
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "20260902_01"
down_revision = "20260901_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_tasks",
        sa.Column("provenance", sa.JSON(), nullable=True),
    )
    op.add_column(
        "daily_actions",
        sa.Column("task_draft_id", UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_daily_actions_task_draft_id",
        "daily_actions",
        "project_tasks",
        ["task_draft_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint(
        "uq_daily_actions_task_draft_id",
        "daily_actions",
        ["task_draft_id"],
    )

    op.create_table(
        "work_secretary_generations",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("dashboard_date", sa.Date(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "briefing_id",
            UUID(as_uuid=True),
            sa.ForeignKey("daily_briefings.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "uq_work_secretary_generation_fingerprint",
        "work_secretary_generations",
        ["organization_id", "user_id", "dashboard_date", "fingerprint"],
        unique=True,
    )
    op.create_index(
        "ix_work_secretary_generation_latest",
        "work_secretary_generations",
        ["organization_id", "user_id", "dashboard_date", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM work_secretary_generations LIMIT 1)
                   OR EXISTS (SELECT 1 FROM daily_actions WHERE task_draft_id IS NOT NULL LIMIT 1)
                   OR EXISTS (SELECT 1 FROM project_tasks WHERE provenance IS NOT NULL LIMIT 1)
                THEN
                    RAISE EXCEPTION 'refusing to discard work secretary generation or task provenance';
                END IF;
            END
            $$;
            """
        )
    )
    op.drop_index(
        "ix_work_secretary_generation_latest",
        table_name="work_secretary_generations",
    )
    op.drop_index(
        "uq_work_secretary_generation_fingerprint",
        table_name="work_secretary_generations",
    )
    op.drop_table("work_secretary_generations")
    op.drop_constraint(
        "uq_daily_actions_task_draft_id", "daily_actions", type_="unique"
    )
    op.drop_constraint(
        "fk_daily_actions_task_draft_id", "daily_actions", type_="foreignkey"
    )
    op.drop_column("daily_actions", "task_draft_id")
    op.drop_column("project_tasks", "provenance")
