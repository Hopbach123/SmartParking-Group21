from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from uuid import uuid4,UUID
import sqlite3,json,hashlib
import pytest
from sqlalchemy import select,text,func,inspect
from sqlalchemy.exc import IntegrityError,DBAPIError
from app.v3.models import *
from app.v3.repository import Repository
from app.v3.archive import backup_v1,import_backup,inspect_backup,sha

pytestmark=pytest.mark.postgres
def count(db,model):
 with db.transaction() as s:return s.scalar(select(func.count()).select_from(model))
def card(repo,actor,n=1):
 token=__import__('base64').urlsafe_b64encode(bytes([n])*32).decode().rstrip('=')
 result=repo.register_card(actor,uuid4(),'Mock card '+str(n),token)
 assert result.status==201
 return token,UUID(result.body['card_id'])
def new_session(owner,actor,cid,plate='51A12345',slot='P01'):
 now=datetime.now(timezone.utc);sid=uuid4()
 with owner.transaction() as s:
  s.add(ParkingSession(session_id=sid,card_id=cid,slot_id=slot,plate_raw=plate,plate_normalized=plate,state='CREATED',recovery_from_state=None,recovery_reason=None,created_by=actor,created_at=now,updated_at=now,entry_at=None,exit_at=None,revision=0))
 return sid

def test_seed_exact_identities_unknown(pg):
 owner,app=pg
 with app.transaction() as s:
  slots=s.scalars(select(ParkingSlot)).all();gates=s.scalars(select(GateDevice)).all()
  assert {x.slot_id for x in slots}=={'P01','P02','P03','P04'}
  assert all(x.occupancy=='UNKNOWN'and not x.trusted for x in slots)
  assert {g.gate_id for g in gates}=={'ENTRY','EXIT'} and all(g.state=='UNKNOWN' for g in gates)
  assert s.scalar(text('SELECT current_user'))=='sp_v3_app'
def test_upgrade_downgrade_upgrade(pg):
 owner,app=pg;app.dispose();owner.migrate('base')
 assert 'sp_v3'not in inspect(owner.engine).get_schema_names()
 owner.migrate('head')
 assert len(inspect(owner.engine).get_table_names(schema='sp_v3'))==19
def test_orm_columns_match_migration(pg):
 owner,_=pg;ins=inspect(owner.engine)
 for table in Base.metadata.tables.values():assert set(table.columns.keys())=={c['name'] for c in ins.get_columns(table.name,schema='sp_v3')}
def test_app_role_cannot_delete_identity_or_update_audit(ready):
 owner,app,repo,actor=ready
 for sql in ("DELETE FROM sp_v3.parking_slots WHERE slot_id='P01'","UPDATE sp_v3.audit_logs SET outcome='tampered'","INSERT INTO sp_v3.gate_devices VALUES ('BAD','esp32-01','UNKNOWN',false,false,NULL,NULL,0)"):
  with pytest.raises(DBAPIError):
   with app.transaction() as s:s.execute(text(sql))
def test_two_requests_one_free_slot(ready):
 owner,app,repo,actor=ready;t1,_=card(repo,actor,1);t2,_=card(repo,actor,2)
 with owner.transaction() as s:s.execute(text("UPDATE sp_v3.parking_slots SET occupancy='OCCUPIED' WHERE slot_id<>'P01'"))
 with ThreadPoolExecutor(max_workers=2) as pool:
  results=list(pool.map(lambda pair:repo.reserve_entry(actor,uuid4(),pair[0],pair[1]),[('51A11111',t1),('51A22222',t2)]))
 assert sorted(r.status for r in results)==[202,409]
 assert count(app,ParkingSession)==count(app,Outbox)==count(app,GateCommand)==1
def test_card_and_plate_partial_unique(ready):
 owner,app,repo,actor=ready;_,c1=card(repo,actor,1);_,c2=card(repo,actor,2)
 new_session(owner,actor,c1)
 for cid,plate,slot in ((c1,'51A99999','P02'),(c2,'51A12345','P02'),(c2,'51A99999','P01')):
  with pytest.raises(IntegrityError) as e:new_session(owner,actor,cid,plate,slot)
  assert e.value.orig.sqlstate=='23505'
def test_recovery_retains_card_plate_slot(ready):
 owner,app,repo,actor=ready;_,c1=card(repo,actor,1);_,c2=card(repo,actor,2);sid=new_session(owner,actor,c1)
 with owner.transaction() as s:
  row=s.get(ParkingSession,sid);row.recovery_from_state=row.state;row.state='RECOVERY';row.recovery_reason='TEST_FAULT'
 with pytest.raises(IntegrityError):new_session(owner,actor,c2,'51A99999','P01')
 with pytest.raises(IntegrityError):new_session(owner,actor,c1,'51A99999','P02')
 with pytest.raises(IntegrityError):new_session(owner,actor,c2,'51A12345','P02')
def test_same_entry_id_replays_after_restart_no_extra_command(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);rid=uuid4()
 first=repo.reserve_entry(actor,rid,'51A-123.45',token);assert first.status==202
 repo.restart_recover()
 assert repo.reserve_entry(actor,rid,'51A12345',token)==first
 assert count(app,Outbox)==count(app,ParkingSession)==1
 assert repo.reserve_entry(actor,rid,'51A99999',token).status==409
def test_concurrent_same_id_one_effect(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);rid=uuid4()
 with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:repo.reserve_entry(actor,rid,'51A12345',token),range(12)))
 assert all(r==results[0] for r in results);assert results[0].status==202;assert count(app,GateCommand)==1
def test_card_receipt_lost_response_and_conflict(ready):
 owner,app,repo,actor=ready;rid=uuid4();token='A'*43
 lost=repo.register_card(actor,rid,' A ',token)
 assert repo.register_card(actor,rid,'A',token)==lost
 assert 'card_token'not in json.dumps(lost.body) and token not in json.dumps(lost.body)
 assert repo.register_card(actor,rid,'B',token).status==409;assert count(app,Card)==1
def test_rollback_after_reservation_and_before_commit(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor)
 def fail(stage):raise RuntimeError('INJECTED_ROLLBACK')
 before=count(app,IdempotencyRecord)
 with pytest.raises(RuntimeError):repo.reserve_entry(actor,uuid4(),'51A12345',token,fault=fail)
 assert count(app,ParkingSession)==count(app,GateCommand)==count(app,Outbox)==0
 assert count(app,IdempotencyRecord)==before
def test_rollback_card_creation(ready):
 owner,app,repo,actor=ready
 with pytest.raises(RuntimeError):repo.register_card(actor,uuid4(),'A','A'*43,fault=lambda _:(_ for _ in ()).throw(RuntimeError('INJECTED')))
 assert count(app,Card)==count(app,IdempotencyRecord)==count(app,AuditLog)==0
def test_deny_is_durable_audit_and_cache(ready):
 owner,app,repo,actor=ready;token,cid=card(repo,actor);rid=uuid4()
 with owner.transaction() as s:s.get(Card,cid).status='BLOCKED'
 result=repo.reserve_entry(actor,rid,'51A12345',token);assert result.status==403
 with owner.transaction() as s:s.get(Card,cid).status='ACTIVE'
 assert repo.reserve_entry(actor,rid,'51A12345',token)==result
 assert count(app,GateCommand)==0
def test_outbox_ready_suppressed_after_restart(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);r=repo.reserve_entry(actor,uuid4(),'51A12345',token);cid=UUID(r.body['command_id'])
 repo.restart_recover()
 with app.transaction() as s:
  assert s.get(GateCommand,cid).state=='TIMEOUT'
  assert s.scalar(select(Outbox.state))=='SUPPRESSED'
  assert s.scalar(select(ParkingSession.state))=='RECOVERY'
 assert repo.claim_outbox(cid)is None
def test_outbox_attempted_is_once_and_restart_ambiguous(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);r=repo.reserve_entry(actor,uuid4(),'51A12345',token);cid=UUID(r.body['command_id'])
 assert repo.claim_outbox(cid)['action']=='OPEN';assert repo.claim_outbox(cid)is None
 repo.restart_recover()
 with app.transaction() as s:assert s.scalar(select(Outbox.state))=='AMBIGUOUS'
 assert repo.claim_outbox(cid)is None
def test_committed_ack_not_downgraded_by_restart(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);r=repo.reserve_entry(actor,uuid4(),'51A12345',token);cid=UUID(r.body['command_id'])
 with owner.transaction() as s:
  cmd=s.get(GateCommand,cid);cmd.state='CONFIRMED';cmd.ack_at=cmd.created_at+timedelta(milliseconds=500);cmd.terminal_at=cmd.ack_at;cmd.dispatch_state='ACKED'
  s.scalar(select(Outbox)).state='ACKED'
 repo.restart_recover()
 with app.transaction() as s:assert s.get(GateCommand,cid).state=='CONFIRMED';assert s.scalar(select(Outbox.state))=='ACKED'
def test_incomplete_evidence_cannot_activate_or_complete(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);r=repo.reserve_entry(actor,uuid4(),'51A12345',token);sid=UUID(r.body['session_id'])
 with pytest.raises(IntegrityError):
  with app.transaction() as s:row=s.get(ParkingSession,sid);row.state='ACTIVE';row.entry_at=datetime.now(timezone.utc)
 repo.restart_recover()
 with pytest.raises(IntegrityError):
  with app.transaction() as s:row=s.get(ParkingSession,sid);row.state='COMPLETED';row.exit_at=datetime.now(timezone.utc)
def test_archive_copy_counts_hash_repeat_import(ready,tmp_path):
 from app.database import Database as SQLiteV1
 owner,app,repo,actor=ready;source=tmp_path/'fixture-v1.sqlite3';SQLiteV1(source).initialize();before=sha(source)
 backup=tmp_path/'backup.sqlite3';manifest=backup_v1(source,backup)
 assert manifest['backup_sha256']==sha(backup);assert manifest['tables']['parking_slots']['row_count']==4
 assert sha(source)==before
 first=import_backup(app,backup);second=import_backup(app,backup)
 assert first==second and first['parking_sessions_created']==0
 assert count(app,LegacyEvent)==sum(v['row_count'] for v in manifest['tables'].values())
 assert count(app,ParkingSession)==0


@pytest.mark.parametrize('conflict', ['slot','card','plate'])
def test_concurrent_database_unique_constraints(ready,conflict):
 from threading import Barrier
 owner,app,repo,actor=ready;_,c1=card(repo,actor,1);_,c2=card(repo,actor,2)
 barrier=Barrier(2)
 def insert(i):
  barrier.wait(timeout=5)
  try:
   new_session(owner,actor,c1 if i==0 or conflict=='card' else c2,
    '51A11111' if i==0 or conflict=='plate' else '51A22222',
    'P01' if i==0 or conflict=='slot' else 'P02')
   return 'committed'
  except IntegrityError as e:return e.orig.sqlstate
 with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(insert,[0,1]))
 assert sorted(results)==['23505','committed']
 assert count(app,ParkingSession)==1

def test_rollback_after_all_writes_before_commit(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);before=count(app,AuditLog)
 def fail(stage):
  if stage=='before_commit':raise RuntimeError('INJECTED_BEFORE_COMMIT')
 with pytest.raises(RuntimeError):repo.reserve_entry(actor,uuid4(),'51A12345',token,fault=fail)
 assert count(app,ParkingSession)==count(app,Outbox)==count(app,GateCommand)==0
 assert count(app,AuditLog)==before
 with app.transaction() as s:assert s.get(GateDevice,'ENTRY').owner_session_id is None

def test_pending_command_timeout_does_not_release_session(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);result=repo.reserve_entry(actor,uuid4(),'51A12345',token)
 cid=UUID(result.body['command_id'])
 with owner.transaction() as s:
  cmd=s.get(GateCommand,cid);cmd.state='TIMEOUT';cmd.terminal_at=datetime.now(timezone.utc);cmd.error_code='ACK_TIMEOUT'
 assert repo.claim_outbox(cid) is None
 assert count(app,ParkingSession)==1
 with app.transaction() as s:assert s.scalar(select(ParkingSession.state))=='ENTRY_PENDING'

@pytest.mark.parametrize('attempted', [False, True])
def test_watchdog_timeout_is_one_terminal_command_update(ready, attempted):
 import time
 from app.v3.ingestion import Ingestion
 owner,app,repo,actor=ready
 token,_=card(repo,actor)
 result=repo.reserve_entry(actor,uuid4(),'51A12345',token)
 cid=UUID(result.body['command_id'])
 if attempted:assert repo.claim_outbox(cid)
 with app.transaction() as s:
  deadline=s.get(GateCommand,cid).deadline_at
 time.sleep(max(0,(deadline-datetime.now(timezone.utc)).total_seconds())+.05)
 assert Ingestion(app).watchdog()
 with app.transaction() as s:
  cmd=s.get(GateCommand,cid)
  session=s.get(ParkingSession,cmd.session_id)
  gate=s.get(GateDevice,'ENTRY')
  outbox=s.scalar(select(Outbox).where(Outbox.command_id==cid))
  expected='AMBIGUOUS' if attempted else 'SUPPRESSED'
  assert (cmd.state,cmd.dispatch_state,outbox.state)==('TIMEOUT',expected,expected)
  assert (session.state,session.recovery_reason)==('RECOVERY','ACK_TIMEOUT')
  assert gate.owner_session_id==session.session_id
 assert app.ownership_state=='ACTIVE'
 assert not Ingestion(app).watchdog()
 assert repo.claim_outbox(cid) is None

def test_full_parking_does_not_allocate_card_slot_or_command(ready):
 owner,app,repo,actor=ready
 token,_=card(repo,actor)
 with owner.transaction() as s:
  for slot in s.scalars(select(ParkingSlot)):
   slot.occupancy='OCCUPIED'
 result=repo.reserve_entry(actor,uuid4(),'51A12345',token)
 assert result.status==409
 assert result.body['error']['code']=='PARKING_CAPACITY_EXHAUSTED'
 assert count(app,ParkingSession)==count(app,GateCommand)==count(app,Outbox)==0

def test_pool_migrations_preserve_existing_reserved_session(ready):
 owner,app,repo,actor=ready
 owner.migrate('0007_qr_rfid',downgrade=True)
 token,cid=card(repo,actor)
 result=repo.reserve_entry(actor,uuid4(),'51A12345',token)
 assert result.status==202
 sid=UUID(result.body['session_id'])
 command=UUID(result.body['command_id'])
 with app.transaction() as s:
  before=s.execute(text('select row_to_json(s) from sp_v3.parking_sessions s where session_id=:id'),{'id':sid}).scalar_one()
  outbox=s.execute(text('select row_to_json(o) from sp_v3.outbox o where command_id=:id'),{'id':command}).scalar_one()
 owner.migrate('head')
 with app.transaction() as s:
  after=s.execute(text('select row_to_json(s) from sp_v3.parking_sessions s where session_id=:id'),{'id':sid}).scalar_one()
  assert before==after
  assert outbox==s.execute(text('select row_to_json(o) from sp_v3.outbox o where command_id=:id'),{'id':command}).scalar_one()
  assert s.get(Card,cid).status=='ACTIVE'
  assert s.get(GateDevice,'ENTRY').owner_session_id==sid
  assert s.scalar(text('select count(*) from sp_v3_ext.pool_cards'))==0

def test_late_ack_rejected_after_restart(ready):
 owner,app,repo,actor=ready;token,_=card(repo,actor);r=repo.reserve_entry(actor,uuid4(),'51A12345',token)
 repo.restart_recover()
 with pytest.raises(IntegrityError):
  with owner.transaction() as s:
   cmd=s.get(GateCommand,UUID(r.body['command_id']));cmd.state='CONFIRMED';cmd.ack_at=datetime.now(timezone.utc)


@pytest.mark.parametrize('stage', ['before_commit','after_commit','after_claim'])
def test_process_crash_fault_injection(ready,stage):
 import os,subprocess,sys
 owner,app,repo,actor=ready;token,_=card(repo,actor)
 env=os.environ.copy();env.update(P02_ACTOR=str(actor),P02_TOKEN=token,P02_STAGE=stage)
 script="""
import os
from uuid import uuid4,UUID
from app.v3.database import Database
from app.v3.repository import Repository
db=Database(os.environ['SPV3_TEST_URL']);repo=Repository(db)
def fault(stage):
 if stage=='before_commit' and os.environ['P02_STAGE']=='before_commit':os._exit(73)
r=repo.reserve_entry(os.environ['P02_ACTOR'],uuid4(),'51A12345',os.environ['P02_TOKEN'],fault=fault)
assert r.status==202
if os.environ['P02_STAGE']=='after_claim':assert repo.claim_outbox(UUID(r.body['command_id']))
os._exit(73)
"""
 child=subprocess.run([sys.executable,'-B','-c',script],env=env,capture_output=True,text=True,timeout=30)
 assert child.returncode==73,child.stderr
 if stage=='before_commit':
  assert count(app,ParkingSession)==count(app,GateCommand)==count(app,Outbox)==0
 else:
  # A fresh engine/connection reads durable rows after the actual child process died.
  from app.v3.database import Database
  fresh=Database(os.environ['SPV3_TEST_URL'])
  try:
   Repository(fresh).restart_recover()
   with fresh.transaction() as db:
    assert db.scalar(select(Outbox.state))==('SUPPRESSED' if stage=='after_commit' else 'AMBIGUOUS')
    assert db.scalar(select(ParkingSession.state))=='RECOVERY'
    assert db.scalar(select(GateCommand.state))=='TIMEOUT'
  finally:fresh.dispose()
