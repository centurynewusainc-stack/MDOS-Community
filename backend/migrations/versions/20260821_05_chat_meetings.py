"""chat_sources + chat_messages + meeting_notes

Revision ID: 20260821_05
Revises: 20260821_04
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_05"
down_revision = "20260821_04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── chat_sources ──
    op.create_table(
        "chat_sources",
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
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("platform", sa.String(30), nullable=False),
        sa.Column("webhook_url", sa.Text, nullable=True),
        sa.Column("api_token", sa.Text, nullable=True),
        sa.Column("sync_enabled", sa.Boolean, server_default="true"),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), server_default="connected"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_chat_sources_org", "chat_sources", ["organization_id"])

    # ── chat_messages ──
    op.create_table(
        "chat_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "chat_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("chat_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id"),
            nullable=True,
        ),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.Column("channel", sa.String(255), nullable=True),
        sa.Column("thread_id", sa.String(500), nullable=True),
        sa.Column("sender_name", sa.String(255), nullable=True),
        sa.Column("sender_email", sa.String(255), nullable=True),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ai_category", sa.String(30), nullable=True),
        sa.Column("ai_summary", sa.Text, nullable=True),
        sa.Column("related_persons", postgresql.JSON, nullable=True),
        sa.Column("related_project", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), server_default="synced"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_chat_messages_source", "chat_messages", ["chat_source_id"])
    op.create_index("ix_chat_messages_external_id", "chat_messages", ["external_id"])
    op.create_index("ix_chat_messages_thread", "chat_messages", ["thread_id"])
    op.create_index("ix_chat_messages_sent_at", "chat_messages", ["sent_at"])

    # ── meeting_notes ──
    op.create_table(
        "meeting_notes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "calendar_event_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("calendar_events.id"),
            nullable=True,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id"),
            nullable=True,
        ),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("meeting_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_minutes", sa.Integer, nullable=True),
        sa.Column("attendees", postgresql.JSON, nullable=True),
        sa.Column("agenda", postgresql.JSON, nullable=True),
        sa.Column("ai_summary", sa.Text, nullable=True),
        sa.Column("ai_action_items", postgresql.JSON, nullable=True),
        sa.Column("ai_decisions", postgresql.JSON, nullable=True),
        sa.Column("ai_promises", postgresql.JSON, nullable=True),
        sa.Column("status", sa.String(20), server_default="draft"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_meeting_notes_org", "meeting_notes", ["organization_id"])
    op.create_index("ix_meeting_notes_date", "meeting_notes", ["meeting_date"])


def downgrade() -> None:
    op.drop_table("meeting_notes")
    op.drop_table("chat_messages")
    op.drop_table("chat_sources")
