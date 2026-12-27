"""email_sources + email_messages + calendar_sources + calendar_events

Revision ID: 20260821_04
Revises: 20260821_03
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = "20260821_04"
down_revision = "20260821_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── email_sources ──
    op.create_table(
        "email_sources",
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
        sa.Column("email_address", sa.String(255), nullable=False),
        sa.Column("imap_host", sa.String(255), nullable=False),
        sa.Column("imap_port", sa.Integer, server_default="993"),
        sa.Column("imap_ssl", sa.Boolean, server_default="true"),
        sa.Column("imap_credential", sa.Text, nullable=True),
        sa.Column("smtp_host", sa.String(255), nullable=True),
        sa.Column("smtp_port", sa.Integer, server_default="587"),
        sa.Column("smtp_ssl", sa.Boolean, server_default="true"),
        sa.Column("smtp_credential", sa.Text, nullable=True),
        sa.Column("sync_folders", postgresql.JSON, server_default='["INBOX"]'),
        sa.Column("sync_enabled", sa.Boolean, server_default="true"),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_cursor", sa.String(500), nullable=True),
        sa.Column("status", sa.String(20), server_default="connected"),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_email_sources_org", "email_sources", ["organization_id"])

    # ── email_messages ──
    op.create_table(
        "email_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "email_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("email_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("documents.id"),
            nullable=True,
        ),
        sa.Column("message_id", sa.String(500), nullable=False),
        sa.Column("subject", sa.String(1000), nullable=True),
        sa.Column("from_address", sa.String(500), nullable=True),
        sa.Column("to_addresses", postgresql.JSON, nullable=True),
        sa.Column("cc_addresses", postgresql.JSON, nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("thread_id", sa.String(500), nullable=True),
        sa.Column("in_reply_to", sa.String(500), nullable=True),
        sa.Column("ai_category", sa.String(30), nullable=True),
        sa.Column("ai_summary", sa.Text, nullable=True),
        sa.Column("related_persons", postgresql.JSON, nullable=True),
        sa.Column("related_project", sa.String(255), nullable=True),
        sa.Column("has_attachments", sa.Boolean, server_default="false"),
        sa.Column("attachment_count", sa.Integer, server_default="0"),
        sa.Column("folder", sa.String(100), server_default="INBOX"),
        sa.Column("status", sa.String(20), server_default="synced"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_email_messages_source", "email_messages", ["email_source_id"])
    op.create_index("ix_email_messages_message_id", "email_messages", ["message_id"])
    op.create_index("ix_email_messages_thread", "email_messages", ["thread_id"])
    op.create_index("ix_email_messages_folder", "email_messages", ["folder"])

    # ── calendar_sources ──
    op.create_table(
        "calendar_sources",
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
        sa.Column("source_type", sa.String(30), nullable=False),
        sa.Column("caldav_url", sa.String(1000), nullable=True),
        sa.Column("caldav_credential", sa.Text, nullable=True),
        sa.Column("oauth_provider", sa.String(50), nullable=True),
        sa.Column("oauth_token", sa.Text, nullable=True),
        sa.Column("oauth_refresh_token", sa.Text, nullable=True),
        sa.Column("oauth_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_enabled", sa.Boolean, server_default="true"),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(20), server_default="connected"),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_calendar_sources_org", "calendar_sources", ["organization_id"])

    # ── calendar_events ──
    op.create_table(
        "calendar_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "calendar_source_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("calendar_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(500), nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("start_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("all_day", sa.Boolean, server_default="false"),
        sa.Column("location", sa.String(500), nullable=True),
        sa.Column("attendees", postgresql.JSON, nullable=True),
        sa.Column("related_project", sa.String(255), nullable=True),
        sa.Column("related_persons", postgresql.JSON, nullable=True),
        sa.Column("ai_summary", sa.Text, nullable=True),
        sa.Column("pre_meeting_docs", postgresql.JSON, nullable=True),
        sa.Column("status", sa.String(20), server_default="confirmed"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_calendar_events_source", "calendar_events", ["calendar_source_id"])
    op.create_index("ix_calendar_events_external_id", "calendar_events", ["external_id"])
    op.create_index("ix_calendar_events_time", "calendar_events", ["start_time", "end_time"])


def downgrade() -> None:
    op.drop_table("calendar_events")
    op.drop_table("calendar_sources")
    op.drop_table("email_messages")
    op.drop_table("email_sources")
