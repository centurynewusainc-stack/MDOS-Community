"""add auto_confirm_threshold to organization_settings

Revision ID: 20260821_03
Revises: 20260821_02
Create Date: 2026-08-21
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260821_03"
down_revision = "20260821_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organization_settings",
        sa.Column(
            "auto_confirm_threshold",
            sa.Float(),
            nullable=False,
            server_default="0.8",
        ),
    )


def downgrade() -> None:
    op.drop_column("organization_settings", "auto_confirm_threshold")
