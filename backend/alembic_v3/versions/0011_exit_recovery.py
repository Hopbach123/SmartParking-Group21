"""ADMIN-reviewed EXIT recovery; preserve terminal commands and RC2 evidence."""
import re
from pathlib import Path
from alembic import op
from sqlalchemy import text

revision = '0011_exit_recovery'
down_revision = '0010_gate_recovery'
branch_labels = depends_on = None
ROOT = Path(__file__).resolve().parents[1]
START, END = '-- EXIT_RECOVERY_0011_START', '-- EXIT_RECOVERY_0011_END'
GATE = """
 IF TG_OP='UPDATE' AND OLD.gate_id='EXIT' AND OLD.owner_session_id IS NOT NULL
  AND NEW.owner_session_id IS NULL AND NEW.state='CLOSED' AND NEW.confirmed AND NEW.trusted
  AND sp_v3_ext.exit_recovery_closure_valid(OLD.owner_session_id,OLD.current_open_command_id) THEN
  NEW.current_open_command_id=NULL; RETURN NEW;
 END IF;
"""
SESSION = """
 IF TG_OP='UPDATE' AND OLD.state='RECOVERY' AND OLD.recovery_from_state='EXIT_PENDING'
  AND NEW.state IN ('ACTIVE','COMPLETED') THEN
  IF (NEW.card_id,NEW.slot_id,NEW.plate_raw,NEW.plate_normalized,NEW.entry_at)
    IS NOT DISTINCT FROM (OLD.card_id,OLD.slot_id,OLD.plate_raw,OLD.plate_normalized,OLD.entry_at)
   AND NEW.revision=OLD.revision+1 AND NEW.recovery_reason IS NULL AND NEW.recovery_from_state IS NULL
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_devices WHERE owner_session_id=OLD.session_id)
   AND NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE session_id=OLD.session_id AND state='PENDING')
   AND EXISTS(SELECT 1 FROM sp_v3_ext.gate_recoveries v
    WHERE v.session_id=OLD.session_id AND v.gate_id='EXIT' AND v.state='CLOSED'
     AND v.disposition=CASE NEW.state WHEN 'ACTIVE' THEN 'RETRY_EXIT' ELSE 'COMPLETE_EXIT' END
     AND NEW.updated_at=v.closed_at
     AND ((NEW.state='ACTIVE' AND NEW.exit_at IS NULL) OR (NEW.state='COMPLETED' AND NEW.exit_at=v.closed_at))
     AND sp_v3_ext.exit_recovery_closure_valid(OLD.session_id,v.original_open_id)) THEN RETURN NEW;
  END IF;
  RAISE EXCEPTION 'EXIT recovery requires current ADMIN review and fresh CLOSED ACK' USING ERRCODE='23514';
 END IF;
"""
RECOVERY = """
 IF TG_OP='INSERT' AND NEW.disposition<>'ENTRY_PARKED' THEN
  IF NEW.state<>'WAITING_SENSOR' OR NEW.probe_sent_at IS NOT NULL OR NEW.sensor_event_id IS NOT NULL
   OR NEW.closed_event_id IS NOT NULL OR NEW.command_payload IS NOT NULL OR NEW.attempted_at IS NOT NULL
   OR NEW.publish_entered_at IS NOT NULL OR NEW.closed_at IS NOT NULL
   OR NEW.created_at<clock_timestamp()-interval '10 seconds' OR NEW.created_at>clock_timestamp()
   OR NEW.expires_at>NEW.created_at+interval '10 seconds'
   OR NOT sp_v3_ext.exit_recovery_current(NEW) THEN
   RAISE EXCEPTION 'EXIT recovery requires verified current held session' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
 END IF;
 IF TG_OP='UPDATE' THEN
  IF (NEW.disposition,NEW.card_verified,NEW.location_confirmed) IS DISTINCT FROM
     (OLD.disposition,OLD.card_verified,OLD.location_confirmed) THEN
   RAISE EXCEPTION 'Recovery disposition immutable' USING ERRCODE='23514';
  END IF;
  IF OLD.disposition<>'ENTRY_PARKED' AND NEW.state<>OLD.state AND NOT (
   (OLD.state='WAITING_SENSOR' AND NEW.state IN ('READY','ERROR','TIMEOUT')) OR
   (OLD.state='READY' AND NEW.state IN ('ATTEMPTED','TIMEOUT')) OR
   (OLD.state='ATTEMPTED' AND NEW.state IN ('CLOSED','ERROR','AMBIGUOUS')) OR
   (OLD.state='CLOSED' AND NEW.state='RESUMED')) THEN
   RAISE EXCEPTION 'Illegal EXIT recovery transition' USING ERRCODE='23514';
  END IF;
 END IF;
"""
PATCHES = {'sp_v3.gate_owner_guard': GATE, 'sp_v3.fix02_gate_chain_guard': GATE,
           'sp_v3.session_guard': SESSION, 'sp_v3_ext.gate_recovery_guard': RECOVERY}

def rewrite(name, body=None):
    connection = op.get_bind()
    source = connection.execute(text('select pg_get_functiondef(cast(:name as regprocedure))'),
                                {'name': name+'()'}).scalar_one()
    if body is not None:
        if START in source or 'BEGIN' not in source: raise RuntimeError('Unexpected guard definition: '+name)
        source = source.replace('BEGIN', 'BEGIN\n'+START+'\n'+body+'\n'+END, 1)
    else:
        source, count = re.subn(re.escape(START)+r'.*?'+re.escape(END), '', source, count=1, flags=re.S)
        if count!=1: raise RuntimeError('Missing EXIT recovery guard: '+name)
    connection.exec_driver_sql(source, execution_options={'no_parameters':True})

def upgrade():
    op.get_bind().exec_driver_sql((ROOT/'exit_recovery.sql').read_text(encoding='utf8'),execution_options={'no_parameters':True})
    for name, body in PATCHES.items(): rewrite(name, body)

def downgrade():
    op.execute("DO $$ BEGIN IF EXISTS(SELECT 1 FROM sp_v3_ext.gate_recoveries WHERE disposition<>'ENTRY_PARKED') THEN RAISE EXCEPTION 'Preserve EXIT recovery history before downgrade'; END IF; END $$")
    for name in PATCHES: rewrite(name)
    op.execute('DROP FUNCTION sp_v3_ext.exit_recovery_current(sp_v3_ext.gate_recoveries),sp_v3_ext.exit_recovery_closure_valid(uuid,uuid)')
    op.execute('ALTER TABLE sp_v3_ext.gate_recoveries DROP COLUMN disposition,DROP COLUMN card_verified,DROP COLUMN location_confirmed')
