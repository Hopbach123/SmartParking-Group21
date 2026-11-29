"""Allow runtime to retire prior device boot records, never mutate identity."""
from alembic import op
revision='0004_boot_retirement'
down_revision='0003_gate_chain'
branch_labels=None
depends_on=None
def upgrade():
    op.execute('GRANT UPDATE(retired_at) ON sp_v3.device_boots TO sp_v3_app')
def downgrade():
    op.execute('REVOKE UPDATE(retired_at) ON sp_v3.device_boots FROM sp_v3_app')
