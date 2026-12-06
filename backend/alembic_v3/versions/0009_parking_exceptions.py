"""Persist operator verification for exceptional parking workflows."""

from pathlib import Path

from alembic import op

revision = '0009_parking_exceptions'
down_revision = '0008_rfid_pool'
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / 'parking_exceptions.sql'
    op.get_bind().exec_driver_sql(
        source.read_text(encoding='utf-8'), execution_options={'no_parameters': True}
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM sp_v3_ext.exit_verifications)
               OR EXISTS (SELECT 1 FROM sp_v3_ext.slot_moves)
               OR EXISTS (SELECT 1 FROM sp_v3_ext.recovery_reviews) THEN
                RAISE EXCEPTION 'Parking verification history must be preserved before downgrade';
            END IF;
        END $$;
        DROP TRIGGER validate_session ON sp_v3.parking_sessions;
        DROP FUNCTION sp_v3.session_guard();
        ALTER FUNCTION sp_v3.rc2_session_guard() RENAME TO session_guard;
        CREATE TRIGGER validate_session BEFORE INSERT OR UPDATE ON sp_v3.parking_sessions
            FOR EACH ROW EXECUTE FUNCTION sp_v3.session_guard();
        DROP FUNCTION sp_v3.has_complete_evidence(uuid,text,text);
        ALTER FUNCTION sp_v3.qr_rfid_complete_evidence(uuid,text,text) RENAME TO has_complete_evidence;
        DROP TABLE sp_v3_ext.exit_verifications,sp_v3_ext.slot_moves,sp_v3_ext.recovery_reviews;
        DROP FUNCTION sp_v3_ext.current_crossing(uuid,text),sp_v3_ext.no_park_entry(uuid),
            sp_v3_ext.fresh_slots(text,text),sp_v3_ext.check_exit_verification();
    """)
