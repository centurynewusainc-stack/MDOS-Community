"""cloud source credentials and cursor"""

revision = "20260808_03"
down_revision = "20260808_02"
branch_labels = None
depends_on = None

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column("data_sources", sa.Column("connection_config", sa.JSON(), nullable=True))
    op.add_column("data_sources", sa.Column("credential", sa.String(length=16000), nullable=True))
    op.add_column("data_sources", sa.Column("credential_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("data_sources", sa.Column("sync_cursor", sa.Text(), nullable=True))
    op.add_column("data_sources", sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "connector_oauth_states",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("source_name", sa.String(length=255), nullable=False),
        sa.Column("code_verifier", sa.String(length=1000), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_connector_oauth_states_expires_at"), "connector_oauth_states", ["expires_at"], unique=False)
    op.create_index(op.f("ix_connector_oauth_states_organization_id"), "connector_oauth_states", ["organization_id"], unique=False)
    op.create_index(op.f("ix_connector_oauth_states_provider"), "connector_oauth_states", ["provider"], unique=False)
    op.create_index(op.f("ix_connector_oauth_states_user_id"), "connector_oauth_states", ["user_id"], unique=False)


def downgrade():
    # IF EXISTS keeps development databases recoverable from the pre-PKCE draft
    # of this not-yet-released migration. Dropping the table also drops indexes.
    op.execute("DROP TABLE IF EXISTS connector_oauth_states")
    op.drop_column("data_sources", "connected_at")
    op.drop_column("data_sources", "sync_cursor")
    op.drop_column("data_sources", "credential_expires_at")
    op.drop_column("data_sources", "credential")
    op.drop_column("data_sources", "connection_config")
