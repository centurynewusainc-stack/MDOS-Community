"""create timeline_events table

Revision ID: 20260822_01
Revises: 20260821_08
Create Date: 2026-08-22
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSON

revision = "20260822_01"
down_revision = "20260821_09"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "timeline_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), nullable=False, index=True),
        sa.Column("source_type", sa.String(30), nullable=False),
        sa.Column("source_id", UUID(as_uuid=True), nullable=True),
        sa.Column("source_title", sa.String(500), nullable=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_type", sa.String(50), nullable=True),
        sa.Column("entity_key", sa.String(255), nullable=True),
        sa.Column("entity_type", sa.String(50), nullable=True),
        sa.Column("related_persons", JSON, nullable=True),
        sa.Column("related_projects", JSON, nullable=True),
        sa.Column("ai_category", sa.String(30), nullable=True),
        sa.Column("ai_importance", sa.Float, server_default="0.5"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_timeline_events_entity", "timeline_events", ["entity_key", "entity_type"])
    op.create_index("ix_timeline_events_time", "timeline_events", ["event_time"])
    op.create_index("ix_timeline_events_source", "timeline_events", ["source_type", "source_id"])


def downgrade() -> None:
    op.drop_table("timeline_events")
