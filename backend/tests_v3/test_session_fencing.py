from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from app.v3.database import Database

pytestmark=pytest.mark.postgres

def test_current_owner_and_delegated_actual_session(ready):
 owner,app,repo,actor=ready
 with app.transaction() as s:
  assert s.scalar(text('select current_user'))=='sp_v3_app'
  s.execute(text('update sp_v3.runtime_state set revision=revision+1'))
  assert s.scalar(text('select pg_backend_pid()'))!=app.ownership_pid

@pytest.mark.parametrize('spoof',[
 "select set_config('spv3.writer_pid','1',false)",
 "select set_config('spv3.writer_generation','999999',false)",
 "select set_config('spv3.owner_token','pretend-new-owner',false)",
])
def test_unregistered_raw_session_cannot_spoof_authority(ready,spoof):
 app=ready[1]
 with pytest.raises(DBAPIError,match='WRITER_FENCED') as exc:
  with app.engine.begin() as c:
   c.execute(text(spoof));c.execute(text('update sp_v3.runtime_state set revision=revision+1'))
 assert exc.value.orig.sqlstate=='42501'

def test_runtime_cannot_register_self_or_replace_owner_metadata(ready):
 app=ready[1]
 for query in ["select sp_v3.authorize_delegate(pg_backend_pid())",
               'update sp_v3.runtime_state set writer_pid=pg_backend_pid()',
               "update sp_v3.runtime_state set writer_delegates='{}'::jsonb"]:
  with pytest.raises(DBAPIError):
   with app.engine.begin() as c:c.execute(text(query))

def test_second_owner_cannot_acquire_while_live(ready):
 app=ready[1];other=Database(app.url)
 try:
  with pytest.raises(DBAPIError):other.acquire_ownership()
  assert other.ownership_state=='LOST'
 finally:other.dispose()

def test_lease_loss_before_write_and_cleanup_are_fail_closed(ready):
 owner,app,repo,actor=ready;pid=app.ownership_pid
 with owner.engine.begin() as c:
  assert c.scalar(text('select pg_terminate_backend(:pid)'),{'pid':pid})
 with pytest.raises(Exception):
  with app.transaction() as s:s.execute(text('update sp_v3.runtime_state set revision=revision+1'))
 assert app.ownership_state=='LOST'
 with pytest.raises(PermissionError):app.acquire_ownership()
 app.release_ownership() # dead connection cleanup must not throw

def test_lease_loss_during_transaction_rejected_at_commit(ready):
 owner,app,repo,actor=ready
 with pytest.raises(DBAPIError,match='WRITER_FENCED'):
  with app.transaction() as s:
   s.execute(text('update sp_v3.runtime_state set revision=12345'))
   with owner.engine.begin() as c:c.execute(text('select pg_terminate_backend(:pid)'),{'pid':app.ownership_pid})
 with owner.engine.connect() as c:assert c.scalar(text('select revision from sp_v3.runtime_state'))!=12345

def test_replacement_fences_old_registered_connection(ready):
 owner,app,repo,actor=ready
 with app.transaction() as s:old_pid=s.scalar(text('select pg_backend_pid()'))
 with owner.engine.begin() as c:c.execute(text('select pg_terminate_backend(:pid)'),{'pid':app.ownership_pid})
 second=Database(app.url)
 try:
  second.acquire_ownership()
  with second.transaction() as s:s.execute(text('update sp_v3.runtime_state set revision=revision+1'))
  with pytest.raises(DBAPIError,match='WRITER_FENCED'):
   with app.engine.begin() as c:c.execute(text('update sp_v3.runtime_state set revision=revision+1'))
 finally:second.dispose()
