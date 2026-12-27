"""decisions + decision_evidences + decision_options

Revision ID: 20260821_02
Revises: 20260821_01
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260821_02"
down_revision = "20260821_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── decisions ──
    op.create_table(
        "decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # 内容
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("context", sa.Text, nullable=True),
        # 关联
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("related_persons", postgresql.JSON, nullable=True),
        sa.Column("related_goals", postgresql.JSON, nullable=True),
        # 时间
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        # 状态
        sa.Column("status", sa.String(20), server_default="open"),
        # 决定
        sa.Column("decision", sa.Text, nullable=True),
        sa.Column("decision_maker", sa.String(255), nullable=True),
        sa.Column("assumptions", postgresql.JSON, nullable=True),
        # 复盘
        sa.Column("retrospect_date", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrospect_result", sa.Text, nullable=True),
        sa.Column("actual_outcome", sa.Text, nullable=True),
        sa.Column("lessons_learned", sa.Text, nullable=True),
        # 时间戳
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        # 约束
        sa.CheckConstraint(
            "status IN ('open','decided','retrospected','archived')",
            name="ck_decisions_status",
        ),
    )
    op.create_index("ix_decisions_org_status", "decisions", ["organization_id", "status"])
    op.create_index("ix_decisions_org_created", "decisions", ["organization_id", "created_at"])

    # ── decision_evidences ──
    op.create_table(
        "decision_evidences",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "decision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # 内容
        sa.Column("evidence_type", sa.String(20), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("source_quote", sa.Text, nullable=True),
        # 来源
        sa.Column(
            "memory_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("memories.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("confidence", sa.Float, server_default="1.0"),
        # 时间戳
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        # 约束
        sa.CheckConstraint(
            "evidence_type IN ('support','against','neutral')",
            name="ck_decision_evidences_type",
        ),
    )
    op.create_index("ix_decision_evidences_decision", "decision_evidences", ["decision_id"])

    # ── decision_options ──
    op.create_table(
        "decision_options",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "decision_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # 内容
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        # 评估
        sa.Column("pros", postgresql.JSON, nullable=True),
        sa.Column("cons", postgresql.JSON, nullable=True),
        sa.Column("cost_estimate", sa.Text, nullable=True),
        sa.Column("risk_level", sa.String(20), nullable=True),
        sa.Column("reversibility", sa.String(20), nullable=True),
        # 选择
        sa.Column("is_selected", sa.Boolean, server_default="false"),
        sa.Column("selection_reason", sa.Text, nullable=True),
        # 时间戳
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_decision_options_decision", "decision_options", ["decision_id"])


def downgrade() -> None:
    op.drop_table("decision_options")
    op.drop_table("decision_evidences")
    op.drop_table("decisions")
