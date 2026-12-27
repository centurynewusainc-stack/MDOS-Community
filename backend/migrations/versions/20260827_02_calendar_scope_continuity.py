"""add reversible scope state and calendar provider time-zone metadata

Revision ID: 20260827_02
Revises: 20260827_01
Create Date: 2026-08-27
"""

from alembic import op
import sqlalchemy as sa


revision = "20260827_02"
down_revision = "20260827_01"
branch_labels = None
depends_on = None


def _new_state_would_be_lost() -> bool:
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS ("
                "SELECT 1 FROM email_messages WHERE scope_excluded_at IS NOT NULL "
                "OR content_status = 'scope_excluded' "
                "UNION ALL SELECT 1 FROM calendar_events WHERE "
                "scope_excluded_at IS NOT NULL OR content_status <> 'available' "
                "OR start_time_zone IS NOT NULL OR end_time_zone IS NOT NULL "
                "OR original_start_time_zone IS NOT NULL"
                ")"
            )
        )
        .scalar()
    )


def upgrade() -> None:
    op.add_column(
        "email_messages",
        sa.Column("scope_excluded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_email_messages_content_status",
        "email_messages",
        "content_status IN ('available', 'content_unavailable', 'scope_excluded', 'deleted')",
    )

    op.add_column(
        "calendar_events",
        sa.Column(
            "content_status",
            sa.String(32),
            nullable=True,
        ),
    )
    op.get_bind().execute(
        sa.text(
            "UPDATE calendar_events SET content_status = CASE "
            "WHEN is_deleted IS TRUE OR status = 'deleted' THEN 'deleted' "
            "WHEN status = 'cancelled' THEN 'cancelled' "
            "ELSE 'available' END"
        )
    )
    op.alter_column(
        "calendar_events",
        "content_status",
        existing_type=sa.String(32),
        nullable=False,
        server_default="available",
    )
    op.add_column(
        "calendar_events",
        sa.Column("scope_excluded_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "calendar_events",
        sa.Column("start_time_zone", sa.String(255), nullable=True),
    )
    op.add_column(
        "calendar_events",
        sa.Column("end_time_zone", sa.String(255), nullable=True),
    )
    op.add_column(
        "calendar_events",
        sa.Column("original_start_time_zone", sa.String(255), nullable=True),
    )
    op.create_check_constraint(
        "ck_calendar_events_content_status",
        "calendar_events",
        "content_status IN ('available', 'scope_excluded', 'cancelled', 'deleted')",
    )


def downgrade() -> None:
    if _new_state_would_be_lost():
        raise RuntimeError(
            "cannot downgrade calendar scope continuity while new state exists"
        )

    op.drop_constraint(
        "ck_calendar_events_content_status", "calendar_events", type_="check"
    )
    for column in (
        "original_start_time_zone",
        "end_time_zone",
        "start_time_zone",
        "scope_excluded_at",
        "content_status",
    ):
        op.drop_column("calendar_events", column)
    op.drop_constraint(
        "ck_email_messages_content_status", "email_messages", type_="check"
    )
    op.drop_column("email_messages", "scope_excluded_at")
