"""add restart-safe continuity disconnect cleanup recovery

Revision ID: 20260828_02
Revises: 20260828_01
Create Date: 2026-08-28
"""

from alembic import op
import sqlalchemy as sa


revision = "20260828_02"
down_revision = "20260828_01"
branch_labels = None
depends_on = None


_RECOVERY_COLUMNS = (
    "disconnect_cleanup_lease_owner",
    "disconnect_cleanup_lease_expires_at",
    "disconnect_cleanup_heartbeat_at",
    "disconnect_cleanup_fence",
)


def _recovery_state_would_be_lost() -> bool:
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM continuity_accounts WHERE "
                "disconnect_cleanup_lease_owner IS NOT NULL OR "
                "disconnect_cleanup_lease_expires_at IS NOT NULL OR "
                "disconnect_cleanup_heartbeat_at IS NOT NULL OR "
                "disconnect_cleanup_fence <> 0 OR "
                "provider_revoke_status = 'needs_user_action')"
            )
        )
        .scalar()
    )


def upgrade() -> None:
    op.add_column(
        "continuity_accounts",
        sa.Column("disconnect_cleanup_lease_owner", sa.String(255), nullable=True),
    )
    op.add_column(
        "continuity_accounts",
        sa.Column(
            "disconnect_cleanup_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "continuity_accounts",
        sa.Column(
            "disconnect_cleanup_heartbeat_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )
    op.add_column(
        "continuity_accounts",
        sa.Column(
            "disconnect_cleanup_fence",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_index(
        "ix_continuity_accounts_disconnect_cleanup_claim",
        "continuity_accounts",
        [
            "disconnect_cleanup_status",
            "disconnect_cleanup_lease_expires_at",
            "id",
        ],
        unique=False,
        postgresql_where=sa.text(
            "status = 'disconnected' AND disconnect_policy = 'delete_imported' "
            "AND disconnect_cleanup_status IN ('pending', 'running', 'failed')"
        ),
    )
    op.create_check_constraint(
        "ck_continuity_accounts_disconnect_cleanup_fence",
        "continuity_accounts",
        "disconnect_cleanup_fence >= 0",
    )
    op.create_check_constraint(
        "ck_continuity_accounts_disconnect_cleanup_lease_pair",
        "continuity_accounts",
        "(disconnect_cleanup_lease_owner IS NULL) = "
        "(disconnect_cleanup_lease_expires_at IS NULL)",
    )
    op.create_check_constraint(
        "ck_continuity_accounts_disconnect_cleanup_lease_running",
        "continuity_accounts",
        "disconnect_cleanup_lease_owner IS NULL OR disconnect_cleanup_status = 'running'",
    )
    op.drop_constraint(
        "ck_continuity_accounts_provider_revoke_status",
        "continuity_accounts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_continuity_accounts_provider_revoke_status",
        "continuity_accounts",
        "provider_revoke_status IS NULL OR provider_revoke_status IN "
        "('pending', 'completed', 'unsupported', 'failed', 'needs_user_action')",
    )


def downgrade() -> None:
    if _recovery_state_would_be_lost():
        raise RuntimeError(
            "cannot downgrade Stage E while disconnect recovery state exists"
        )
    op.drop_constraint(
        "ck_continuity_accounts_provider_revoke_status",
        "continuity_accounts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_continuity_accounts_provider_revoke_status",
        "continuity_accounts",
        "provider_revoke_status IS NULL OR provider_revoke_status IN "
        "('pending', 'completed', 'unsupported', 'failed')",
    )
    op.drop_constraint(
        "ck_continuity_accounts_disconnect_cleanup_lease_running",
        "continuity_accounts",
        type_="check",
    )
    op.drop_constraint(
        "ck_continuity_accounts_disconnect_cleanup_lease_pair",
        "continuity_accounts",
        type_="check",
    )
    op.drop_constraint(
        "ck_continuity_accounts_disconnect_cleanup_fence",
        "continuity_accounts",
        type_="check",
    )
    op.drop_index(
        "ix_continuity_accounts_disconnect_cleanup_claim",
        table_name="continuity_accounts",
    )
    for column in reversed(_RECOVERY_COLUMNS):
        op.drop_column("continuity_accounts", column)
