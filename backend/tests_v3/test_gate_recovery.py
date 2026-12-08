"""Real PostgreSQL, synthetic wire fixtures only. Wokwi acceptance is separate."""
import json, os, tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta
from uuid import UUID, uuid4
from concurrent.futures import ThreadPoolExecutor
import pytest, psycopg
from sqlalchemy import URL, select, text
from sqlalchemy.exc import DBAPIError
from app.v3.database import Database
from app.v3.extension import Extension, ExtensionError
from app.v3.gate_recovery import GateRecovery
from app.v3.gate_recovery_wire import PREFIX, decode_event
from app.v3.models import Device, GateDevice, GateCommand, ParkingSession, ParkingSlot, RuntimeState, DeviceEvent, SessionEvidence
from app.v3.repository import Repository
from app.v3.mqtt_wire import canonical
from tests_v3.test_postgres import card, new_session


@pytest.fixture
def recovery_case(request):
    config=os.getenv('SPV3_RECOVERY_OWNER_FILE')
    if not config:pytest.skip('Explicit isolated PostgreSQL owner fixture not configured')
    owner_secret=json.loads(Path(config).read_text(encoding='utf-8-sig'))
    runtime=json.loads(Path(os.environ['SPV3_RECOVERY_RUNTIME_FILE']).read_text(encoding='utf-8-sig'))
    assert owner_secret['host']=='127.0.0.1' and owner_secret['port']==55432
    name='spv3_test_recovery_'+uuid4().hex[:16]
    with psycopg.connect(**{**owner_secret,'dbname':'postgres'},autocommit=True) as ctl:
        assert Path(ctl.execute("select current_setting('data_directory')").fetchone()[0]).resolve()==(Path(config).parent/'host-pgdata').resolve()
        ctl.execute('CREATE DATABASE '+name)
    def url(user,password):return URL.create('postgresql+psycopg',username=user,password=password,host='127.0.0.1',port=55432,database=name).render_as_string(hide_password=False)
    owner=Database(url(owner_secret['user'],owner_secret['password']),app_role=False);owner.migrate('head')
    admin,operator=uuid4(),uuid4();now=datetime.now(timezone.utc)
    with owner.transaction() as s:
        for actor,role in [(admin,'ADMIN'),(operator,'OPERATOR')]:
            s.execute(text("insert into sp_v3.operator_users values(:id,:name,'FIXTURE_NO_LOGIN',:role,true,clock_timestamp())"),{'id':actor,'name':str(actor),'role':role})
        d=s.get(Device,'esp32-01');d.state='ONLINE';d.boot_id=uuid4();d.connection_id=uuid4();d.mode_epoch=1;d.last_seen=now;d.baseline_at=now
        for p in s.scalars(select(ParkingSlot)):p.occupancy='EMPTY';p.trusted=True;p.received_at=now
        for g in s.scalars(select(GateDevice)):g.state='CLOSED';g.trusted=True;g.confirmed=True
    app=Database(url('sp_v3_app',runtime['password']));app.acquire_ownership();repo=Repository(app)
    _,cid=card(repo,admin);sid=new_session(owner,admin,cid)
    opened=uuid4()
    with app.transaction() as s:
        r=s.get(RuntimeState,1);d=s.get(Device,'esp32-01');session=s.get(ParkingSession,sid)
        session.state='RESERVED';s.flush();session.state='ENTRY_PENDING';s.flush()
        g=s.get(GateDevice,'ENTRY');g.owner_session_id=sid;g.state='OPENING';g.confirmed=False;s.flush()
        cmd=GateCommand(command_id=opened,session_id=sid,gate_id='ENTRY',action='OPEN',state='PENDING',dispatch_state='READY',
            run_id=r.run_id,mode_epoch=d.mode_epoch,boot_id=d.boot_id,connection_id=d.connection_id,request_hash='a'*64,
            created_at=now-timedelta(seconds=40),deadline_at=now-timedelta(seconds=35))
        s.add(cmd);s.flush()
        timed_out=getattr(request,'param',None)=='TIMEOUT'
        cmd.state='TIMEOUT' if timed_out else 'CONFIRMED';cmd.dispatch_state='AMBIGUOUS' if timed_out else 'ACKED'
        cmd.ack_at=None if timed_out else now-timedelta(seconds=39);cmd.terminal_at=now-timedelta(seconds=35) if timed_out else cmd.ack_at
        cmd.error_code='ACK_TIMEOUT' if timed_out else None;s.flush()
        if not timed_out:
            event=uuid4();s.add(DeviceEvent(event_id=event,device_id='esp32-01',boot_id=d.boot_id,connection_id=d.connection_id,
                seq=1,topic='FIXTURE_ONLY_OPEN_ACK',payload_hash='b'*64,received_at=cmd.ack_at,outcome='ACCEPTED'));s.flush()
            s.add(SessionEvidence(event_id=event,session_id=sid,command_id=opened,gate_id='ENTRY',kind='OPEN_ACK',run_id=r.run_id,mode_epoch=d.mode_epoch,received_at=cmd.ack_at));s.flush()
        session.state='RECOVERY';session.recovery_from_state='ENTRY_PENDING';session.recovery_reason='ACK_TIMEOUT' if timed_out else 'SESSION_EVIDENCE_TIMEOUT';session.updated_at=now
        g.state='UNKNOWN' if timed_out else 'OPEN';g.confirmed=not timed_out;g.trusted=not timed_out
        p=s.get(ParkingSlot,'P01');p.occupancy='EMPTY' if timed_out else 'OCCUPIED'
    service=GateRecovery(Extension(app))
    try:yield owner,app,service,admin,operator,sid
    finally:app.dispose();owner.dispose()  # Preserve dedicated disposable fixture DB, never drop live data.


def request(case,**changes):
    owner,app,service,admin,operator,sid=case
    args=dict(actor=admin,request_id=uuid4(),sid=sid,revision=0,plate='51A12345',reason='Fixture: verified parked vehicle and open barrier',parked=True,open_confirmed=True)
    args.update(changes)
    return service.request(**args)


def event(probe,kind='OBSERVATION',**changes):
    value={k:v for k,v in probe.items() if k not in ('kind','slot_id','barrier_inspected','vehicle_parked_confirmed','issued_at','expires_at')}
    value.update(event_id=str(uuid4()),kind=kind,presence='CLEAR',safety='CLEAR',status='READY' if kind=='OBSERVATION' else 'CLOSED')
    value.update(changes)
    return PREFIX+'/gates/'+value['gate_id']+('/observation' if kind=='OBSERVATION' else '/ack'),canonical(value).encode()


def arm(case):
    service=case[2];result=request(case);rid=UUID(result.body['recovery_id']);probe=service.probe(rid)
    assert probe and service.probe(rid) is None
    return service,rid,probe


def test_review_close_ack_resumes_without_fake_rc2_passage(recovery_case):
    owner,app,service,admin,operator,sid=recovery_case
    service,rid,probe=arm(recovery_case)
    assert service.receive(*event(probe))==rid
    assert service.claim(rid) and service.claim(rid) is None
    assert service.claim(rid,enter=True) and service.claim(rid,enter=True) is None
    ack=event(probe,'ACK');service.receive(*ack);service.receive(*ack)
    with app.transaction() as s:
        session=s.get(ParkingSession,sid);gate=s.get(GateDevice,'ENTRY')
        assert session.state=='ACTIVE' and session.slot_id=='P01' and session.card_id is not None
        assert gate.state=='CLOSED' and gate.owner_session_id is None and gate.current_open_command_id is None
        assert s.scalar(text('select count(*) from sp_v3.session_evidence'))==1
        assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==1  # Original OPEN only; separate recovery ledger.
        assert s.scalar(text("select state from sp_v3_ext.gate_recoveries"))=='RESUMED'


@pytest.mark.parametrize('recovery_case',['TIMEOUT'],indirect=True)
def test_missing_open_ack_is_explained_without_authorizing_parked_recovery(recovery_case):
    _,app,service,_,_,sid=recovery_case
    checks=service.view()['entry_sessions']
    assert len(checks)==1 and checks[0]['session_id']==sid
    assert checks[0]['original_open_state']=='TIMEOUT' and checks[0]['original_open_error']=='ACK_TIMEOUT'
    assert checks[0]['open_acknowledged'] is False
    with pytest.raises(ExtensionError,match='RECOVERY_OWNER_MISMATCH'):
        request(recovery_case)
    with app.transaction() as s:
        assert s.get(ParkingSession,sid).state=='RECOVERY'
        assert s.get(GateDevice,'ENTRY').owner_session_id==sid
        assert s.scalar(text('select count(*) from sp_v3_ext.gate_recoveries'))==0
        assert s.scalar(text('select count(*) from sp_v3.session_evidence'))==0


def test_read_model_identifies_original_open_ack_without_starting_recovery(recovery_case):
    service=recovery_case[2]
    assert service.view()['entry_sessions'][0]['open_acknowledged'] is True
    assert service.view()['items']==[]


@pytest.mark.parametrize('field,value',[('safety','BLOCKED'),('safety','UNKNOWN'),('presence','ACTIVE'),('presence','UNKNOWN')])
def test_obstruction_or_unknown_never_authorizes_close(recovery_case,field,value):
    app,service,sid=recovery_case[1],recovery_case[2],recovery_case[-1]
    service,rid,probe=arm(recovery_case)
    assert service.receive(*event(probe,**{field:value})) is None
    assert service.claim(rid) is None
    with app.transaction() as s:
        assert s.get(GateDevice,'ENTRY').state=='OPEN' and s.get(ParkingSession,sid).state=='RECOVERY'
        assert s.scalar(text('select command_payload from sp_v3_ext.gate_recoveries')) is None


def test_wrong_context_premature_ack_and_duplicates_do_not_grant(recovery_case):
    service,rid,probe=arm(recovery_case)
    service.receive(*event(probe,connection_id=str(uuid4())))
    service.receive(*event(probe,'ACK'))
    assert service.claim(rid) is None
    obs=event(probe);assert service.receive(*obs)==rid;assert service.receive(*obs) is None
    service.claim(rid)
    service.receive(*event(probe,'ACK'))  # Claim is not publish entry.
    with recovery_case[1].transaction() as s:assert s.get(ParkingSession,recovery_case[-1]).state=='RECOVERY'
    service.claim(rid,enter=True)
    service.receive(*event(probe,'ACK',command_id=str(uuid4())))
    with recovery_case[1].transaction() as s:assert s.get(ParkingSession,recovery_case[-1]).state=='RECOVERY'


def test_review_permissions_revision_plate_and_idempotency(recovery_case):
    for changes in [dict(actor=recovery_case[4]),dict(revision=10),dict(plate='WRONG99'),dict(parked=False),dict(open_confirmed=False)]:
        with pytest.raises((ValueError,PermissionError)):request(recovery_case,**changes)
    rid=uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(lambda _:request(recovery_case,request_id=rid),range(2)))
    assert result[0]==result[1]
    assert len(recovery_case[2].view()['items'])==1
    assert request(recovery_case,request_id=rid,reason='Different review payload').status==409
    with pytest.raises(ExtensionError):request(recovery_case)


def test_restart_never_replays_an_attempt_or_releases_owner(recovery_case):
    service,rid,probe=arm(recovery_case);service.receive(*event(probe));service.claim(rid);service.claim(rid,enter=True)
    service.watchdog(restart=True)
    assert service.claim(rid) is None
    service.receive(*event(probe,'ACK'))
    assert service.view()['items'][0]['state']=='AMBIGUOUS'
    with recovery_case[1].transaction() as s:assert s.get(ParkingSession,recovery_case[-1]).state=='RECOVERY' and s.get(GateDevice,'ENTRY').owner_session_id is not None


def test_pooled_runtime_cannot_write_recovery_or_release_owner(recovery_case):
    owner,app,service,admin,operator,sid=recovery_case
    request(recovery_case)
    for statement in ["update sp_v3_ext.gate_recoveries set state='RESUMED'", "update sp_v3.gate_devices set owner_session_id=null where gate_id='ENTRY'"]:
        with pytest.raises(DBAPIError) as caught:
            with app.engine.begin() as connection:connection.execute(text(statement))
        assert caught.value.orig.sqlstate=='42501'
    with pytest.raises(DBAPIError):
        with app.transaction() as s:s.execute(text("update sp_v3.gate_devices set owner_session_id=null,state='CLOSED',confirmed=true where gate_id='ENTRY'"))


def test_wire_rejects_retained_qos0_topic_and_shape():
    with pytest.raises(ValueError):decode_event(PREFIX,b'{}',True,1)
    with pytest.raises(ValueError):decode_event(PREFIX,b'{}',False,0)


def test_authorization_expires_and_late_ack_keeps_hold(recovery_case):
    import time
    service,rid,probe=arm(recovery_case);service.receive(*event(probe))
    service.claim(rid);service.claim(rid,enter=True)
    time.sleep(5.1)
    service.watchdog();service.receive(*event(probe,'ACK'))
    assert service.view()['items'][0]['state']=='AMBIGUOUS'
    with recovery_case[1].transaction() as s:assert s.get(ParkingSession,recovery_case[-1]).state=='RECOVERY'


def test_lease_loss_fences_claim_without_reacquisition(recovery_case):
    owner,app,service,admin,operator,sid=recovery_case
    service,rid,probe=arm(recovery_case);service.receive(*event(probe))
    pid=app.ownership_pid
    with owner.engine.begin() as ctl:
        row=ctl.execute(text('select datname,usename from pg_stat_activity where pid=:id'),{'id':pid}).one()
        assert row.datname==app.url.database and row.usename=='sp_v3_app'
        assert ctl.scalar(text('select pg_terminate_backend(:id)'),{'id':pid})
    with pytest.raises((DBAPIError,PermissionError)):service.claim(rid)
    assert app.ownership_state=='LOST'
    with pytest.raises(PermissionError):app.acquire_ownership()
