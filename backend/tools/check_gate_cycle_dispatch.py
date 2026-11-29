"""Synthetic backend contract fixtures, NOT Wokwi runtime or device evidence."""
import sys,json,secrets,hashlib
from pathlib import Path
from uuid import uuid4,UUID
import psycopg
from sqlalchemy import URL,text
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'backend'))
from app.v3.database import Database
from app.v3.extension import Extension,ExtensionError,context
from app.v3.extension_wire import PREFIX
from app.v3.ingestion import Ingestion
from app.v3.simulator import Simulator
from app.v3.repository import Repository
from app.v3.parking import ParkingRepository
from app.v3.mqtt_runtime import BackendTransport
import threading
from types import SimpleNamespace

def main():
 import argparse
 p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--evidence',type=Path,required=True);p.add_argument('--two-cards',action='store_true');a=p.parse_args();a.evidence.mkdir(parents=True,exist_ok=False)
 credentials=Path(r'C:\Users\Admin\Documents\Codex\2026-10-18\files-mentioned-by-the-user-codex\work\p02\host-pg.secret.json')
 c=json.loads(credentials.read_text(encoding='utf-8-sig'));runtime=json.loads(Path(r'C:\Users\Admin\AppData\Local\Temp\spv3-fix02-runtime-20261108-r01.secret.json').read_text());dbname='spv3_test_ext_'+a.run
 assert a.run.isalnum() and c['host']=='127.0.0.1' and c['port']==55432
 with psycopg.connect(**{**c,'dbname':'postgres'},autocommit=True) as ctl:
  assert Path(ctl.execute("show data_directory").fetchone()[0]).resolve()==(credentials.parent/'host-pgdata').resolve()
  ctl.execute('CREATE DATABASE '+dbname)
 def url(user,password):return URL.create('postgresql+psycopg',username=user,password=password,host=c['host'],port=c['port'],database=dbname).render_as_string(hide_password=False)
 owner=Database(url(c['user'],c['password']),app_role=False);owner.migrate('head');owner.migrate('0006_leased_session',downgrade=True);owner.migrate('head')
 actor=uuid4()
 with owner.engine.begin() as ctl:ctl.execute(text("insert into sp_v3.operator_users values(:id,'ext-admin','unused','ADMIN',true,clock_timestamp())"),{'id':actor})
 db=Database(url('sp_v3_app',runtime['password']));db.acquire_ownership();ext=Extension(db);ing=Ingestion(db);repo=Repository(db)
 def receive(topic,payload,*args):
  result=ing.receive(topic,payload)
  if result.get('resync'):sim.resync(result['resync'])
  for command in result.get('commands',[]):dispatch(UUID(command))
 sim=Simulator(receive)
 published=[];failures=[]
 class CaptureClient:
  def publish(self,topic,payload,qos,retain):
   assert qos==1 and retain is False
   published.append((topic,json.loads(payload)))
   return SimpleNamespace(rc=0)
 transport=object.__new__(BackendTransport)
 transport.database=db;transport.repo=repo;transport.connected=threading.Event();transport.connected.set()
 transport.stopped=threading.Event();transport.errors=[];transport.dispatch_lock=threading.Lock()
 transport.before_publish_entry=None;transport.client=CaptureClient()
 original_lost=db.lose_ownership
 def capture_failure():
  error=sys.exc_info()[1]
  failures.append({'type':type(error).__name__,'code':getattr(getattr(error,'orig',None),'sqlstate',None),'detail':str(error) if isinstance(error,(TypeError,ValueError,KeyError)) else 'omitted'})
  original_lost()
 db.lose_ownership=capture_failure
 def dispatch(cid):
  count=len(published)
  assert transport.dispatch(cid),failures
  assert len(published)==count+1
  assert sim.command(published[-1][1])=='APPLIED'
 sim.heartbeat()
 if a.two_cards:
  try:
   results=two_cards(db,ext,sim,actor,published,dispatch)
   (a.evidence/'results.json').write_text(json.dumps(results,indent=2))
   print(json.dumps(results))
  finally:
   db.dispose()
   owner.dispose()
  return
 e=ext.enrollment(actor,uuid4(),'Blue card','51A12345');ext.claim(UUID(e['enrollment_id']),e['claim_token'])
 with db.transaction() as tx:
  assert tx.scalar(text('select count(*) from sp_v3_ext.arrivals'))==0
  assert tx.scalar(text('select count(*) from sp_v3.cards'))==0
  assert tx.scalar(text('select count(*) from sp_v3.parking_sessions'))==0
 try:ext.claim(UUID(e['enrollment_id']),e['claim_token']);raise AssertionError('claim replay accepted')
 except ExtensionError:pass
 uid=hashlib.sha256(bytes([1,2,3,4])).hexdigest();seq=0
 generations={};current_generations={}
 def event(reader,kind,arrival=None,challenge=None,generation=None):
  nonlocal seq
  if kind=='ARRIVAL_ON':generations[reader]=generations.get(reader,0)+1;current_generations[str(arrival)]=generations[reader]
  if generation is None:generation=current_generations.get(str(arrival),0)
  seq+=1
  v=dict(schema_version='qr-rfid-arrival/1',event_id=str(uuid4()),device_id='esp32-01',boot_id=sim.boot_id,connection_id=sim.connection_id,run_id=sim.run_id,mode_epoch=sim.mode_epoch,seq=seq,kind=kind,reader_id=reader,arrival_id=str(arrival) if arrival else None,generation=generation,uid_digest=uid if kind=='RFID_READ' else None,challenge_id=challenge)
  result=ext.receive(PREFIX+'/readers/'+reader+'/events',json.dumps(v).encode());return v,result
 challenge=ext.challenge(actor,UUID(e['enrollment_id']),'rfid-entry')
 v,outcome=event('rfid-entry','RFID_READ',challenge=challenge['challenge_id']);assert outcome=='ENROLLMENT_READ'
 view=ext.view();enrollment=view['enrollments'][0]
 card=ext.bind(actor,UUID(e['enrollment_id']),UUID(v['event_id']),enrollment['revision']);assert card['state']=='BOUND'
 with db.transaction() as tx:
  assert tx.scalar(text('select count(*) from sp_v3_ext.arrivals'))==0
  assert tx.scalar(text('select count(*) from sp_v3.parking_sessions'))==0
 assert ext.bind(actor,UUID(e['enrollment_id']),UUID(v['event_id']),enrollment['revision'])==card
 try:ext.bind(actor,UUID(e['enrollment_id']),UUID(v['event_id']),enrollment['revision'],uuid4());raise AssertionError('second bind accepted')
 except ExtensionError:pass
 # Exercise expiry and wrong-reader/off conditions before the main vehicle.
 cancelled=uuid4();on,_=event('rfid-entry','ARRIVAL_ON',cancelled)
 assert ext.receive(PREFIX+'/readers/rfid-entry/events',json.dumps(on).encode())=='DUPLICATE'
 wrong,outcome=event('rfid-exit','RFID_READ',cancelled);assert outcome=='REJECTED'
 valid,_=event('rfid-entry','RFID_READ',cancelled)
 arrival=next(x for x in ext.view()['arrivals'] if x['arrival_id']==cancelled)
 event('rfid-entry','ARRIVAL_OFF',cancelled)
 try:ext.authorize(actor,cancelled,uuid4(),arrival['revision'],valid['event_id'],'51A12345');raise AssertionError('OFF authorized')
 except ExtensionError:pass
 expired=uuid4();event('rfid-entry','ARRIVAL_ON',expired);read,_=event('rfid-entry','RFID_READ',expired)
 arrival=next(x for x in ext.view()['arrivals'] if x['arrival_id']==expired)
 with owner.engine.begin() as ctl:ctl.execute(text("update sp_v3_ext.arrivals set expires_at=clock_timestamp()-interval '1 second' where arrival_id=:id"),{'id':expired})
 try:ext.authorize(actor,expired,uuid4(),arrival['revision'],read['event_id'],'51A12345');raise AssertionError('expired arrival authorized')
 except ExtensionError:pass
 event('rfid-entry','ARRIVAL_OFF',expired)
 aid=uuid4();event('rfid-entry','ARRIVAL_ON',aid);read,_=event('rfid-entry','RFID_READ',aid)
 arrival=next(x for x in ext.view()['arrivals'] if x['arrival_id']==aid)
 from concurrent.futures import ThreadPoolExecutor
 def confirm():
  try:return ext.authorize(actor,aid,uuid4(),arrival['revision'],read['event_id'],'51A12345')
  except ExtensionError:return None
 with ThreadPoolExecutor(max_workers=2) as pool:contenders=list(pool.map(lambda _:confirm(),range(2)))
 assert sum(x is not None and x.status==202 for x in contenders)==1
 assert sum(x is None for x in contenders)==1
 entry=next(x for x in contenders if x is not None);assert entry.status==202,entry.body
 cid=UUID(entry.body['command_id']);dispatch(cid)
 with db.transaction() as tx:
  assert tx.scalar(text("select count(*) from sp_v3.gate_commands where action='CLOSE'"))==0
  assert tx.scalar(text("select state from sp_v3.gate_commands where command_id=:id"),{'id':cid})=='CONFIRMED'
 sim.passage('ENTRY','ENTERED')
 with db.transaction() as tx:assert tx.scalar(text("select count(*) from sp_v3.gate_commands where action='CLOSE'"))==0
 sim.passage('ENTRY','CLEARED')
 wrong_slot=next(slot for slot in ('P01','P02','P03','P04') if slot!=entry.body['assigned_slot'])
 sim.slot(wrong_slot,True)
 with db.transaction() as s:
  assert s.scalar(text('select state from sp_v3.parking_sessions where session_id=:id'),{'id':UUID(entry.body['session_id'])})=='ENTRY_PENDING'
  assert s.scalar(text("select count(*) from sp_v3.alerts where code='SENSOR_MISMATCH' and entity_id=:slot"),{'slot':wrong_slot})>0
 sim.slot(wrong_slot,False);sim.slot(entry.body['assigned_slot'],True,'ENTRY')
 sid=UUID(entry.body['session_id'])
 with db.transaction() as s:assert s.scalar(text('select state from sp_v3.parking_sessions where session_id=:id'),{'id':sid})=='ACTIVE'
 sim.slot(entry.body['assigned_slot'],False)
 with db.transaction() as s:
  assert s.scalar(text('select state from sp_v3.parking_sessions where session_id=:id'),{'id':sid})=='ACTIVE'
  assert s.scalar(text('select sp_v3_ext.valid_departure(:sid,false)'),{'sid':sid})
  assert s.scalar(text("select count(*) from sp_v3.parking_sessions where slot_id=:slot and state='ACTIVE'"),{'slot':entry.body['assigned_slot']})==1
 event('rfid-entry','ARRIVAL_OFF',aid)
 exit_aid=uuid4();event('rfid-exit','ARRIVAL_ON',exit_aid);read,_=event('rfid-exit','RFID_READ',exit_aid)
 arrival=next(x for x in ext.view()['arrivals'] if x['arrival_id']==exit_aid)
 try:
  ext.authorize(actor,exit_aid,uuid4(),arrival['revision'],read['event_id'],'51A99999')
  raise AssertionError('wrong EXIT plate authorized')
 except ExtensionError as error:assert str(error)=='CARD_OR_PLATE_MISMATCH'
 original_uid=uid;uid=hashlib.sha256(bytes([9,9,9,9])).hexdigest()
 wrong_read,_=event('rfid-exit','RFID_READ',exit_aid)
 wrong_arrival=next(x for x in ext.view()['arrivals'] if x['arrival_id']==exit_aid)
 try:
  ext.authorize(actor,exit_aid,uuid4(),wrong_arrival['revision'],wrong_read['event_id'],'51A12345')
  raise AssertionError('unknown EXIT RFID authorized')
 except ExtensionError as error:assert str(error)=='CARD_OR_PLATE_MISMATCH'
 with db.transaction() as tx:assert tx.scalar(text("select count(*) from sp_v3.gate_commands where gate_id='EXIT'"))==0
 uid=original_uid;read,_=event('rfid-exit','RFID_READ',exit_aid)
 arrival=next(x for x in ext.view()['arrivals'] if x['arrival_id']==exit_aid)
 result=ext.authorize(actor,exit_aid,uuid4(),arrival['revision'],read['event_id'],'51A12345');assert result.status==202,result.body
 # Direct SQL cannot complete on EMPTY alone, without current EXIT evidence.
 from sqlalchemy.exc import IntegrityError,DBAPIError
 try:
  with db.transaction() as s:s.execute(text("update sp_v3.parking_sessions set state='COMPLETED',exit_at=clock_timestamp() where session_id=:id"),{'id':sid})
  raise AssertionError('completed on slot EMPTY alone')
 except IntegrityError:pass
 try:
  with db.engine.begin() as pooled:pooled.execute(text("update sp_v3_ext.arrivals set revision=revision+1 where arrival_id=:id"),{'id':exit_aid})
  raise AssertionError('pooled extension write accepted')
 except DBAPIError as error:assert error.orig.sqlstate=='42501'
 dispatch(UUID(result.body['command_id']));sim.passage('EXIT','ENTERED');sim.passage('EXIT','CLEARED')
 with db.transaction() as s:assert s.scalar(text('select state from sp_v3.parking_sessions where session_id=:id'),{'id':sid})=='COMPLETED'
 results={'fixture_type':'SYNTHETIC_BACKEND_CONTRACT_NOT_WOKWI','migration_upgrade_downgrade_upgrade':'PASS','enrollment_bind':'PASS','claim_replay_denied':'PASS','bind_retry_and_conflict':'PASS','wrong_reader_OFF_expired_arrival':'PASS','direct_SQL_complete_without_exit_denied':'PASS','pooled_extension_DML_fenced':'PASS','arrival_entry_exit':'PASS','slot_departure_before_exit':'PASS','ENTRY_ACTIVE':'PASS','EXIT_COMPLETED':'PASS','session_id':str(sid)}
 # Recovery of an unfinished next vehicle must retain its gate owner.
 next_entry=ParkingRepository(db).reserve_entry(actor,uuid4(),'51A12345',None,_verified_card_id=UUID(card['card_id']))
 assert next_entry.status==202,next_entry.body
 recovery_sid=UUID(next_entry.body['session_id'])
 repo.restart_recover()
 with db.transaction() as tx:
  assert tx.scalar(text('select state from sp_v3.parking_sessions where session_id=:id'),{'id':recovery_sid})=='RECOVERY'
  assert tx.scalar(text("select owner_session_id from sp_v3.gate_devices where gate_id='ENTRY'"))==recovery_sid
  before_commands=tx.scalar(text('select count(*) from sp_v3.gate_commands'))
 denied=ParkingRepository(db).reserve_entry(actor,uuid4(),'51A12345',None,_verified_card_id=UUID(card['card_id']))
 assert denied.status!=202
 with db.transaction() as tx:
  assert tx.scalar(text('select count(*) from sp_v3.gate_commands'))==before_commands
  assert tx.scalar(text("select owner_session_id from sp_v3.gate_devices where gate_id='ENTRY'"))==recovery_sid
 results.update(open_ACK_alone_no_CLOSE='PASS',ENTERED_alone_no_CLOSE='PASS',EXIT_wrong_card_and_plate_no_command='PASS',actual_BackendTransport_dispatch='PASS',network_publishes=0,claim_and_bind_do_not_create_arrival_or_session='PASS',recovery_retains_owner_and_blocks_new_open='PASS')
 (a.evidence/'results.json').write_text(json.dumps(results,indent=2));print(json.dumps(results));db.dispose();owner.dispose()
def two_cards(db, ext, sim, actor, published, dispatch):
    seq = 0
    generations = {}

    def event(reader, kind, arrival=None, uid=None, challenge=None):
        nonlocal seq
        if kind == 'ARRIVAL_ON':
            generations[reader] = generations.get(reader, 0) + 1
        seq += 1
        payload = dict(schema_version='qr-rfid-arrival/1', event_id=str(uuid4()),
                       device_id='esp32-01', boot_id=sim.boot_id, connection_id=sim.connection_id,
                       run_id=sim.run_id, mode_epoch=sim.mode_epoch, seq=seq, kind=kind,
                       reader_id=reader, arrival_id=str(arrival) if arrival else None,
                       generation=generations[reader] if arrival else 0,
                       uid_digest=uid, challenge_id=challenge)
        outcome = ext.receive(f'{PREFIX}/readers/{reader}/events', json.dumps(payload).encode())
        return payload['event_id'], outcome

    def authorize(reader, arrival, uid, plate):
        read, _ = event(reader, 'RFID_READ', arrival, uid)
        row = next(row for row in ext.view()['arrivals'] if row['arrival_id'] == arrival)
        return ext.authorize(actor, arrival, uuid4(), row['revision'], read, plate)

    def state(session):
        with db.transaction() as tx:
            return tx.scalar(text('select state from sp_v3.parking_sessions where session_id=:id'),
                             {'id': session})

    def cross(gate, result):
        assert result.status == 202, result.body
        start = len(published)
        dispatch(UUID(result.body['command_id']))
        sim.passage(gate, 'ENTERED')
        assert [payload['action'] for _, payload in published[start:]] == ['OPEN']
        sim.passage(gate, 'CLEARED')
        assert [payload['action'] for _, payload in published[start:]] == ['OPEN', 'CLOSE']
        with db.transaction() as tx:
            stored = tx.execute(text('select state,owner_session_id from sp_v3.gate_devices where gate_id=:gate'),
                                {'gate': gate}).one()
            assert tuple(stored) == ('CLOSED', None), stored

    fixtures = [('51A12345', bytes([1, 2, 3, 4])), ('51A67890', bytes([5, 6, 7, 8]))]
    cars = []
    for plate, raw_uid in fixtures:
        uid = hashlib.sha256(raw_uid).hexdigest()
        enrollment = ext.enrollment(actor, uuid4(), f'Demo {plate}', plate)
        eid = UUID(enrollment['enrollment_id'])
        ext.claim(eid, enrollment['claim_token'])
        challenge = ext.challenge(actor, eid, 'rfid-entry')
        read, outcome = event('rfid-entry', 'RFID_READ', uid=uid, challenge=challenge['challenge_id'])
        assert outcome == 'ENROLLMENT_READ', outcome
        row = next(row for row in ext.view()['enrollments'] if str(row['enrollment_id']) == str(eid))
        assert ext.bind(actor, eid, UUID(read), row['revision'])['state'] == 'BOUND'
        arrival = uuid4()
        event('rfid-entry', 'ARRIVAL_ON', arrival)
        result = authorize('rfid-entry', arrival, uid, plate)
        cross('ENTRY', result)
        slot = result.body['assigned_slot']
        session = UUID(result.body['session_id'])
        sim.slot(slot, True, 'ENTRY')
        assert state(session) == 'ACTIVE'
        event('rfid-entry', 'ARRIVAL_OFF', arrival)
        cars.append((plate, uid, slot, session))

    assert cars[0][2] != cars[1][2]
    assert [state(car[3]) for car in cars] == ['ACTIVE', 'ACTIVE']
    for index, (plate, uid, slot, session) in enumerate(cars):
        sim.slot(slot, False)
        assert state(session) == 'ACTIVE'
        with db.transaction() as tx:
            assert tx.scalar(text('select sp_v3_ext.valid_departure(:id,false)'), {'id': session})
        arrival = uuid4()
        event('rfid-exit', 'ARRIVAL_ON', arrival)
        if index == 0:
            before = len(published)
            try:
                authorize('rfid-exit', arrival, cars[1][1], plate)
                raise AssertionError('other bound RFID authorized EXIT')
            except ExtensionError as error:
                assert str(error) == 'CARD_OR_PLATE_MISMATCH'
            assert len(published) == before
            with db.transaction() as tx:
                assert tx.scalar(text("select count(*) from sp_v3.gate_commands where gate_id='EXIT'")) == 0
        cross('EXIT', authorize('rfid-exit', arrival, uid, plate))
        assert state(session) == 'COMPLETED'
        if index == 0:
            assert state(cars[1][3]) == 'ACTIVE'
        event('rfid-exit', 'ARRIVAL_OFF', arrival)
    assert len(published) == 8
    return dict(fixture_type='SYNTHETIC_BACKEND_CONTRACT_NOT_WOKWI', network_publishes=0,
                both_active_in_distinct_slots=True, wrong_bound_card_denied=True,
                first_exit_keeps_second_active=True, automatic_close_after_clear=4,
                sessions=[dict(plate=car[0], slot=car[2], state=state(car[3])) for car in cars])


if __name__=='__main__':main()
