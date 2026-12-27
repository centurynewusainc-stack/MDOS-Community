"""knowledge audit trail and manual business metrics"""
revision = "20260806_01"
down_revision = "4a0698cb8069"
branch_labels = None
depends_on = None

def upgrade():
    # Compatibility bridge.  These tables are part of the reconstructed
    # baseline because the historical database already contained them.
    pass

def downgrade():
    pass
