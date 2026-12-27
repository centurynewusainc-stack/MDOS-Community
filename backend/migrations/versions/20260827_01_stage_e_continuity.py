"""add Stage E continuity persistence without altering legacy credentials

Revision ID: 20260827_01
Revises: 20260826_01
Create Date: 2026-08-27
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "20260827_01"
down_revision = "20260826_01"
branch_labels = None
depends_on = None


def _stage_e_rows_would_be_lost() -> bool:
    """Return whether downgrade would discard records that have no legacy home.

    This intentionally queries only identifiers and account/source metadata.  It
    never selects encrypted credential, OAuth, or legacy password columns.
    """
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS ("
                "SELECT 1 FROM continuity_accounts "
                "UNION ALL SELECT 1 FROM continuity_oauth_states "
                "UNION ALL SELECT 1 FROM continuity_sync_checkpoints "
                "UNION ALL SELECT 1 FROM continuity_sync_jobs "
                "UNION ALL SELECT 1 FROM continuity_sync_job_items "
                "UNION ALL SELECT 1 FROM email_attachments "
                "UNION ALL SELECT 1 FROM email_thread_states "
                "UNION ALL SELECT 1 FROM continuity_threads "
                "UNION ALL SELECT 1 FROM continuity_thread_items "
                "UNION ALL SELECT 1 FROM email_sources WHERE "
                "continuity_account_id IS NOT NULL OR provider_kind <> 'legacy_imap' OR "
                "provider_collection_id IS NOT NULL OR initial_sync_since IS NOT NULL OR "
                "include_contacts <> '[]'::jsonb OR exclude_contacts <> '[]'::jsonb OR "
                "include_domains <> '[]'::jsonb OR exclude_domains <> '[]'::jsonb OR "
                "analysis_enabled IS TRUE OR auto_sync IS TRUE OR "
                "sync_interval_minutes <> 60 OR next_sync_at IS NOT NULL OR "
                "visibility <> 'private' OR allowed_user_ids <> '[]'::jsonb "
                "UNION ALL SELECT 1 FROM calendar_sources WHERE "
                "continuity_account_id IS NOT NULL OR provider_kind <> 'legacy_caldav' OR "
                "provider_collection_id IS NOT NULL OR initial_sync_since IS NOT NULL OR sync_until IS NOT NULL OR "
                "include_contacts <> '[]'::jsonb OR exclude_contacts <> '[]'::jsonb OR "
                "include_domains <> '[]'::jsonb OR exclude_domains <> '[]'::jsonb OR "
                "analysis_enabled IS TRUE OR auto_sync IS TRUE OR "
                "sync_interval_minutes <> 60 OR next_sync_at IS NOT NULL OR "
                "visibility <> 'private' OR allowed_user_ids <> '[]'::jsonb"
                ")"
            )
        )
        .scalar()
    )


def _add_source_columns(table_name: str, legacy_provider: str, *, calendar: bool) -> None:
    op.add_column(
        table_name,
        sa.Column("continuity_account_id", UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        table_name,
        sa.Column("provider_kind", sa.String(40), nullable=False, server_default=legacy_provider),
    )
    op.add_column(table_name, sa.Column("provider_collection_id", sa.String(500), nullable=True))
    op.add_column(table_name, sa.Column("initial_sync_since", sa.DateTime(timezone=True), nullable=True))
    if calendar:
        op.add_column(table_name, sa.Column("sync_until", sa.DateTime(timezone=True), nullable=True))
    for column in ("include_contacts", "exclude_contacts", "include_domains", "exclude_domains"):
        op.add_column(
            table_name,
            sa.Column(column, JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        )
    op.add_column(table_name, sa.Column("analysis_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column(table_name, sa.Column("auto_sync", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column(table_name, sa.Column("sync_interval_minutes", sa.Integer(), nullable=False, server_default="60"))
    op.add_column(table_name, sa.Column("next_sync_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(table_name, sa.Column("visibility", sa.String(20), nullable=False, server_default="private"))
    op.add_column(
        table_name,
        sa.Column("allowed_user_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.create_foreign_key(
        f"fk_{table_name}_continuity_account",
        table_name,
        "continuity_accounts",
        ["continuity_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        f"ck_{table_name}_sync_interval", table_name, "sync_interval_minutes >= 15"
    )


def _assert_no_duplicate_provider_collections(table_name: str) -> None:
    duplicates_exist = bool(
        op.get_bind()
        .execute(
            sa.text(
                f"SELECT EXISTS (SELECT 1 FROM {table_name} "
                "WHERE continuity_account_id IS NOT NULL "
                "AND provider_collection_id IS NOT NULL "
                "GROUP BY continuity_account_id, provider_collection_id "
                "HAVING COUNT(*) > 1)"
            )
        )
        .scalar()
    )
    if duplicates_exist:
        raise RuntimeError(
            "duplicate OAuth source rows exist in "
            f"{table_name}; resolve duplicates for continuity_account_id and "
            "provider_collection_id before retrying migration"
        )


def _create_source_collection_unique_index(table_name: str) -> None:
    op.create_index(
        f"uq_{table_name}_continuity_collection",
        table_name,
        ["continuity_account_id", "provider_collection_id"],
        unique=True,
        postgresql_where=sa.text(
            "continuity_account_id IS NOT NULL AND provider_collection_id IS NOT NULL"
        ),
    )


def upgrade() -> None:
    op.create_table(
        "continuity_accounts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("external_account_id", sa.String(500), nullable=False),
        sa.Column("primary_email", sa.String(500), nullable=True),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.Column("channels", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("granted_scopes", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("credential", sa.String(16000), nullable=True),
        sa.Column("credential_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("last_error_code", sa.String(80), nullable=True),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "provider", "external_account_id", "created_by", name="uq_continuity_accounts_owner_provider_account"),
        sa.CheckConstraint("status IN ('pending', 'connected', 'error', 'disconnected')", name="ck_continuity_accounts_status"),
    )
    op.create_index("ix_continuity_accounts_organization_id", "continuity_accounts", ["organization_id"])
    op.create_index("ix_continuity_accounts_created_by", "continuity_accounts", ["created_by"])

    op.create_table(
        "continuity_oauth_states",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("state", sa.String(1000), nullable=False),
        sa.Column("code_verifier", sa.String(1000), nullable=False),
        sa.Column("requested_channels", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("requested_scopes", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_continuity_oauth_states_organization_id", "continuity_oauth_states", ["organization_id"])
    op.create_index("ix_continuity_oauth_states_user_id", "continuity_oauth_states", ["user_id"])
    op.create_index("ix_continuity_oauth_states_expires_at", "continuity_oauth_states", ["expires_at"])

    _add_source_columns("email_sources", "legacy_imap", calendar=False)
    op.alter_column("email_sources", "imap_host", existing_type=sa.String(255), nullable=True)
    _add_source_columns("calendar_sources", "legacy_caldav", calendar=True)
    op.alter_column("calendar_sources", "caldav_url", existing_type=sa.String(1000), nullable=True)

    for source_table in ("email_sources", "calendar_sources"):
        _assert_no_duplicate_provider_collections(source_table)
    for source_table in ("email_sources", "calendar_sources"):
        _create_source_collection_unique_index(source_table)

    # These updates only classify legacy rows.  They deliberately do not select
    # or transform any encrypted connection or OAuth credential columns.
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE email_sources SET provider_kind = 'legacy_imap' WHERE provider_kind IS NULL"))
    bind.execute(sa.text("UPDATE calendar_sources SET provider_kind = 'legacy_caldav' WHERE provider_kind IS NULL"))

    op.create_table(
        "continuity_sync_checkpoints",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("account_id", UUID(as_uuid=True), sa.ForeignKey("continuity_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("source_id", UUID(as_uuid=True), nullable=False),
        sa.Column("collection_id", sa.String(500), nullable=False),
        sa.Column("cursor", sa.String(16000), nullable=True),
        sa.Column("cursor_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("account_id", "source_kind", "collection_id", name="uq_continuity_checkpoints_collection"),
        sa.CheckConstraint("source_kind IN ('email', 'calendar')", name="ck_continuity_checkpoints_source_kind"),
    )
    op.create_index("ix_continuity_sync_checkpoints_account_id", "continuity_sync_checkpoints", ["account_id"])
    op.create_index("ix_continuity_sync_checkpoints_source_id", "continuity_sync_checkpoints", ["source_id"])

    op.create_table(
        "continuity_sync_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", UUID(as_uuid=True), sa.ForeignKey("continuity_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("checkpoint_id", UUID(as_uuid=True), sa.ForeignKey("continuity_sync_checkpoints.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("source_id", UUID(as_uuid=True), nullable=False),
        sa.Column("requested_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        sa.Column("discovered_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deleted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_fence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_owner", sa.String(255), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'partial', 'failed', 'cancelled')", name="ck_continuity_sync_jobs_status"),
        sa.CheckConstraint("source_kind IN ('email', 'calendar')", name="ck_continuity_sync_jobs_source_kind"),
    )
    for column in ("organization_id", "account_id", "checkpoint_id", "source_id", "lease_owner", "lease_expires_at"):
        op.create_index(f"ix_continuity_sync_jobs_{column}", "continuity_sync_jobs", [column])
    op.create_index("uq_continuity_sync_jobs_active_checkpoint", "continuity_sync_jobs", ["checkpoint_id"], unique=True, postgresql_where=sa.text("status IN ('queued', 'running', 'partial')"))

    op.create_table(
        "continuity_sync_job_items",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("job_id", UUID(as_uuid=True), sa.ForeignKey("continuity_sync_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider_locator", sa.String(1000), nullable=False),
        sa.Column("change_version", sa.String(500), nullable=True),
        sa.Column("change_type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error_code", sa.String(80), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("job_id", "provider_locator", name="uq_continuity_sync_job_items_locator"),
        sa.CheckConstraint("status IN ('pending', 'processing', 'succeeded', 'retry', 'failed', 'skipped')", name="ck_continuity_sync_job_items_status"),
        sa.CheckConstraint("change_type IN ('created', 'updated', 'deleted')", name="ck_continuity_sync_job_items_change_type"),
    )
    op.create_index("ix_continuity_sync_job_items_job_id", "continuity_sync_job_items", ["job_id"])

    op.add_column("email_messages", sa.Column("provider_message_id", sa.String(500), nullable=True))
    op.add_column("email_messages", sa.Column("internet_message_id", sa.String(500), nullable=True))
    op.add_column("email_messages", sa.Column("conversation_id", sa.String(500), nullable=True))
    op.add_column("email_messages", sa.Column("change_key", sa.String(500), nullable=True))
    op.add_column("email_messages", sa.Column("provider_etag", sa.String(500), nullable=True))
    op.add_column("email_messages", sa.Column("web_url", sa.String(2000), nullable=True))
    op.add_column("email_messages", sa.Column("direction", sa.String(20), nullable=True))
    op.add_column("email_messages", sa.Column("actionable_signal", sa.String(20), nullable=False, server_default="uncertain"))
    op.create_check_constraint(
        "ck_email_messages_actionable_signal",
        "email_messages",
        "actionable_signal IN ('request', 'commitment', 'none', 'uncertain')",
    )
    op.add_column("email_messages", sa.Column("body_hash", sa.String(64), nullable=True))
    op.add_column("email_messages", sa.Column("content_status", sa.String(32), nullable=False, server_default="content_unavailable"))
    op.add_column("email_messages", sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_messages", sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("email_messages", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("email_messages", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    bind.execute(sa.text("UPDATE email_messages SET internet_message_id = message_id"))
    bind.execute(sa.text("UPDATE email_messages SET provider_message_id = 'legacy:' || id::text"))
    bind.execute(sa.text("UPDATE email_messages SET content_status = 'content_unavailable' WHERE document_id IS NULL"))
    op.alter_column("email_messages", "provider_message_id", existing_type=sa.String(500), nullable=False)
    op.create_unique_constraint("uq_email_messages_provider_identity", "email_messages", ["email_source_id", "provider_message_id"])
    op.create_index("ix_email_messages_provider_message_id", "email_messages", ["provider_message_id"])

    op.add_column("calendar_events", sa.Column("document_id", UUID(as_uuid=True), nullable=True))
    op.add_column("calendar_events", sa.Column("provider_etag", sa.String(500), nullable=True))
    op.add_column("calendar_events", sa.Column("web_url", sa.String(2000), nullable=True))
    op.add_column("calendar_events", sa.Column("organizer", JSONB(), nullable=True))
    op.add_column("calendar_events", sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("calendar_events", sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("calendar_events", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("calendar_events", sa.Column("recurrence_master_id", sa.String(500), nullable=True))
    op.add_column("calendar_events", sa.Column("original_start_time", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key("fk_calendar_events_document", "calendar_events", "documents", ["document_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("uq_calendar_events_provider_identity", "calendar_events", ["calendar_source_id", "external_id"])

    op.create_table(
        "email_attachments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("email_message_id", UUID(as_uuid=True), sa.ForeignKey("email_messages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider_attachment_id", sa.String(500), nullable=False),
        sa.Column("name", sa.String(1000), nullable=True),
        sa.Column("mime_type", sa.String(255), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("is_inline", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("last_error_code", sa.String(80), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("document_id", UUID(as_uuid=True), sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email_message_id", "provider_attachment_id", name="uq_email_attachments_provider"),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'unsupported', 'oversized', 'encrypted', 'parse_failed', 'removed')",
            name="ck_email_attachments_status",
        ),
    )
    op.create_index("ix_email_attachments_email_message_id", "email_attachments", ["email_message_id"])
    op.create_index("ix_email_attachments_document_id", "email_attachments", ["document_id"])
    op.create_index("ix_email_attachments_content_hash", "email_attachments", ["content_hash"])

    op.create_table(
        "email_thread_states",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("email_source_id", UUID(as_uuid=True), sa.ForeignKey("email_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(500), nullable=False),
        sa.Column("latest_message_id", UUID(as_uuid=True), sa.ForeignKey("email_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("latest_evidence_id", UUID(as_uuid=True), sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("awaiting_party", sa.String(20), nullable=False, server_default="uncertain"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email_source_id", "conversation_id", name="uq_email_thread_states_conversation"),
        sa.CheckConstraint("awaiting_party IN ('self', 'other', 'none', 'uncertain')", name="ck_email_thread_states_awaiting_party"),
    )
    op.create_index("ix_email_thread_states_email_source_id", "email_thread_states", ["email_source_id"])

    op.create_table(
        "continuity_threads",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("project_id", UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="candidate"),
        sa.Column("visibility", sa.String(20), nullable=False, server_default="private"),
        sa.Column("allowed_user_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('candidate', 'confirmed', 'archived')", name="ck_continuity_threads_status"),
    )
    op.create_index("ix_continuity_threads_organization_id", "continuity_threads", ["organization_id"])
    op.create_index("ix_continuity_threads_created_by", "continuity_threads", ["created_by"])
    op.create_index("ix_continuity_threads_project_id", "continuity_threads", ["project_id"])

    op.create_table(
        "continuity_thread_items",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("thread_id", UUID(as_uuid=True), sa.ForeignKey("continuity_threads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_kind", sa.String(20), nullable=False),
        sa.Column("source_record_id", UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", UUID(as_uuid=True), sa.ForeignKey("documents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("thread_id", "source_kind", "source_record_id", name="uq_continuity_thread_items_source"),
        sa.CheckConstraint("source_kind IN ('document', 'email', 'calendar', 'memory', 'action', 'decision')", name="ck_continuity_thread_items_source_kind"),
    )
    op.create_index("ix_continuity_thread_items_thread_id", "continuity_thread_items", ["thread_id"])
    op.create_index("ix_continuity_thread_items_document_id", "continuity_thread_items", ["document_id"])


def downgrade() -> None:
    if _stage_e_rows_would_be_lost():
        raise RuntimeError("cannot downgrade Stage E while continuity data exists")

    op.drop_index("ix_continuity_thread_items_document_id", table_name="continuity_thread_items")
    op.drop_index("ix_continuity_thread_items_thread_id", table_name="continuity_thread_items")
    op.drop_table("continuity_thread_items")
    op.drop_index("ix_continuity_threads_project_id", table_name="continuity_threads")
    op.drop_index("ix_continuity_threads_created_by", table_name="continuity_threads")
    op.drop_index("ix_continuity_threads_organization_id", table_name="continuity_threads")
    op.drop_table("continuity_threads")
    op.drop_index("ix_email_thread_states_email_source_id", table_name="email_thread_states")
    op.drop_table("email_thread_states")
    op.drop_index("ix_email_attachments_content_hash", table_name="email_attachments")
    op.drop_index("ix_email_attachments_document_id", table_name="email_attachments")
    op.drop_index("ix_email_attachments_email_message_id", table_name="email_attachments")
    op.drop_table("email_attachments")

    op.drop_constraint("uq_calendar_events_provider_identity", "calendar_events", type_="unique")
    op.drop_constraint("fk_calendar_events_document", "calendar_events", type_="foreignkey")
    for column in ("original_start_time", "recurrence_master_id", "deleted_at", "is_deleted", "provider_updated_at", "organizer", "web_url", "provider_etag", "document_id"):
        op.drop_column("calendar_events", column)
    op.drop_index("ix_email_messages_provider_message_id", table_name="email_messages")
    op.drop_constraint("uq_email_messages_provider_identity", "email_messages", type_="unique")
    op.drop_constraint("ck_email_messages_actionable_signal", "email_messages", type_="check")
    for column in ("updated_at", "deleted_at", "is_deleted", "provider_updated_at", "content_status", "body_hash", "actionable_signal", "direction", "web_url", "provider_etag", "change_key", "conversation_id", "internet_message_id", "provider_message_id"):
        op.drop_column("email_messages", column)

    op.drop_index("ix_continuity_sync_job_items_job_id", table_name="continuity_sync_job_items")
    op.drop_table("continuity_sync_job_items")
    op.drop_index("uq_continuity_sync_jobs_active_checkpoint", table_name="continuity_sync_jobs")
    for column in ("lease_expires_at", "lease_owner", "source_id", "checkpoint_id", "account_id", "organization_id"):
        op.drop_index(f"ix_continuity_sync_jobs_{column}", table_name="continuity_sync_jobs")
    op.drop_table("continuity_sync_jobs")
    op.drop_index("ix_continuity_sync_checkpoints_source_id", table_name="continuity_sync_checkpoints")
    op.drop_index("ix_continuity_sync_checkpoints_account_id", table_name="continuity_sync_checkpoints")
    op.drop_table("continuity_sync_checkpoints")

    for table_name, calendar in (("calendar_sources", True), ("email_sources", False)):
        op.drop_index(
            f"uq_{table_name}_continuity_collection",
            table_name=table_name,
        )
        op.drop_constraint(f"ck_{table_name}_sync_interval", table_name, type_="check")
        op.drop_constraint(f"fk_{table_name}_continuity_account", table_name, type_="foreignkey")
        columns = ["allowed_user_ids", "visibility", "next_sync_at", "sync_interval_minutes", "auto_sync", "analysis_enabled", "exclude_domains", "include_domains", "exclude_contacts", "include_contacts"]
        if calendar:
            columns.insert(8, "sync_until")
        columns.extend(["initial_sync_since", "provider_collection_id", "provider_kind", "continuity_account_id"])
        for column in columns:
            op.drop_column(table_name, column)
    op.alter_column("email_sources", "imap_host", existing_type=sa.String(255), nullable=False)
    op.alter_column("calendar_sources", "caldav_url", existing_type=sa.String(1000), nullable=True)

    op.drop_index("ix_continuity_oauth_states_expires_at", table_name="continuity_oauth_states")
    op.drop_index("ix_continuity_oauth_states_user_id", table_name="continuity_oauth_states")
    op.drop_index("ix_continuity_oauth_states_organization_id", table_name="continuity_oauth_states")
    op.drop_table("continuity_oauth_states")
    op.drop_index("ix_continuity_accounts_created_by", table_name="continuity_accounts")
    op.drop_index("ix_continuity_accounts_organization_id", table_name="continuity_accounts")
    op.drop_table("continuity_accounts")
