"""Add RFID inventory and keep existing personal bindings intact."""

from pathlib import Path

from alembic import op

revision = '0008_rfid_pool'
down_revision = '0007_qr_rfid'
branch_labels = None
depends_on = None


def upgrade():
    source = Path(__file__).resolve().parents[1] / 'rfid_pool.sql'
    op.get_bind().exec_driver_sql(
        source.read_text(encoding='utf-8'), execution_options={'no_parameters': True}
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM sp_v3_ext.pool_intakes)
               OR EXISTS (SELECT 1 FROM sp_v3_ext.pool_cards)
               OR EXISTS (SELECT 1 FROM sp_v3_ext.pool_assignments) THEN
                RAISE EXCEPTION 'RFID inventory history must be preserved before downgrade';
            END IF;
        END $$;
        DROP TRIGGER rfid_pool_assignment ON sp_v3.parking_sessions;
        DROP TRIGGER rfid_uid_unique ON sp_v3_ext.rfid_bindings;
        DROP TABLE sp_v3_ext.pool_assignments, sp_v3_ext.pool_cards, sp_v3_ext.pool_intakes;
        DROP FUNCTION sp_v3_ext.share_rfid_uid_registry(), sp_v3_ext.assign_pool_card(),
                      sp_v3_ext.check_pool_registration(), sp_v3_ext.check_pool_return();
    """)
