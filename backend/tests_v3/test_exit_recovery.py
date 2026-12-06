"""Real isolated PostgreSQL, synthetic fixtures; not Wokwi acceptance."""
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
import json
import pytest
from sqlalchemy import text, select
from sqlalchemy.exc import DBAPIError
from app.v3.extension import ExtensionError
from app.v3.extension import context, encoded
from app.v3.models import Device, GateDevice, ParkingSession, ParkingSlot, RuntimeState, Outbox
from app.v3.parking import make_command, recover
from app.v3.gate_recovery_wire import EXIT_PREFIX, decode_event
from tests_v3.test_gate_recovery import recovery_case, arm, event


@pytest.fixture
def exit_case(recovery_case):
    owner,app,service,admin,operator,sid=recovery_case
    service,rid,probe=arm(recovery_case)
    service.receive(*event(probe));service.claim(rid);service.claim(rid,enter=True);service.receive(*event(probe,'ACK'))
    with app.transaction() as s:
        session=s.get(ParkingSession,sid);session.state='EXIT_PENDING';session.revision+=1;s.flush()
        gate=s.get(GateDevice,'EXIT');gate.owner_session_id=sid;gate.state='OPENING';gate.confirmed=False;s.flush()
        now=datetime.now(timezone.utc)
        cmd=make_command(s,s.get(RuntimeState,1),s.get(Device,'esp32-01'),session,'EXIT','OPEN',now-timedelta(seconds=10),'c'*64)
        out=s.scalar(select(Outbox).where(Outbox.command_id==cmd.command_id))
        out.state='ATTEMPTED';out.attempted_at=now-timedelta(seconds=9);s.flush()
        cmd.state='TIMEOUT';cmd.dispatch_state='AMBIGUOUS';cmd.terminal_at=now;cmd.error_code='ACK_TIMEOUT';out.state='AMBIGUOUS'
        gate.state='UNKNOWN';gate.trusted=False;recover(s,session,now,'ACK_TIMEOUT');s.flush()
        # Synthetic new trusted observation after recover() revoked the old one.
        slot=s.get(ParkingSlot,'P01');slot.trusted=True;slot.occupancy='OCCUPIED';slot.received_at=now
    return recovery_case


def request_exit(case,**changes):
    app,service,admin,sid=case[1],case[2],case[3],case[-1]
    with app.transaction() as s:rev=s.get(ParkingSession,sid).revision
    args=dict(actor=admin,request_id=uuid4(),sid=sid,revision=rev,plate='51A12345',reason='Fixture ADMIN location and card verification',
              disposition='RETRY_EXIT',card_verified=True,location_confirmed=True,barrier_inspected=True)
    args.update(changes)
    return service.request_exit(**args)


def exit_event(probe,kind='OBSERVATION',**changes):
    value={k:v for k,v in probe.items() if k not in ('kind','slot_id','barrier_inspected','manual_review_confirmed','issued_at','expires_at')}
    value.update(event_id=str(uuid4()),kind=kind,presence='CLEAR',safety='CLEAR',status='READY' if kind=='OBSERVATION' else 'CLOSED')
    value.update(changes)
    return EXIT_PREFIX+'/gates/EXIT/'+('observation' if kind=='OBSERVATION' else 'ack'),json.dumps(value).encode()


def arm_exit(case,**changes):
    service=case[2];result=request_exit(case,**changes);rid=UUID(result.body['recovery_id'])
    return service,rid,service.probe(rid)


@pytest.mark.parametrize('disposition,occupancy,expected',[('RETRY_EXIT','OCCUPIED','ACTIVE'),('COMPLETE_EXIT','EMPTY','COMPLETED')])
def test_exit_dispositions_require_new_closed_ack_preserve_identity(exit_case,disposition,occupancy,expected):
    app,service,sid=exit_case[1],exit_case[2],exit_case[-1]
    with app.transaction() as s:
        session=s.get(ParkingSession,sid);identity=(session.card_id,session.slot_id,session.entry_at)
        s.get(ParkingSlot,'P01').occupancy=occupancy
        old_command=dict(s.execute(text("select * from sp_v3.gate_commands where gate_id='EXIT'")).mappings().one())
        entry=dict(s.execute(text("select * from sp_v3.gate_devices where gate_id='ENTRY'")).mappings().one())
        count=s.scalar(text('select count(*) from sp_v3.session_evidence'))
    service,rid,probe=arm_exit(exit_case,disposition=disposition)
    assert probe['schema_version']=='gate-recovery/2' and probe['manual_review_confirmed']
    service.receive(*exit_event(probe,'ACK'))
    assert service.claim(rid) is None
    assert service.receive(*exit_event(probe))==rid
    assert service.claim(rid) and service.claim(rid) is None
    service.receive(*exit_event(probe,'ACK'))
    with app.transaction() as s:assert s.get(ParkingSession,sid).state=='RECOVERY'
    assert service.claim(rid,enter=True)
    packet=exit_event(probe,'ACK');service.receive(*packet);service.receive(*packet)
    with app.transaction() as s:
        session=s.get(ParkingSession,sid);gate=s.get(GateDevice,'EXIT')
        assert session.state==expected and (session.card_id,session.slot_id,session.entry_at)==identity
        assert gate.state=='CLOSED' and gate.trusted and gate.owner_session_id is None
        assert s.scalar(text('select count(*) from sp_v3.session_evidence'))==count
        assert dict(s.execute(text("select * from sp_v3.gate_commands where gate_id='EXIT'")).mappings().one())==old_command
        assert dict(s.execute(text("select * from sp_v3.gate_devices where gate_id='ENTRY'")).mappings().one())==entry
        assert s.scalar(text("select count(*) from sp_v3.audit_logs where action='ext.gate_recovery.closed'"))==2


@pytest.mark.parametrize('field,value',[('safety','BLOCKED'),('presence','UNKNOWN')])
def test_exit_safety_never_grants_close(exit_case,field,value):
    service,rid,probe=arm_exit(exit_case)
    service.receive(*exit_event(probe,**{field:value}))
    assert service.claim(rid) is None
    with exit_case[1].transaction() as s:
        assert s.get(ParkingSession,exit_case[-1]).state=='RECOVERY'
        assert s.get(GateDevice,'EXIT').owner_session_id==exit_case[-1]


def test_exit_review_role_location_revision_and_idempotency(exit_case):
    for changes in [dict(actor=exit_case[4]),dict(plate='WRONG88'),dict(revision=99),dict(card_verified=False),
                    dict(location_confirmed=False),dict(barrier_inspected=False),dict(disposition='COMPLETE_EXIT')]:
        with pytest.raises(ExtensionError):request_exit(exit_case,**changes)
    rid=uuid4();a=request_exit(exit_case,request_id=rid);assert a==request_exit(exit_case,request_id=rid)
    assert request_exit(exit_case,request_id=rid,reason='Changed review').status==409
    with pytest.raises(ExtensionError):request_exit(exit_case)


def test_exit_stale_context_and_restart_do_not_release(exit_case):
    service,rid,probe=arm_exit(exit_case)
    service.receive(*exit_event(probe,boot_id=str(uuid4())))
    assert service.claim(rid) is None
    service.receive(*exit_event(probe));service.claim(rid);service.claim(rid,enter=True)
    service.watchdog(restart=True);service.receive(*exit_event(probe,'ACK'))
    assert service.claim(rid) is None
    with exit_case[1].transaction() as s:
        assert s.get(ParkingSession,exit_case[-1]).state=='RECOVERY'
        assert s.get(GateDevice,'EXIT').owner_session_id==exit_case[-1]


def test_exit_raw_sql_cannot_skip_verification_or_use_pool(exit_case):
    app=exit_case[1];sid=exit_case[-1];request_exit(exit_case)
    for statement in ["update sp_v3_ext.gate_recoveries set state='RESUMED' where gate_id='EXIT'",
                      "update sp_v3.gate_devices set owner_session_id=null,state='CLOSED',trusted=true,confirmed=true where gate_id='EXIT'",
                      "update sp_v3.parking_sessions set state='COMPLETED' where state='RECOVERY'"]:
        with pytest.raises(DBAPIError):
            with app.transaction() as s:s.execute(text(statement))
    with pytest.raises(DBAPIError) as error:
        # An otherwise writable field on a nonterminal row isolates authority
        # rejection from the independent immutable-history constraint.
        with app.engine.begin() as s:s.execute(text("update sp_v3_ext.gate_recoveries set outcome='bypass' where gate_id='EXIT'"))
    assert error.value.orig.sqlstate=='42501'


def test_exit_migration_roundtrip_preserves_entry_history(recovery_case):
    owner,app=recovery_case[:2]
    with app.transaction() as s:before=s.scalar(text('select count(*) from sp_v3.gate_commands'))
    # Exercise this migration's own roundtrip, independently of newer heads.
    owner.migrate('0010_gate_recovery',downgrade=True);owner.migrate('0011_exit_recovery')
    with app.transaction() as s:
        assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==before
    with owner.transaction() as s:
        assert s.scalar(text('select version_num from public.alembic_version'))=='0011_exit_recovery'


def test_exit_wire_does_not_accept_cross_version_or_wrong_gate(exit_case):
    _,_,probe=arm_exit(exit_case);topic,payload=exit_event(probe)
    assert decode_event(topic,payload)['schema_version']=='gate-recovery/2'
    with pytest.raises(ValueError):decode_event(topic.replace('/v2/','/v1/'),payload)
    with pytest.raises(ValueError):decode_event(topic.replace('EXIT','ENTRY'),payload)


def test_unconfirmed_wait_expires_without_new_session_or_command(recovery_case):
    app,service=recovery_case[1:3];aid=uuid4();now=datetime.now(timezone.utc)
    with app.transaction() as s:
        before=(s.scalar(text('select count(*) from sp_v3.parking_sessions')),s.scalar(text('select count(*) from sp_v3.gate_commands')))
        s.execute(text("""insert into sp_v3_ext.arrivals
          (arrival_id,gate_id,context,generation,state,created_at,last_seen_at,expires_at)
          values(:id,'EXIT',cast(:ctx as jsonb),1,'WAITING_CREDENTIAL',:created,:created,:expired)"""),
          dict(id=aid,ctx=encoded(context(s.get(RuntimeState,1),s.get(Device,'esp32-01'))),created=now-timedelta(seconds=80),expired=now-timedelta(seconds=20)))
    service.extension.watchdog()
    with app.transaction() as s:
        assert s.scalar(text('select state from sp_v3_ext.arrivals where arrival_id=:id'),{'id':aid})=='EXPIRED'
        assert (s.scalar(text('select count(*) from sp_v3.parking_sessions')),s.scalar(text('select count(*) from sp_v3.gate_commands')))==before
