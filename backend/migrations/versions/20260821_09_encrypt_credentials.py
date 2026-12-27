"""encrypt credential columns for email/calendar/chat sources

Revision ID: 20260821_09
Revises: 20260821_08
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa


revision = "20260821_09"
down_revision = "20260821_08"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # email_sources: imap_credential, smtp_credential
    op.alter_column("email_sources", "imap_credential", type_=sa.String(1200), nullable=True)
    op.alter_column("email_sources", "smtp_credential", type_=sa.String(1200), nullable=True)

    # calendar_sources: caldav_credential, oauth_token, oauth_refresh_token
    op.alter_column("calendar_sources", "caldav_credential", type_=sa.String(1200), nullable=True)
    op.alter_column("calendar_sources", "oauth_token", type_=sa.String(1200), nullable=True)
    op.alter_column("calendar_sources", "oauth_refresh_token", type_=sa.String(1200), nullable=True)

    # chat_sources: webhook_url, api_token
    op.alter_column("chat_sources", "webhook_url", type_=sa.String(1200), nullable=True)
    op.alter_column("chat_sources", "api_token", type_=sa.String(1200), nullable=True)


def downgrade() -> None:
    op.alter_column("chat_sources", "api_token", type_=sa.Text(), nullable=True)
    op.alter_column("chat_sources", "webhook_url", type_=sa.Text(), nullable=True)
    op.alter_column("calendar_sources", "oauth_refresh_token", type_=sa.Text(), nullable=True)
    op.alter_column("calendar_sources", "oauth_token", type_=sa.Text(), nullable=True)
    op.alter_column("calendar_sources", "caldav_credential", type_=sa.Text(), nullable=True)
    op.alter_column("email_sources", "smtp_credential", type_=sa.Text(), nullable=True)
    op.alter_column("email_sources", "imap_credential", type_=sa.Text(), nullable=True)
