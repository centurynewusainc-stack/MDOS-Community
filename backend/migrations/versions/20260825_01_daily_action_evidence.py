"""add evidence-backed Stage C daily actions

Revision ID: 20260825_01
Revises: 20260824_01
Create Date: 2026-08-25
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "20260825_01"
down_revision = "20260824_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("daily_actions", sa.Column("source_key", sa.String(64), nullable=True))
    op.add_column("daily_actions", sa.Column("score_explanation", JSONB(), nullable=True))
    op.add_column("daily_actions", sa.Column("uncertainty_reason", sa.Text(), nullable=True))
    op.add_column("daily_actions", sa.Column("user_title", sa.String(500), nullable=True))
    op.add_column("daily_actions", sa.Column("user_description", sa.Text(), nullable=True))
    op.add_column(
        "daily_actions",
        sa.Column("user_deadline", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "daily_actions",
        sa.Column(
            "edited_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "daily_actions",
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "daily_actions", sa.Column("feedback_category", sa.String(30), nullable=True)
    )
    op.create_check_constraint(
        "ck_daily_actions_feedback_category",
        "daily_actions",
        "feedback_category IS NULL OR feedback_category IN "
        "('not_relevant', 'wrong_priority', 'already_handled', 'other')",
    )
    op.create_index(
        "uq_daily_actions_org_user_date_source_key",
        "daily_actions",
        ["organization_id", "user_id", "action_date", "source_key"],
        unique=True,
        postgresql_where=sa.text("source_key IS NOT NULL"),
    )

    op.create_unique_constraint(
        "uq_memory_evidence_id_memory_id",
        "memory_evidence",
        ["id", "memory_id"],
    )
    op.create_table(
        "daily_action_evidence",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "action_id",
            UUID(as_uuid=True),
            sa.ForeignKey("daily_actions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "memory_evidence_id",
            UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "memory_id",
            UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["memory_evidence_id", "memory_id"],
            ["memory_evidence.id", "memory_evidence.memory_id"],
            name="fk_daily_action_evidence_memory_pair",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "uq_daily_action_evidence_source",
        "daily_action_evidence",
        ["action_id", "memory_evidence_id"],
        unique=True,
    )
    op.create_index(
        "ix_daily_action_evidence_action",
        "daily_action_evidence",
        ["action_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    has_stage_c_data = bind.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM daily_action_evidence LIMIT 1) OR EXISTS ("
            "SELECT 1 FROM daily_actions WHERE source_key IS NOT NULL "
            "OR score_explanation IS NOT NULL OR uncertainty_reason IS NOT NULL "
            "OR user_title IS NOT NULL OR user_description IS NOT NULL "
            "OR user_deadline IS NOT NULL OR edited_by IS NOT NULL OR edited_at IS NOT NULL "
            "OR feedback_category IS NOT NULL LIMIT 1)"
        )
    ).scalar()
    if has_stage_c_data:
        raise RuntimeError("cannot downgrade Stage C daily actions while extension data exists")

    op.drop_table("daily_action_evidence")
    op.drop_constraint(
        "uq_memory_evidence_id_memory_id", "memory_evidence", type_="unique"
    )
    op.drop_index("uq_daily_actions_org_user_date_source_key", table_name="daily_actions")
    op.drop_constraint(
        "ck_daily_actions_feedback_category", "daily_actions", type_="check"
    )
    op.drop_column("daily_actions", "feedback_category")
    op.drop_column("daily_actions", "edited_at")
    op.drop_column("daily_actions", "edited_by")
    op.drop_column("daily_actions", "user_deadline")
    op.drop_column("daily_actions", "user_description")
    op.drop_column("daily_actions", "user_title")
    op.drop_column("daily_actions", "uncertainty_reason")
    op.drop_column("daily_actions", "score_explanation")
    op.drop_column("daily_actions", "source_key")
