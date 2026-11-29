"""Approved E01 QR/RFID/arrival extension; frozen RC2 remains intact."""
from pathlib import Path
from alembic import op
from sqlalchemy import text
revision='0007_qr_rfid'
down_revision='0006_leased_session'
branch_labels=None
depends_on=None

def upgrade():
 op.get_bind().exec_driver_sql((Path(__file__).resolve().parents[1]/'qr_rfid.sql').read_text(encoding='utf-8'),execution_options={'no_parameters':True})
 policy=(Path(__file__).resolve().parents[2]/'app/v3/extension-policy.json').read_text(encoding='utf-8')
 op.get_bind().execute(text('insert into sp_v3_ext.policy values(true,cast(:cfg as jsonb))'),{'cfg':policy})

def downgrade():
 op.execute("""DO $$ BEGIN IF EXISTS(SELECT 1 FROM sp_v3_ext.slot_departures WHERE invalidated_at IS NULL) OR EXISTS(SELECT 1 FROM sp_v3_ext.rfid_bindings) THEN RAISE EXCEPTION 'Extension data requires explicit export/review before downgrade'; END IF; END $$""")
 op.execute('DROP FUNCTION sp_v3.has_complete_evidence(uuid,text,text)')
 op.execute('ALTER FUNCTION sp_v3.rc2_complete_evidence(uuid,text,text) RENAME TO has_complete_evidence')
 op.execute('DROP SCHEMA sp_v3_ext CASCADE')
