"""Option A: lease identity and transactional fencing; no wire changes."""
from pathlib import Path
from alembic import op
revision='0005_session_fencing'
down_revision='0004_boot_retirement'
branch_labels=None
depends_on=None
def upgrade():
 op.get_bind().exec_driver_sql((Path(__file__).resolve().parents[1]/'lease_fencing.sql').read_text(),execution_options={'no_parameters':True})
def downgrade():
 op.execute("""DO $$ DECLARE t record; BEGIN FOR t IN SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='sp_v3' LOOP
 EXECUTE format('DROP TRIGGER a0_writer_guard ON sp_v3.%I',t.tablename);
 EXECUTE format('DROP TRIGGER zz_writer_commit ON sp_v3.%I',t.tablename); END LOOP; END $$""")
 op.execute('DROP TRIGGER aa_dispatch_authority ON sp_v3.outbox')
 op.execute('DROP TRIGGER aa_writer_fields ON sp_v3.runtime_state')
 for f in ['enter_publish(uuid)','stamp_outbox_authority()','protect_writer_fields()','guard_writer_commit()','guard_writer()','authorize_delegate(integer)','claim_writer()','require_writer()']:
  op.execute('DROP FUNCTION sp_v3.'+f)
 op.execute('ALTER TABLE sp_v3.outbox DROP COLUMN authorized_generation, DROP COLUMN publish_entered_at')
 op.execute('ALTER TABLE sp_v3.runtime_state DROP COLUMN writer_pid,DROP COLUMN writer_started,DROP COLUMN writer_generation,DROP COLUMN writer_delegates')
