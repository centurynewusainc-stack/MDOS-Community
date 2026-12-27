"""cloud item identity and encrypted cursor"""

revision = "20260808_04"
down_revision = "20260808_03"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.alter_column(
        "data_sources",
        "sync_cursor",
        existing_type=sa.Text(),
        type_=sa.String(length=16000),
        existing_nullable=True,
    )
    op.add_column("source_files", sa.Column("remote_item_id", sa.String(length=255), nullable=True))
    op.add_column("source_files", sa.Column("remote_etag", sa.String(length=500), nullable=True))
    op.create_unique_constraint(
        "uq_source_files_source_remote_item",
        "source_files",
        ["source_id", "remote_item_id"],
    )


def downgrade():
    op.drop_constraint("uq_source_files_source_remote_item", "source_files", type_="unique")
    op.drop_column("source_files", "remote_etag")
    op.drop_column("source_files", "remote_item_id")
    op.alter_column(
        "data_sources",
        "sync_cursor",
        existing_type=sa.String(length=16000),
        type_=sa.Text(),
        existing_nullable=True,
    )
