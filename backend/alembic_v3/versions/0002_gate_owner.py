"""P02-FIX01 additive gate owner integrity; no frozen DDL changes."""
from pathlib import Path
from alembic import op

revision = '0002_gate_owner'
down_revision = '0001_rc2'
branch_labels = None
depends_on = None

def upgrade():
    sql = Path(__file__).resolve().parents[1] / 'fix01_owner_integrity.sql'
    op.get_bind().exec_driver_sql(sql.read_text(encoding='utf-8'),
                                 execution_options={'no_parameters': True})

def downgrade():
    op.execute('DROP TRIGGER aa_fix01_ack_owner ON sp_v3.session_evidence')
    op.execute('DROP TRIGGER aa_fix01_command_owner ON sp_v3.gate_commands')
    op.execute('DROP TRIGGER aa_fix01_evidence_lock ON sp_v3.session_evidence')
    op.execute('DROP TRIGGER aa_fix01_gate_lock ON sp_v3.gate_devices')
    op.execute('DROP TRIGGER aa_fix01_command_lock ON sp_v3.gate_commands')
    op.execute('DROP FUNCTION sp_v3.fix01_ack_owner()')
    op.execute('DROP FUNCTION sp_v3.fix01_command_owner()')
    op.execute('DROP FUNCTION sp_v3.fix01_control_lock()')
