"""Owner-approved, explicitly reviewed CLOSE recovery; preserve all RC2 history."""
from pathlib import Path
from alembic import op

revision = '0010_gate_recovery'
down_revision = '0009_parking_exceptions'
branch_labels = depends_on = None
ROOT = Path(__file__).resolve().parents[1]


def source_function(filename, name):
    source = (ROOT / filename).read_text(encoding='utf8')
    start = source.index('CREATE FUNCTION '+name+'(')
    return source[start:source.index('END $$;', start)+len('END $$;')].replace('CREATE FUNCTION ', 'CREATE OR REPLACE FUNCTION ', 1)


def upgrade():
    op.get_bind().exec_driver_sql((ROOT/'gate_recovery.sql').read_text(encoding='utf8'), execution_options={'no_parameters': True})
    ordinary = source_function('guards.sql', 'sp_v3.gate_owner_guard')
    ordinary = ordinary.replace("NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id=NEW.gate_id AND session_id=OLD.owner_session_id AND action='CLOSE' AND state='CONFIRMED')",
        "(NOT EXISTS(SELECT 1 FROM sp_v3.gate_commands WHERE gate_id=NEW.gate_id AND session_id=OLD.owner_session_id AND action='CLOSE' AND state='CONFIRMED') AND NOT sp_v3_ext.recovery_closure_valid(OLD.owner_session_id,OLD.gate_id,OLD.current_open_command_id))")
    chain = source_function('fix02_current_chain.sql', 'sp_v3.fix02_gate_chain_guard')
    chain = chain.replace('BEGIN', """BEGIN
 IF OLD.owner_session_id IS NOT NULL AND NEW.owner_session_id IS NULL
  AND NEW.state='CLOSED' AND NEW.confirmed AND NEW.trusted
  AND sp_v3_ext.recovery_closure_valid(OLD.owner_session_id,OLD.gate_id,OLD.current_open_command_id) THEN
  NEW.current_open_command_id=NULL; RETURN NEW;
 END IF;""", 1)
    session = source_function('parking_exceptions.sql', 'sp_v3.session_guard')
    session = session.replace("valid_resume := OLD.recovery_from_state='ACTIVE'", """valid_resume := (
                  OLD.recovery_from_state='ENTRY_PENDING' AND NEW.slot_id=OLD.slot_id
                  AND NEW.revision=OLD.revision+1 AND EXISTS(
                   SELECT 1 FROM sp_v3_ext.gate_recoveries v
                   JOIN sp_v3.parking_slots p ON p.slot_id=OLD.slot_id AND p.trusted AND p.occupancy='OCCUPIED'
                   JOIN sp_v3.gate_devices g ON g.gate_id=v.gate_id AND g.state='CLOSED' AND g.confirmed AND g.trusted
                   WHERE v.session_id=OLD.session_id AND v.state='CLOSED' AND g.owner_session_id IS NULL
                    AND NEW.entry_at=v.closed_at AND p.received_at>clock_timestamp()-interval '30 seconds'
                    AND sp_v3_ext.recovery_closure_valid(OLD.session_id,v.gate_id,v.original_open_id)
                  )) OR OLD.recovery_from_state='ACTIVE'""")
    for sql in [ordinary, chain, session]:
        op.get_bind().exec_driver_sql(sql, execution_options={'no_parameters': True})


def downgrade():
    op.execute("DO $$ BEGIN IF EXISTS(SELECT 1 FROM sp_v3_ext.gate_recoveries) THEN RAISE EXCEPTION 'Preserve recovery history before downgrade'; END IF; END $$")
    for filename, name in [('guards.sql','sp_v3.gate_owner_guard'),('fix02_current_chain.sql','sp_v3.fix02_gate_chain_guard'),('parking_exceptions.sql','sp_v3.session_guard')]:
        op.get_bind().exec_driver_sql(source_function(filename,name), execution_options={'no_parameters': True})
    op.execute('DROP TABLE sp_v3_ext.gate_recoveries,sp_v3_ext.gate_recovery_events CASCADE')
    op.execute('DROP FUNCTION sp_v3_ext.recovery_closure_valid(uuid,text,uuid),sp_v3_ext.gate_recovery_guard()')
