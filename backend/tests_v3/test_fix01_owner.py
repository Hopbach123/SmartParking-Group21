"""P02-FIX01 tests. All events are explicit DB fixtures, never MQTT."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from threading import Barrier
from uuid import UUID, uuid4
import pytest
from sqlalchemy import select, text, func
from sqlalchemy.exc import IntegrityError, DBAPIError
from app.v3.models import (Device, DeviceEvent, GateCommand, GateDevice,
                          ParkingSession, RuntimeState, SessionEvidence)
from tests_v3.test_postgres import card, new_session

pytestmark=pytest.mark.postgres

def pending_session(ready, index=1):
    owner, app, repo, actor=ready
    _, cid=card(repo,actor,index)
    sid=new_session(owner,actor,cid,'51A'+str(index)*5,'P0'+str(index))
    with app.transaction() as s:
        row=s.get(ParkingSession,sid);row.state='RESERVED';s.flush()
        row.state='ENTRY_PENDING'
    return sid

def command(app,sid,gate='ENTRY',action='OPEN',parent=None,clear=None):
    with app.transaction() as s:
        control=s.scalar(select(RuntimeState).with_for_update())
        device=s.get(Device,'esp32-01');now=s.scalar(text('select clock_timestamp()'))
        cid=uuid4()
        s.add(GateCommand(command_id=cid,gate_id=gate,session_id=sid,action=action,
             state='PENDING',dispatch_state='READY',terminal_at=None,
             run_id=control.run_id,mode_epoch=device.mode_epoch,boot_id=device.boot_id,
             connection_id=device.connection_id,request_hash='b'*64,
             parent_open_command_id=parent,clear_event_id=clear,created_at=now,
             deadline_at=now+timedelta(seconds=5),ack_at=None,error_code=None))
    return cid

def acquire(app,sid,gate='ENTRY'):
    with app.transaction() as s:
        row=s.get(GateDevice,gate);row.owner_session_id=sid
        row.state='OPENING';row.confirmed=False

def confirm(app,cid):
    with app.transaction() as s:
        cmd=s.get(GateCommand,cid);cmd.state='CONFIRMED'
        cmd.ack_at=cmd.created_at+timedelta(milliseconds=1)
        cmd.terminal_at=cmd.ack_at;cmd.dispatch_state='ACKED'

def evidence(app,cid,kind):
    with app.transaction() as s:
        s.scalar(select(RuntimeState).with_for_update())
        cmd=s.get(GateCommand,cid);eid=uuid4();now=datetime.now(timezone.utc)
        seq=s.scalar(select(func.coalesce(func.max(DeviceEvent.seq),0)))+1
        s.add(DeviceEvent(event_id=eid,device_id='esp32-01',boot_id=cmd.boot_id,
            connection_id=cmd.connection_id,seq=seq,topic='FIXTURE_ONLY',
            payload_hash='c'*64,received_at=now,outcome='ACCEPTED'))
        s.flush()
        s.add(SessionEvidence(event_id=eid,session_id=cmd.session_id,command_id=cid,
            gate_id=cmd.gate_id,kind=kind,run_id=cmd.run_id,mode_epoch=cmd.mode_epoch,
            received_at=now))
    return eid

def cycle(app,sid,gate='ENTRY'):
    acquire(app,sid,gate);opened=command(app,sid,gate);confirm(app,opened)
    evidence(app,opened,'OPEN_ACK');evidence(app,opened,'ENTERED')
    cleared=evidence(app,opened,'CLEARED')
    closed=command(app,sid,gate,'CLOSE',opened,cleared);confirm(app,closed)
    evidence(app,closed,'CLOSE_ACK')
    with app.transaction() as s:
        row=s.get(GateDevice,gate);row.state='CLOSED';row.confirmed=True
        row.owner_session_id=None
    # Sensor evidence can be later than CLOSE/owner release per RC2.
    evidence(app,opened,'SLOT_OCCUPIED' if gate=='ENTRY' else 'SLOT_EMPTY')
    with app.transaction() as s:
        row=s.get(ParkingSession,sid)
        if gate=='ENTRY':row.state='ACTIVE';row.entry_at=datetime.now(timezone.utc)
        else:row.state='COMPLETED';row.exit_at=datetime.now(timezone.utc)
    return opened,closed

def exit_pending(ready,index=1):
    sid=pending_session(ready,index);app=ready[1];cycle(app,sid)
    with app.transaction() as s:s.get(ParkingSession,sid).state='EXIT_PENDING'
    return sid

def inject_wrong_owner(owner,sid,gate):
    # Test-owner corruption injection only; app role cannot disable this trigger.
    with owner.engine.begin() as c:
        c.execute(text('ALTER TABLE sp_v3.gate_devices DISABLE TRIGGER validate_gate_owner'))
        c.execute(text('UPDATE sp_v3.gate_devices SET owner_session_id=:sid WHERE gate_id=:gate'),{'sid':sid,'gate':gate})
        c.execute(text('ALTER TABLE sp_v3.gate_devices ENABLE TRIGGER validate_gate_owner'))

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
def test_open_wrong_owner_direct_application_sql(ready,gate):
    owner,app,repo,actor=ready
    a=pending_session(ready,1) if gate=='ENTRY' else exit_pending(ready,1)
    b=pending_session(ready,2) if gate=='ENTRY' else exit_pending(ready,2)
    acquire(app,a,gate)
    with pytest.raises(IntegrityError,match='FIX01 command gate owner mismatch'):
        command(app,b,gate)

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
@pytest.mark.parametrize('path',['CLOSE','ACK_UPDATE','ACK_EVIDENCE','DISPATCH_UPDATE'])
def test_wrong_owner_other_write_paths(ready,gate,path):
    owner,app,repo,actor=ready
    sid=pending_session(ready,1) if gate=='ENTRY' else exit_pending(ready,1)
    other=pending_session(ready,2)
    acquire(app,sid,gate);cid=command(app,sid,gate)
    if path in ('CLOSE','ACK_EVIDENCE'):
        confirm(app,cid)
        if path=='CLOSE':
            evidence(app,cid,'OPEN_ACK');evidence(app,cid,'ENTERED')
            clear=evidence(app,cid,'CLEARED')
    inject_wrong_owner(owner,other,gate)
    with pytest.raises(IntegrityError,match='FIX01 .*gate owner mismatch'):
        if path=='CLOSE':command(app,sid,gate,'CLOSE',cid,clear)
        elif path=='ACK_UPDATE':confirm(app,cid)
        elif path=='ACK_EVIDENCE':evidence(app,cid,'OPEN_ACK')
        else:
            with app.transaction() as s:s.get(GateCommand,cid).dispatch_state='ATTEMPTED'

def test_positive_entry_exit_complete_storage_fsm(ready):
    owner,app,repo,actor=ready;sid=pending_session(ready)
    cycle(app,sid)
    with app.transaction() as s:
        assert s.get(ParkingSession,sid).state=='ACTIVE'
        assert s.get(GateDevice,'ENTRY').owner_session_id is None
        s.get(ParkingSession,sid).state='EXIT_PENDING'
    cycle(app,sid,'EXIT')
    with app.transaction() as s:
        assert s.get(ParkingSession,sid).state=='COMPLETED'
        assert s.get(GateDevice,'EXIT').owner_session_id is None

def test_two_gates_independent_pending_and_ack(ready):
    owner,app,repo,actor=ready
    exiting=exit_pending(ready,1);entering=pending_session(ready,2)
    acquire(app,exiting,'EXIT');acquire(app,entering,'ENTRY')
    entry=command(app,entering,'ENTRY');exit=command(app,exiting,'EXIT')
    confirm(app,entry);evidence(app,entry,'OPEN_ACK')
    with app.transaction() as s:assert s.get(GateCommand,exit).state=='PENDING'
    confirm(app,exit);evidence(app,exit,'OPEN_ACK')

def test_concurrent_owner_claim_is_serialized_without_deadlock(ready):
    owner,app,repo,actor=ready;a=pending_session(ready,1);b=pending_session(ready,2)
    barrier=Barrier(2)
    def claim(sid):
        barrier.wait(timeout=10)
        try:
            with app.transaction() as s:
                s.execute(text("SET LOCAL lock_timeout='5s'"))
                s.execute(text("SET LOCAL statement_timeout='8s'"))
                s.execute(text("UPDATE sp_v3.gate_devices SET owner_session_id=:sid WHERE gate_id='ENTRY'"),{'sid':sid})
            return 'OK'
        except IntegrityError as e:return e.orig.sqlstate
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(claim,[a,b]))
    assert sorted(results)==['23514','OK']
    with app.transaction() as s:assert s.get(GateDevice,'ENTRY').owner_session_id in (a,b)

def test_application_role_cannot_disable_integrity_guards(ready):
    app=ready[1]
    for sql in ['ALTER TABLE sp_v3.gate_commands DISABLE TRIGGER aa_fix01_command_owner',
                "SET LOCAL session_replication_role='replica'"]:
        with pytest.raises(DBAPIError):
            with app.transaction() as s:s.execute(text(sql))

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
def test_close_ack_wrong_owner_rejected(ready,gate):
    owner,app,repo,actor=ready
    sid=pending_session(ready,1) if gate=='ENTRY' else exit_pending(ready,1)
    other=pending_session(ready,2)
    acquire(app,sid,gate);opened=command(app,sid,gate);confirm(app,opened)
    evidence(app,opened,'OPEN_ACK');evidence(app,opened,'ENTERED')
    cleared=evidence(app,opened,'CLEARED')
    closed=command(app,sid,gate,'CLOSE',opened,cleared);confirm(app,closed)
    inject_wrong_owner(owner,other,gate)
    with pytest.raises(IntegrityError,match='FIX01 ACK gate owner mismatch'):
        evidence(app,closed,'CLOSE_ACK')

def test_concurrent_valid_owner_and_wrong_command_without_deadlock(ready):
    owner,app,repo,actor=ready
    a=pending_session(ready,1);b=pending_session(ready,2)
    acquire(app,a)
    barrier=Barrier(2)
    def write(sid):
        barrier.wait(timeout=10)
        try:
            command(app,sid)
            return 'OK'
        except IntegrityError as exc:
            assert exc.orig.sqlstate=='23514'
            assert 'FIX01 command gate owner mismatch' in str(exc.orig)
            return 'REJECTED'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(write,[a,b]))==['OK','REJECTED']
    with app.transaction() as s:
        assert s.execute(text('select current_user')).scalar_one()=='sp_v3_app'
        assert s.get(GateDevice,'ENTRY').owner_session_id==a
        assert s.scalar(select(func.count()).select_from(GateCommand))==1

def test_upgrade_rejects_existing_mismatched_pending_command(ready):
    owner,app,repo,actor=ready
    a=pending_session(ready,1);b=pending_session(ready,2)
    acquire(app,a)
    owner.migrate('0001_rc2',downgrade=True)
    command(app,b)
    with pytest.raises(IntegrityError,match='FIX01 pending command owner mismatch'):
        owner.migrate('head')
    with owner.engine.connect() as c:
        assert c.scalar(text('select version_num from public.alembic_version'))=='0001_rc2'
        assert c.scalar(text('select count(*) from sp_v3.gate_commands'))==1

def test_fix01_upgrade_downgrade_preserves_seed_data(pg):
    owner,app=pg;app.dispose()
    owner.migrate('0001_rc2',downgrade=True)
    with owner.engine.connect() as c:
        assert c.scalar(text('select count(*) from sp_v3.parking_slots'))==4
        assert c.scalar(text("select to_regprocedure('sp_v3.fix01_command_owner()')")) is None
    owner.migrate('head')
    with owner.engine.connect() as c:
        assert c.scalar(text('select count(*) from sp_v3.parking_slots'))==4
        assert c.scalar(text('select count(*) from sp_v3.gate_devices'))==2
        assert c.scalar(text("select to_regprocedure('sp_v3.fix01_command_owner()')")) is not None
