"""reflections + experiences + judgment_patterns

Revision ID: 20260821_07
Revises: 20260821_06
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_07"
down_revision = "20260821_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── reflections ──
    op.create_table(
        "reflections",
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
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("reflection_type", sa.String(30), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("related_projects", postgresql.JSON, nullable=True),
        sa.Column("related_decisions", postgresql.JSON, nullable=True),
        sa.Column("ai_insights", sa.Text, nullable=True),
        sa.Column("ai_patterns", postgresql.JSON, nullable=True),
        sa.Column("ai_suggestions", postgresql.JSON, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_reflections_org", "reflections", ["organization_id"])
    op.create_index("ix_reflections_user", "reflections", ["user_id"])
    op.create_index("ix_reflections_type", "reflections", ["reflection_type"])

    # ── experiences ──
    op.create_table(
        "experiences",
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
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("experience_type", sa.String(30), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("source_type", sa.String(30), nullable=True),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("confidence", sa.Float(), server_default="0.5"),
        sa.Column("times_applied", sa.Integer(), server_default="0"),
        sa.Column("success_rate", sa.Float(), nullable=True),
        sa.Column("status", sa.String(20), server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_experiences_org", "experiences", ["organization_id"])
    op.create_index("ix_experiences_user", "experiences", ["user_id"])
    op.create_index("ix_experiences_type", "experiences", ["experience_type"])

    # ── judgment_patterns ──
    op.create_table(
        "judgment_patterns",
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
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("pattern_name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("occurrences", postgresql.JSON, nullable=True),
        sa.Column("frequency", sa.Integer(), server_default="1"),
        sa.Column("bias_type", sa.String(50), nullable=True),
        sa.Column("impact_level", sa.String(20), server_default="medium"),
        sa.Column("mitigation_suggestion", sa.Text, nullable=True),
        sa.Column("status", sa.String(20), server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_judgment_patterns_org", "judgment_patterns", ["organization_id"])
    op.create_index("ix_judgment_patterns_user", "judgment_patterns", ["user_id"])


def downgrade() -> None:
    op.drop_table("judgment_patterns")
    op.drop_table("experiences")
    op.drop_table("reflections")
