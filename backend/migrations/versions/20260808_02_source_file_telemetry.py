"""source file telemetry"""

revision = "20260808_02"
down_revision = "20260808_01"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "source_files",
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column("source_files", sa.Column("last_error", sa.JSON(), nullable=True))
    op.add_column("source_files", sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("source_files", sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("source_files", "last_success_at")
    op.drop_column("source_files", "last_attempt_at")
    op.drop_column("source_files", "last_error")
    op.drop_column("source_files", "failure_count")
