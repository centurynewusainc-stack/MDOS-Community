"""add stable continuity analysis status

Revision ID: 20260827_03
Revises: 20260827_02
Create Date: 2026-08-27
"""

from alembic import op
import sqlalchemy as sa


revision = "20260827_03"
down_revision = "20260827_02"
branch_labels = None
depends_on = None


def _analysis_state_would_be_lost() -> bool:
    return bool(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS ("
                "SELECT 1 FROM email_messages WHERE "
                "analysis_status <> 'not_requested' OR analysis_error_code IS NOT NULL "
                "OR analyzed_at IS NOT NULL "
                "UNION ALL SELECT 1 FROM calendar_events WHERE "
                "analysis_status <> 'not_requested' OR analysis_error_code IS NOT NULL "
                "OR analyzed_at IS NOT NULL"
                ")"
            )
        )
        .scalar()
    )


def upgrade() -> None:
    for table_name in ("email_messages", "calendar_events"):
        op.add_column(
            table_name,
            sa.Column(
                "analysis_status",
                sa.String(32),
                nullable=False,
                server_default="not_requested",
            ),
        )
        op.add_column(
            table_name,
            sa.Column("analysis_error_code", sa.String(80), nullable=True),
        )
        op.add_column(
            table_name,
            sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_check_constraint(
            f"ck_{table_name}_analysis_status",
            table_name,
            "analysis_status IN ('not_requested', 'ai_disabled', "
            "'content_policy_blocked', 'completed', 'failed')",
        )


def downgrade() -> None:
    if _analysis_state_would_be_lost():
        raise RuntimeError(
            "cannot downgrade Stage E while continuity analysis state exists"
        )
    for table_name in ("calendar_events", "email_messages"):
        op.drop_constraint(
            f"ck_{table_name}_analysis_status", table_name, type_="check"
        )
        for column in ("analyzed_at", "analysis_error_code", "analysis_status"):
            op.drop_column(table_name, column)
