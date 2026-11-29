"""Authoritative transaction and lease share the actual PostgreSQL session."""
from pathlib import Path
from alembic import op
revision='0006_leased_session'
down_revision='0005_session_fencing'
branch_labels=None
depends_on=None
def upgrade():
 op.get_bind().exec_driver_sql((Path(__file__).resolve().parents[1]/'leased_session_only.sql').read_text(),execution_options={'no_parameters':True})
def downgrade():
 old=(Path(__file__).resolve().parents[1]/'lease_fencing.sql').read_text()
 fn=old[old.index('CREATE FUNCTION sp_v3.require_writer()'):old.index('CREATE FUNCTION sp_v3.claim_writer()')]
 op.get_bind().exec_driver_sql(fn.replace('CREATE FUNCTION','CREATE OR REPLACE FUNCTION',1),execution_options={'no_parameters':True})
 op.execute('GRANT EXECUTE ON FUNCTION sp_v3.authorize_delegate(integer) TO sp_v3_app')
 op.execute("""DO $$ DECLARE t record; BEGIN FOR t IN SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='sp_v3' LOOP
 EXECUTE format('CREATE CONSTRAINT TRIGGER zz_writer_commit AFTER INSERT OR UPDATE OR DELETE ON sp_v3.%I DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (session_user = ''sp_v3_app'') EXECUTE FUNCTION sp_v3.guard_writer_commit()',t.tablename); END LOOP; END $$""")
