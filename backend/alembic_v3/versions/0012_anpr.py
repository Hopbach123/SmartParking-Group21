"""Versioned image observations, guarded by the existing leased writer."""
from pathlib import Path
from alembic import op

revision='0012_anpr'
down_revision='0011_exit_recovery'
branch_labels=depends_on=None

def upgrade():
    op.get_bind().exec_driver_sql((Path(__file__).resolve().parents[1]/'anpr.sql').read_text(encoding='utf8'),execution_options={'no_parameters':True})

def downgrade():
    op.execute("DO $$ BEGIN IF EXISTS(SELECT 1 FROM sp_v3_ext.anpr_recognitions) THEN RAISE EXCEPTION 'Preserve ANPR evidence before downgrade'; END IF; END $$")
    op.execute('DROP TRIGGER anpr_state_guard ON sp_v3_ext.anpr_recognitions')
    op.execute('DROP FUNCTION sp_v3_ext.anpr_guard(),sp_v3_ext.anpr_current(sp_v3_ext.anpr_recognitions,boolean)')
    op.execute('DROP TABLE sp_v3_ext.anpr_recognitions')
