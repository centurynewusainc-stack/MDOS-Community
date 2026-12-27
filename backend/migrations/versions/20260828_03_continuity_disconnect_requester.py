"""persist the authenticated continuity disconnect requester

Revision ID: 20260828_03
Revises: 20260828_02
Create Date: 2026-08-28
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "20260828_03"
down_revision = "20260828_02"
branch_labels = None
depends_on = None


def _force_requester_attribution_would_be_lost() -> bool:
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM continuity_accounts WHERE "
                "disconnect_requested_by IS NOT NULL AND "
                "disconnect_requested_by <> created_by)"
            )
        )
        .scalar()
    )


def upgrade() -> None:
    op.add_column(
        "continuity_accounts",
        sa.Column("disconnect_requested_by", UUID(as_uuid=True), nullable=True),
    )
    # Older lifecycle rows predate explicit requester attribution. Their only
    # recoverable identity is the account owner; future force-disconnects write
    # the authenticated requester in the initial authority-clearing commit.
    op.execute(
        sa.text(
            "UPDATE continuity_accounts "
            "SET disconnect_requested_by = created_by "
            "WHERE disconnect_policy IS NOT NULL "
            "AND disconnect_requested_by IS NULL"
        )
    )
    op.create_foreign_key(
        "fk_continuity_accounts_disconnect_requested_by",
        "continuity_accounts",
        "users",
        ["disconnect_requested_by"],
        ["id"],
    )
    op.create_check_constraint(
        "ck_continuity_accounts_disconnect_requester_pair",
        "continuity_accounts",
        "(disconnect_policy IS NULL) = (disconnect_requested_by IS NULL)",
    )


def downgrade() -> None:
    if _force_requester_attribution_would_be_lost():
        raise RuntimeError(
            "cannot downgrade while disconnect requester attribution differs "
            "from the account owner"
        )
    op.drop_constraint(
        "ck_continuity_accounts_disconnect_requester_pair",
        "continuity_accounts",
        type_="check",
    )
    op.drop_constraint(
        "fk_continuity_accounts_disconnect_requested_by",
        "continuity_accounts",
        type_="foreignkey",
    )
    op.drop_column("continuity_accounts", "disconnect_requested_by")
