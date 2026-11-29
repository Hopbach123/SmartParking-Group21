"""P02-FIX02 current OPEN chain and owner-release integrity."""
from pathlib import Path
from alembic import op
revision='0003_gate_chain'
down_revision='0002_gate_owner'
branch_labels=None
depends_on=None

def upgrade():
    op.get_bind().exec_driver_sql(
        (Path(__file__).resolve().parents[1]/'fix02_current_chain.sql').read_text(encoding='utf-8'),
        execution_options={'no_parameters':True})

def downgrade():
    op.execute('DROP TRIGGER aa_fix02_close_chain ON sp_v3.gate_commands')
    op.execute('DROP TRIGGER fix02_capture_open ON sp_v3.gate_commands')
    op.execute('DROP TRIGGER aa_fix02_gate_chain ON sp_v3.gate_devices')
    for name in ['fix02_close_chain','fix02_open_chain','fix02_gate_chain_guard']:
        op.execute('DROP FUNCTION sp_v3.'+name+'()')
    op.execute('ALTER TABLE sp_v3.gate_devices DROP COLUMN current_open_command_id')
    op.execute('REVOKE EXECUTE ON FUNCTION sp_v3.has_complete_evidence(uuid,text,text) FROM sp_v3_app')
    op.execute('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA sp_v3 TO PUBLIC')
