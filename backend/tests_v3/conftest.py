import os
from uuid import uuid4
from datetime import datetime,timezone
import pytest
from sqlalchemy import text
from app.v3.database import Database
from app.v3.repository import Repository

@pytest.fixture
def pg(monkeypatch,request):
 url=os.getenv('SPV3_TEST_URL')
 if not url:pytest.skip('BLOCKED: isolated PostgreSQL URL not configured; not an application PASS')
 owner=Database(os.getenv('SPV3_OWNER_TEST_URL',url),app_role=False)
 owner.migrate('base');owner.migrate('head')
 monkeypatch.setenv('SPV3_TEST_INITIAL_OWNER','1')
 app=Database(url)
 # All existing write assertions now run as an authenticated ownership session.
 # The original crash test starts a new OS writer; the parent is only a reader.
 app.acquire_ownership()
 if request.node.originalname=='test_process_crash_fault_injection':
  import subprocess
  original_run=subprocess.run
  def child_writer_run(*args,**kwargs):
   # Explicit handoff after card setup and before the original child-process
   # crash probe. Parent subsequently observes only; assertions are unchanged.
   if kwargs.get('env',{}).get('P02_STAGE') in ('before_commit','after_commit','after_claim'):
    app.release_ownership()
   return original_run(*args,**kwargs)
  monkeypatch.setattr(subprocess,'run',child_writer_run)
 owner.after_migrate=app.rebind_existing_lease
 try:yield owner,app
 finally:app.dispose();owner.migrate('base');owner.dispose()

@pytest.fixture
def ready(pg):
 owner,app=pg;actor=uuid4();boot,connection=uuid4(),uuid4()
 with owner.engine.begin() as s:
  s.execute(text("INSERT INTO sp_v3.operator_users VALUES (:id,'test-admin','TEST_ONLY_NO_LOGIN','ADMIN',true,clock_timestamp())"),{'id':actor})
  s.execute(text("UPDATE sp_v3.devices SET state='ONLINE',boot_id=:boot,connection_id=:conn,mode_epoch=1,baseline_at=clock_timestamp()"),{'boot':boot,'conn':connection})
  s.execute(text("UPDATE sp_v3.parking_slots SET trusted=true,occupancy='EMPTY',received_at=clock_timestamp()"))
  s.execute(text("UPDATE sp_v3.gate_devices SET trusted=true,confirmed=true,state='CLOSED',confirmed_at=clock_timestamp()"))
 return owner,app,Repository(app),actor
