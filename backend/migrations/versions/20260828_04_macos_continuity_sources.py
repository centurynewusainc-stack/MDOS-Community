"""persist read-only local reminder evidence

Revision ID: 20260828_04
Revises: 20260828_03
Create Date: 2026-08-28
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID


revision = "20260828_04"
down_revision = "20260828_03"
branch_labels = None
depends_on = None


_SOURCE_KIND_CONSTRAINTS = (
    (
        "ck_continuity_checkpoints_source_kind",
        "continuity_sync_checkpoints",
        "source_kind IN ('email', 'calendar')",
        "source_kind IN ('email', 'calendar', 'reminder')",
    ),
    (
        "ck_continuity_sync_jobs_source_kind",
        "continuity_sync_jobs",
        "source_kind IN ('email', 'calendar')",
        "source_kind IN ('email', 'calendar', 'reminder')",
    ),
    (
        "ck_continuity_thread_items_source_kind",
        "continuity_thread_items",
        "source_kind IN ('document', 'email', 'calendar', 'memory', 'action', 'decision')",
        "source_kind IN ('document', 'email', 'calendar', 'reminder', 'memory', 'action', 'decision')",
    ),
)


def _replace_source_kind_constraints(*, include_reminder: bool) -> None:
    for name, table_name, old_expression, new_expression in _SOURCE_KIND_CONSTRAINTS:
        op.drop_constraint(name, table_name, type_="check")
        op.create_check_constraint(
            name,
            table_name,
            new_expression if include_reminder else old_expression,
        )


def _macos_continuity_state_would_be_lost() -> bool:
    statements = (
        "SELECT EXISTS (SELECT 1 FROM reminder_sources)",
        "SELECT EXISTS (SELECT 1 FROM reminder_items)",
        "SELECT EXISTS (SELECT 1 FROM continuity_accounts "
        "WHERE provider = 'macos_local')",
        "SELECT EXISTS (SELECT 1 FROM continuity_sync_checkpoints "
        "WHERE source_kind = 'reminder')",
        "SELECT EXISTS (SELECT 1 FROM continuity_sync_jobs "
        "WHERE source_kind = 'reminder')",
        "SELECT EXISTS (SELECT 1 FROM continuity_thread_items "
        "WHERE source_kind = 'reminder')",
    )
    bind = op.get_bind()
    return any(bool(bind.execute(sa.text(statement)).scalar()) for statement in statements)


def _lock_macos_continuity_tables() -> None:
    """Block writes until Alembic's downgrade transaction finishes.

    The fixed order follows parent-before-child dependencies first, then the
    independent continuity evidence table. SHARE ROW EXCLUSIVE conflicts with
    the ROW EXCLUSIVE lock used by INSERT, UPDATE, and DELETE.
    """
    op.execute(
        sa.text(
            "LOCK TABLE continuity_accounts, reminder_sources, reminder_items, "
            "continuity_sync_checkpoints, continuity_sync_jobs, "
            "continuity_thread_items IN SHARE ROW EXCLUSIVE MODE"
        )
    )


def upgrade() -> None:
    # The primary key already makes this combination unique for existing rows;
    # the named key lets the reminder source enforce account tenant ownership
    # with a composite foreign key.
    op.create_unique_constraint(
        "uq_continuity_accounts_owner_identity",
        "continuity_accounts",
        ["id", "organization_id", "created_by"],
    )
    op.create_table(
        "reminder_sources",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "organization_id",
            UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column(
            "continuity_account_id",
            UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "provider_kind",
            sa.String(40),
            nullable=False,
            server_default="macos_eventkit",
        ),
        sa.Column("provider_collection_id", sa.String(500), nullable=False),
        sa.Column(
            "source_read_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "sync_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("initial_sync_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "analysis_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "auto_sync",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "sync_interval_minutes",
            sa.Integer(),
            nullable=False,
            server_default="60",
        ),
        sa.Column("next_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "visibility", sa.String(20), nullable=False, server_default="private"
        ),
        sa.Column(
            "allowed_user_ids",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "status", sa.String(20), nullable=False, server_default="connected"
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "continuity_account_id",
            "provider_collection_id",
            name="uq_reminder_sources_continuity_collection",
        ),
        sa.ForeignKeyConstraint(
            ["continuity_account_id", "organization_id", "created_by"],
            [
                "continuity_accounts.id",
                "continuity_accounts.organization_id",
                "continuity_accounts.created_by",
            ],
            name="fk_reminder_sources_account_owner",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "sync_interval_minutes >= 15",
            name="ck_reminder_sources_sync_interval",
        ),
        sa.CheckConstraint(
            "source_read_only IS TRUE", name="ck_reminder_sources_read_only"
        ),
    )
    op.create_index(
        "ix_reminder_sources_org", "reminder_sources", ["organization_id"]
    )
    op.create_index(
        "ix_reminder_sources_created_by", "reminder_sources", ["created_by"]
    )
    op.create_table(
        "reminder_items",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "reminder_source_id",
            UUID(as_uuid=True),
            sa.ForeignKey("reminder_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider_item_id", sa.String(500), nullable=False),
        sa.Column("provider_version", sa.String(500), nullable=True),
        sa.Column("provider_locator", sa.String(1000), nullable=False),
        sa.Column("title", sa.String(1000), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("provider_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("due_date_components", JSONB(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=True),
        sa.Column(
            "is_completed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("provider_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "source_read_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "content_status",
            sa.String(32),
            nullable=False,
            server_default="available",
        ),
        sa.Column("scope_excluded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column(
            "document_id",
            UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "reminder_source_id",
            "provider_item_id",
            name="uq_reminder_items_provider_identity",
        ),
        sa.CheckConstraint(
            "content_status IN ('available', 'scope_excluded', 'completed', 'deleted', 'unavailable')",
            name="ck_reminder_items_content_status",
        ),
        sa.CheckConstraint("generation >= 0", name="ck_reminder_items_generation"),
        sa.CheckConstraint(
            "source_read_only IS TRUE", name="ck_reminder_items_read_only"
        ),
    )
    op.create_index(
        "ix_reminder_items_provider_item", "reminder_items", ["provider_item_id"]
    )
    op.create_index("ix_reminder_items_due", "reminder_items", ["due_at"])
    op.create_index(
        "ix_reminder_items_document", "reminder_items", ["document_id"]
    )
    op.create_index(
        "ix_reminder_items_content_hash", "reminder_items", ["content_hash"]
    )

    _replace_source_kind_constraints(include_reminder=True)


def downgrade() -> None:
    _lock_macos_continuity_tables()
    if _macos_continuity_state_would_be_lost():
        raise RuntimeError("macos_continuity_downgrade_refused")

    _replace_source_kind_constraints(include_reminder=False)

    for index_name in (
        "ix_reminder_items_content_hash",
        "ix_reminder_items_document",
        "ix_reminder_items_due",
        "ix_reminder_items_provider_item",
    ):
        op.drop_index(index_name, table_name="reminder_items")
    op.drop_table("reminder_items")

    for index_name in (
        "ix_reminder_sources_created_by",
        "ix_reminder_sources_org",
    ):
        op.drop_index(index_name, table_name="reminder_sources")
    op.drop_table("reminder_sources")
    op.drop_constraint(
        "uq_continuity_accounts_owner_identity",
        "continuity_accounts",
        type_="unique",
    )
