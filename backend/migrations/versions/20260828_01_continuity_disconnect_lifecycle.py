"""persist continuity disconnect cleanup and provider revoke lifecycle

Revision ID: 20260828_01
Revises: 20260827_04
Create Date: 2026-08-28
"""

from alembic import op
import sqlalchemy as sa


revision = "20260828_01"
down_revision = "20260827_04"
branch_labels = None
depends_on = None


_COLUMNS = (
    "disconnect_policy",
    "disconnect_cleanup_status",
    "disconnect_cleanup_started_at",
    "disconnect_cleanup_completed_at",
    "disconnect_cleanup_error_code",
    "provider_revoke_status",
    "provider_revoke_attempted_at",
    "provider_revoke_completed_at",
    "provider_revoke_error_code",
)


def _lifecycle_state_would_be_lost() -> bool:
    predicates = " OR ".join(f"{column} IS NOT NULL" for column in _COLUMNS)
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM continuity_accounts WHERE "
                f"{predicates})"
            )
        )
        .scalar()
    )


def upgrade() -> None:
    for name, type_ in (
        ("disconnect_policy", sa.String(20)),
        ("disconnect_cleanup_status", sa.String(20)),
        ("disconnect_cleanup_started_at", sa.DateTime(timezone=True)),
        ("disconnect_cleanup_completed_at", sa.DateTime(timezone=True)),
        ("disconnect_cleanup_error_code", sa.String(80)),
        ("provider_revoke_status", sa.String(20)),
        ("provider_revoke_attempted_at", sa.DateTime(timezone=True)),
        ("provider_revoke_completed_at", sa.DateTime(timezone=True)),
        ("provider_revoke_error_code", sa.String(80)),
    ):
        op.add_column("continuity_accounts", sa.Column(name, type_, nullable=True))
    op.create_check_constraint(
        "ck_continuity_accounts_disconnect_policy",
        "continuity_accounts",
        "disconnect_policy IS NULL OR disconnect_policy IN ('keep_imported', 'delete_imported')",
    )
    op.create_check_constraint(
        "ck_continuity_accounts_disconnect_cleanup_status",
        "continuity_accounts",
        "disconnect_cleanup_status IS NULL OR disconnect_cleanup_status IN "
        "('pending', 'running', 'completed', 'failed')",
    )
    op.create_check_constraint(
        "ck_continuity_accounts_provider_revoke_status",
        "continuity_accounts",
        "provider_revoke_status IS NULL OR provider_revoke_status IN "
        "('pending', 'completed', 'unsupported', 'failed')",
    )


def downgrade() -> None:
    if _lifecycle_state_would_be_lost():
        raise RuntimeError(
            "cannot downgrade Stage E while disconnect lifecycle state exists"
        )
    op.drop_constraint(
        "ck_continuity_accounts_provider_revoke_status",
        "continuity_accounts",
        type_="check",
    )
    op.drop_constraint(
        "ck_continuity_accounts_disconnect_cleanup_status",
        "continuity_accounts",
        type_="check",
    )
    op.drop_constraint(
        "ck_continuity_accounts_disconnect_policy",
        "continuity_accounts",
        type_="check",
    )
    for column in reversed(_COLUMNS):
        op.drop_column("continuity_accounts", column)
