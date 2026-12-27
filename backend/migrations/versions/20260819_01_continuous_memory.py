"""add continuous memory tables

Revision ID: 20260819_01
Revises: 20260814_01
"""

from alembic import op
import sqlalchemy as sa

revision = "20260819_01"
down_revision = "20260814_01"
branch_labels = None
depends_on = None


def upgrade():
    # ── memories 表 ──
    op.create_table(
        "memories",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "organization_id",
            sa.UUID(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            sa.UUID(),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        # 记忆核心字段
        sa.Column("memory_type", sa.String(30), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_quote", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default="candidate",
        ),
        # 时间维度
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        # 关联实体
        sa.Column("related_person", sa.String(255), nullable=True),
        sa.Column("related_organization", sa.String(255), nullable=True),
        sa.Column("related_project", sa.String(255), nullable=True),
        sa.Column("related_goal", sa.String(255), nullable=True),
        # 人工确认
        sa.Column(
            "confirmed_by",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        # 扩展
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=True),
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
            "memory_type IN ('person','organization','project','event','fact','promise','decision','risk','opportunity','action')",
            name="ck_memories_memory_type",
        ),
        sa.CheckConstraint(
            "status IN ('candidate','confirmed','expired','revoked','superseded')",
            name="ck_memories_status",
        ),
    )
    op.create_index("ix_memories_org_type", "memories", ["organization_id", "memory_type"])
    op.create_index("ix_memories_org_status", "memories", ["organization_id", "status"])
    op.create_index("ix_memories_document", "memories", ["document_id"])
    op.create_index("ix_memories_deadline", "memories", ["deadline"])

    # ── memory_relations 表 ──
    op.create_table(
        "memory_relations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "source_memory_id",
            sa.UUID(),
            sa.ForeignKey("memories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_memory_id",
            sa.UUID(),
            sa.ForeignKey("memories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("relation_type", sa.String(30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        # 约束
        sa.CheckConstraint(
            "relation_type IN ('supports','contradicts','depends_on','caused_by','related_to','part_of','supersedes')",
            name="ck_memory_relations_relation_type",
        ),
    )
    op.create_index(
        "ix_memory_relations_source",
        "memory_relations",
        ["source_memory_id", "relation_type"],
    )
    op.create_index(
        "ix_memory_relations_target",
        "memory_relations",
        ["target_memory_id", "relation_type"],
    )
    op.create_index(
        "ix_memory_relations_pair",
        "memory_relations",
        ["source_memory_id", "target_memory_id"],
        unique=True,
    )


def downgrade():
    op.drop_table("memory_relations")
    op.drop_table("memories")
