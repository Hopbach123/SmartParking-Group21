"""Synthetic backend contract fixtures, NOT Wokwi runtime or device evidence."""
import sys,json,secrets,hashlib,os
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
from app.v3.rfid_pool import RFIDPool
from app.v3.parking_exceptions import ParkingExceptions
import threading
from types import SimpleNamespace

def main():
 import argparse
 p=argparse.ArgumentParser()
 p.add_argument('--run',required=True);p.add_argument('--evidence',type=Path,required=True)
 p.add_argument('--owner-file',type=Path,default=os.getenv('SPV3_OWNER_FILE'))
 p.add_argument('--runtime-file',type=Path,default=os.getenv('SPV3_RUNTIME_FILE'))
 group=p.add_mutually_exclusive_group()
 group.add_argument('--two-cards',action='store_true');group.add_argument('--pool',action='store_true')
 a=p.parse_args()
 if not a.owner_file or not a.runtime_file:p.error('provide --owner-file and --runtime-file or the corresponding SPV3 environment variables')
 if not a.run.isascii() or not a.run.isalnum() or len(a.run)>40:p.error('run requires 1–40 ASCII alphanumeric characters')
 a.evidence.mkdir(parents=True,exist_ok=False)
 credentials=a.owner_file
 c=json.loads(credentials.read_text(encoding='utf-8-sig'));runtime=json.loads(a.runtime_file.read_text(encoding='utf-8-sig'));dbname='spv3_test_ext_'+a.run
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
 if a.two_cards or a.pool:
  try:
   results=(pool_workflow if a.pool else two_cards)(db,ext,sim,actor,published,dispatch)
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
 assert ext.view()['enrollments'][0]['reader_ready'] is False
 _,outcome=event('rfid-entry','ENROLLMENT_ARMED',challenge=challenge['challenge_id']);assert outcome=='ENROLLMENT_ARMED'
 assert ext.view()['enrollments'][0]['reader_ready'] is True
 with db.transaction() as tx:
  tx.execute(text("update sp_v3_ext.enrollments set challenge_expires_at=clock_timestamp()-interval '1 second' where enrollment_id=:id"),{'id':UUID(e['enrollment_id'])})
 assert ext.view()['enrollments'][0]['reader_ready'] is False
 previous_challenge=challenge['challenge_id']
 challenge=ext.challenge(actor,UUID(e['enrollment_id']),'rfid-entry')
 _,outcome=event('rfid-entry','ENROLLMENT_ARMED',challenge=previous_challenge);assert outcome=='REJECTED'
 assert ext.view()['enrollments'][0]['reader_ready'] is False
 _,outcome=event('rfid-entry','ENROLLMENT_ARMED',challenge=challenge['challenge_id']);assert outcome=='ENROLLMENT_ARMED'
 v,outcome=event('rfid-entry','RFID_READ',challenge=challenge['challenge_id']);assert outcome=='ENROLLMENT_READ'
 expired_read=UUID(v['event_id'])
 expired_revision=ext.view()['enrollments'][0]['revision']
 with db.transaction() as tx:
  tx.execute(text("update sp_v3_ext.enrollments set challenge_expires_at=clock_timestamp()-interval '1 millisecond' where enrollment_id=:id"),{'id':UUID(e['enrollment_id'])})
 try:
  ext.bind(actor,UUID(e['enrollment_id']),expired_read,expired_revision)
  raise AssertionError('expired reader challenge accepted')
 except ExtensionError as error:
  assert str(error)=='READER_EVIDENCE_REQUIRED'
 challenge=ext.challenge(actor,UUID(e['enrollment_id']),'rfid-entry')
 _,outcome=event('rfid-entry','ENROLLMENT_ARMED',challenge=challenge['challenge_id']);assert outcome=='ENROLLMENT_ARMED'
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


def pool_workflow(db, ext, sim, actor, published, dispatch):
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy.exc import DBAPIError

    pool = RFIDPool(ext)
    exceptions = ParkingExceptions(ext)
    seq = 0
    generations = {'rfid-entry': 0, 'rfid-exit': 0}
    uid_one = hashlib.sha256(b'fixture-card-1').hexdigest()
    uid_two = hashlib.sha256(b'fixture-card-2').hexdigest()

    def send(reader, kind, *, arrival=None, challenge=None, uid=None):
        nonlocal seq
        if kind == 'ARRIVAL_ON':
            generations[reader] += 1
        seq += 1
        event = dict(schema_version='qr-rfid-arrival/1', event_id=str(uuid4()),
                     device_id='esp32-01', boot_id=sim.boot_id, connection_id=sim.connection_id,
                     run_id=sim.run_id, mode_epoch=sim.mode_epoch, seq=seq, kind=kind,
                     reader_id=reader, arrival_id=str(arrival) if arrival else None,
                     generation=generations[reader] if arrival else 0,
                     uid_digest=uid, challenge_id=str(challenge) if challenge else None)
        result = ext.receive(PREFIX+'/readers/'+reader+'/events', json.dumps(event).encode())
        return UUID(event['event_id']), result

    def denied(code, callback):
        try:
            callback()
        except ExtensionError as error:
            assert str(error) == code, str(error)
        else:
            raise AssertionError(code + ' was accepted')

    def record(uid, label):
        challenge = UUID(pool.arm(actor, 'rfid-entry', label)['challenge_id'])
        wrong, result = send('rfid-exit', 'RFID_READ', challenge=challenge, uid=uid)
        assert result == 'REJECTED'
        denied('READER_EVIDENCE_REQUIRED', lambda: pool.register(actor, uuid4(), challenge, wrong))
        before_ack, result = send('rfid-entry', 'RFID_READ', challenge=challenge, uid=uid)
        assert result == 'ENROLLMENT_READ'
        denied('READER_EVIDENCE_REQUIRED', lambda: pool.register(actor, uuid4(), challenge, before_ack))
        _, result = send('rfid-entry', 'ENROLLMENT_ARMED', challenge=challenge)
        assert result == 'ENROLLMENT_ARMED'
        event, result = send('rfid-entry', 'RFID_READ', challenge=challenge, uid=uid)
        assert result == 'ENROLLMENT_READ'
        request = uuid4()
        receipt = pool.register(actor, request, challenge, event)
        assert receipt.status == 201 and pool.register(actor, request, challenge, event) == receipt
        return UUID(receipt.body['card_id'])

    def current(reader, uid=None):
        arrival = uuid4()
        assert send(reader, 'ARRIVAL_ON', arrival=arrival)[1] == 'ARRIVAL_ACCEPTED'
        event = None
        if uid:
            event, outcome = send(reader, 'RFID_READ', arrival=arrival, uid=uid)
            assert outcome == 'ARRIVAL_READ'
        row = next(a for a in ext.view()['arrivals'] if a['arrival_id'] == arrival)
        return arrival, row['revision'], event

    def authorize(data, plate, request=None):
        arrival, revision, event = data
        return ext.authorize(actor, arrival, request or uuid4(), revision, event, plate)

    def cross(gate, receipt):
        assert receipt.status == 202, receipt.body
        dispatch(UUID(receipt.body['command_id']))
        sim.passage(gate, 'ENTERED')
        sim.passage(gate, 'CLEARED')
        return UUID(receipt.body['session_id']), receipt.body['assigned_slot']

    def session(sid):
        with db.transaction() as tx:
            return tx.execute(text('select * from sp_v3.parking_sessions where session_id=:sid'),
                              {'sid': sid}).mappings().one()

    def card_state(card):
        return next(c['state'] for c in pool.inventory() if c['card_id'] == card)

    card_one, card_two = record(uid_one, 'Thẻ luân chuyển 01'), record(uid_two, 'Thẻ luân chuyển 02')
    assert card_state(card_one) == 'AVAILABLE'
    challenge = UUID(pool.arm(actor, 'rfid-entry', 'Thẻ trùng')['challenge_id'])
    send('rfid-entry', 'ENROLLMENT_ARMED', challenge=challenge)
    event, _ = send('rfid-entry', 'RFID_READ', challenge=challenge, uid=uid_one)
    denied('RFID_ALREADY_BOUND', lambda: pool.register(actor, uuid4(), challenge, event))
    try:
        with db.engine.begin() as pooled:
            pooled.execute(text("update sp_v3_ext.pool_cards set state='BLOCKED' where card_id=:id"), {'id': card_one})
        raise AssertionError('inventory allowed pooled writes')
    except DBAPIError as error:
        assert error.orig.sqlstate == '42501'

    first = current('rfid-entry', uid_one)
    request = uuid4()
    with ThreadPoolExecutor(max_workers=2) as workers:
        pair = list(workers.map(lambda _: authorize(first, '51A12345', request), range(2)))
    assert pair[0] == pair[1]
    sid_one, slot_one = cross('ENTRY', pair[0])
    assert card_state(card_one) == 'IN_USE'
    denied('CARD_RETURN_NOT_READY', lambda: pool.update(actor, uuid4(), card_one, 'RETURN', sid_one, ''))
    send('rfid-entry', 'ARRIVAL_OFF', arrival=first[0])
    sim.slot(slot_one, True, 'ENTRY')
    assert session(sid_one)['state'] == 'ACTIVE'

    second = current('rfid-entry', uid_two)
    sid_two, slot_two = cross('ENTRY', authorize(second, '51A67890'))
    assert slot_one != slot_two
    send('rfid-entry', 'ARRIVAL_OFF', arrival=second[0])
    wrong_slot = next(p for p in ('P01','P02','P03','P04') if p not in (slot_one,slot_two))
    sim.slot(wrong_slot, True)
    sim.slot(slot_two, False)
    assert session(sid_two)['state'] == 'ENTRY_PENDING'
    moved = exceptions.update_session(actor, uuid4(), sid_two, session(sid_two)['revision'],
                                      'MOVE_SLOT', '51A67890', 'Fixture verified wrong slot', wrong_slot)
    assert moved.body['state'] == 'ACTIVE' and moved.body['slot_id'] == wrong_slot
    sim.slot(wrong_slot, False)
    sim.slot(slot_two, True)
    moved = exceptions.update_session(actor, uuid4(), sid_two, session(sid_two)['revision'],
                                      'MOVE_SLOT', '51A67890', 'Fixture verified relocation', slot_two)
    assert moved.body['slot_id'] == slot_two and moved.body['card_id'] == str(card_two)

    sim.slot(slot_one, False)
    assert session(sid_one)['state'] == 'ACTIVE'
    exit_one = current('rfid-exit', uid_one)
    denied('CARD_OR_PLATE_MISMATCH', lambda: authorize(exit_one, '51A67890'))
    cross('EXIT', authorize(exit_one, '51A12345'))
    send('rfid-exit', 'ARRIVAL_OFF', arrival=exit_one[0])
    assert card_state(card_one) == 'RETURN_PENDING' and session(sid_two)['state'] == 'ACTIVE'
    premature = current('rfid-entry', uid_one)
    denied('CARD_RETURN_PENDING', lambda: authorize(premature, '51A54321'))
    assert pool.update(actor, uuid4(), card_one, 'RETURN', sid_one, '').body['state'] == 'AVAILABLE'
    sid_reused, slot_reused = cross('ENTRY', authorize(premature, '51A54321'))
    send('rfid-entry', 'ARRIVAL_OFF', arrival=premature[0])
    sim.slot(slot_reused, False)
    assert session(sid_reused)['state'] == 'ENTRY_PENDING'
    no_park = current('rfid-exit', uid_one)
    cross('EXIT', authorize(no_park, '51A54321'))
    send('rfid-exit', 'ARRIVAL_OFF', arrival=no_park[0])
    assert session(sid_reused)['state'] == 'COMPLETED' and card_state(card_one) == 'RETURN_PENDING'
    assert pool.update(actor, uuid4(), card_one, 'RETURN', sid_reused, '').status == 200

    sim.slot(slot_two, False)
    lost = current('rfid-exit')
    result = exceptions.lost_exit(actor, uuid4(), lost[0], lost[1], sid_two, '51A67890', 'Fixture verified registration')
    cross('EXIT', result)
    send('rfid-exit', 'ARRIVAL_OFF', arrival=lost[0])
    assert session(sid_two)['state'] == 'COMPLETED' and card_state(card_two) == 'LOST'
    assert len(pool.history(card_one)['sessions']) == 2
    assert len(published) == 12
    return dict(fixture_type='ISOLATED_POSTGRES_BACKEND_CONTRACT', network_publishes=0,
                migration_round_trip=True, pool_registration_requires_reader_ack=True, wrong_reader_denied=True,
                duplicate_uid_denied=True, pooled_dml_fenced=True, idempotent_entry=True, two_distinct_slots=True,
                return_requires_completed=True, return_required_before_reuse=True, reused_with_new_plate=True,
                wrong_slot_and_relocation=True, no_park_exit_without_occupied=True, lost_card_verified_exit=True,
                all_completed=[str(sid_one), str(sid_reused), str(sid_two)])


if __name__=='__main__':main()
