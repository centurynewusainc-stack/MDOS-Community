"""cloud source automatic sync schedule"""

revision = "20260808_05"
down_revision = "20260808_04"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "data_sources",
        sa.Column("auto_sync", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "data_sources",
        sa.Column("sync_interval_minutes", sa.Integer(), server_default="60", nullable=False),
    )
    op.add_column(
        "data_sources",
        sa.Column("next_sync_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_data_sources_next_sync_at", "data_sources", ["next_sync_at"])


def downgrade():
    op.drop_index("ix_data_sources_next_sync_at", table_name="data_sources")
    op.drop_column("data_sources", "next_sync_at")
    op.drop_column("data_sources", "sync_interval_minutes")
    op.drop_column("data_sources", "auto_sync")
