"""daily_actions + daily_briefings

Revision ID: 20260821_01
Revises: 20260819_01
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260821_01"
down_revision = "20260819_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── daily_actions ──
    op.create_table(
        "daily_actions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # 内容
        sa.Column("action_type", sa.String(30), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        # 关联
        sa.Column(
            "memory_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("memories.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("related_person", sa.String(255), nullable=True),
        # 评分
        sa.Column("urgency_score", sa.Float, nullable=False),
        sa.Column("importance_score", sa.Float, nullable=False),
        sa.Column("risk_score", sa.Float, server_default="0.0"),
        sa.Column("final_score", sa.Float, nullable=False),
        # 时间
        sa.Column("action_date", sa.Date, nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        # 用户反馈
        sa.Column("status", sa.String(20), server_default="pending"),
        sa.Column("user_feedback", sa.Text, nullable=True),
        sa.Column("postponed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        # 证据
        sa.Column("evidence_quotes", postgresql.JSON, nullable=True),
        sa.Column("evidence_documents", postgresql.JSON, nullable=True),
        # 时间戳
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        # 约束
        sa.CheckConstraint(
            "action_type IN ('deadline','risk','decision','opportunity','stale_project','waiting_reply','goal_deviation')",
            name="ck_daily_actions_action_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending','accepted','postponed','dismissed','completed')",
            name="ck_daily_actions_status",
        ),
    )

    op.create_index(
        "ix_daily_actions_org_user_date",
        "daily_actions",
        ["organization_id", "user_id", "action_date"],
    )
    op.create_index(
        "ix_daily_actions_score",
        "daily_actions",
        ["action_date", "final_score"],
    )

    # ── daily_briefings ──
    op.create_table(
        "daily_briefings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("briefing_date", sa.Date, nullable=False),
        # 内容
        sa.Column("summary", sa.Text, nullable=True),
        sa.Column("top_actions", postgresql.JSON, nullable=True),
        sa.Column("stats", postgresql.JSON, nullable=True),
        # 交互
        sa.Column("viewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("feedback", sa.Text, nullable=True),
        # 时间戳
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
    )

    op.create_index(
        "ix_daily_briefings_org_user_date",
        "daily_briefings",
        ["organization_id", "user_id", "briefing_date"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_table("daily_briefings")
    op.drop_table("daily_actions")
