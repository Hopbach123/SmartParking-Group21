"""FIX02: current-chain release and directly authenticated runtime security."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier,Event
from uuid import uuid4
import pytest
from sqlalchemy import text,select
from sqlalchemy.exc import IntegrityError,DBAPIError
from app.v3.database import Database
from app.v3.models import GateDevice,GateCommand
from tests_v3.test_fix01_owner import pending_session,exit_pending,acquire,command,confirm,evidence

pytestmark=pytest.mark.postgres

def pending(ready,gate,index=1):
    return pending_session(ready,index) if gate=='ENTRY' else exit_pending(ready,index)

def closed_chain(ready,gate,ack=True):
    app=ready[1];sid=pending(ready,gate);acquire(app,sid,gate)
    opened=command(app,sid,gate);confirm(app,opened)
    evidence(app,opened,'OPEN_ACK');evidence(app,opened,'ENTERED')
    clear=evidence(app,opened,'CLEARED')
    close=command(app,sid,gate,'CLOSE',opened,clear);confirm(app,close)
    if ack:evidence(app,close,'CLOSE_ACK')
    return sid,opened,close,clear

def release(app,gate):
    with app.transaction() as s:
        s.execute(text("UPDATE sp_v3.gate_devices SET owner_session_id=NULL,state='CLOSED',confirmed=true WHERE gate_id=:gate"),{'gate':gate})

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
def test_release_requires_current_close_ack_and_keeps_late_sensor(ready,gate):
    app=ready[1];sid,opened,close,clear=closed_chain(ready,gate,ack=False)
    with pytest.raises(IntegrityError,match='FIX02 owner release requires current chain CLOSE_ACK'):
        release(app,gate)
    evidence(app,close,'CLOSE_ACK');release(app,gate)
    evidence(app,opened,'SLOT_OCCUPIED' if gate=='ENTRY' else 'SLOT_EMPTY')
    with app.transaction() as s:
        g=s.get(GateDevice,gate)
        assert g.owner_session_id is None and g.current_open_command_id is None

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
def test_old_close_cannot_release_new_confirmed_open_or_parent_new_close(ready,gate):
    app=ready[1];sid,first,close,clear=closed_chain(ready,gate)
    release(app,gate);acquire(app,sid,gate)
    newer=command(app,sid,gate);confirm(app,newer);evidence(app,newer,'OPEN_ACK')
    with pytest.raises(IntegrityError,match='FIX02 owner release requires current chain CLOSE_ACK'):
        release(app,gate)
    with pytest.raises(IntegrityError,match='FIX02 CLOSE must reference current OPEN chain'):
        command(app,sid,gate,'CLOSE',first,clear)
    with app.transaction() as s:
        assert s.get(GateDevice,gate).current_open_command_id==newer
        assert s.get(GateDevice,gate).owner_session_id==sid

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
def test_pending_close_prevents_release(ready,gate):
    app=ready[1];sid=pending(ready,gate);acquire(app,sid,gate)
    opened=command(app,sid,gate);confirm(app,opened)
    evidence(app,opened,'OPEN_ACK');evidence(app,opened,'ENTERED')
    clear=evidence(app,opened,'CLEARED');command(app,sid,gate,'CLOSE',opened,clear)
    with pytest.raises(IntegrityError,match='FIX02 owner release blocked by pending command'):
        release(app,gate)

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
def test_runtime_cannot_retarget_chain_pointer(ready,gate):
    app=ready[1];sid=pending(ready,gate);acquire(app,sid,gate);opened=command(app,sid,gate)
    with pytest.raises(IntegrityError,match='FIX02 chain pointer is managed by OPEN insertion'):
        with app.transaction() as s:
            s.execute(text('UPDATE sp_v3.gate_devices SET current_open_command_id=NULL WHERE gate_id=:gate'),{'gate':gate})
    with app.transaction() as s:assert s.get(GateDevice,gate).current_open_command_id==opened

@pytest.mark.parametrize('gate',['ENTRY','EXIT'])
@pytest.mark.parametrize('order',['concurrent','release_first','insert_first'])
def test_release_vs_insert_independent_connections(ready,gate,order):
    app=ready[1];sid,opened,closed,clear=closed_chain(ready,gate)
    barrier=Barrier(2);done=Event();new=uuid4()
    def work(kind):
        pid=None
        first=(kind=='release')==(order=='release_first')
        try:
            with app.transaction() as s:
                s.execute(text("SET LOCAL lock_timeout='5s'"))
                s.execute(text("SET LOCAL statement_timeout='10s'"))
                pid=s.scalar(text('select pg_backend_pid()'))
                if order=='concurrent':barrier.wait(timeout=10)
                elif not first:assert done.wait(timeout=10)
                if kind=='release':
                    s.execute(text("UPDATE sp_v3.gate_devices SET owner_session_id=NULL,state='CLOSED',confirmed=true WHERE gate_id=:gate"),{'gate':gate})
                else:
                    s.execute(text("""INSERT INTO sp_v3.gate_commands
                     (command_id,gate_id,session_id,action,state,dispatch_state,run_id,mode_epoch,boot_id,connection_id,request_hash,created_at,deadline_at)
                     SELECT :new,gate_id,session_id,'OPEN','PENDING','READY',run_id,mode_epoch,boot_id,connection_id,request_hash,
                     clock_timestamp(),clock_timestamp()+interval '5 seconds' FROM sp_v3.gate_commands WHERE command_id=:old"""),{'new':new,'old':opened})
            return kind,'COMMITTED',pid
        except IntegrityError as exc:
            assert exc.orig.sqlstate=='23514'
            return kind,'REJECTED',pid
        finally:
            if order!='concurrent' and first:done.set()
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(work,['release','insert']))
    print('RELEASE_INSERT_RACE',gate,order,results)
    assert len({r[2] for r in results})==2
    assert sorted(r[1] for r in results)==['COMMITTED','REJECTED']
    with app.transaction() as s:
        assert s.scalar(text("SELECT count(*) FROM sp_v3.gate_commands c JOIN sp_v3.gate_devices g USING(gate_id) WHERE c.state='PENDING' AND g.owner_session_id IS DISTINCT FROM c.session_id"))==0
        if dict((r[0],r[1]) for r in results)['insert']=='COMMITTED':
            assert s.get(GateDevice,gate).current_open_command_id==new
            assert s.get(GateDevice,gate).owner_session_id==sid
        else:assert s.get(GateDevice,gate).owner_session_id is None

def test_runtime_direct_login_reset_role_cannot_elevate(ready):
    app=ready[1]
    with app.transaction() as s:
        before=s.execute(text('select current_user,session_user')).one()
        assert tuple(before)==('sp_v3_app','sp_v3_app')
        s.execute(text('RESET ROLE'))
        after=s.execute(text("select current_user,session_user,rolsuper,rolcreaterole,rolcreatedb,rolbypassrls from pg_roles where rolname=current_user")).one()
        print('AUTHENTICATED_RUNTIME',tuple(after))
        assert tuple(after[:2])==('sp_v3_app','sp_v3_app') and not any(after[2:])

@pytest.mark.parametrize('sql',[
 'SET ROLE p02_owner','SET SESSION AUTHORIZATION p02_owner',
 'ALTER ROLE sp_v3_app SUPERUSER',
 'CREATE TABLE sp_v3.unauthorized(id int)',
 'CREATE TABLE public.unauthorized(id int)',
 'DELETE FROM sp_v3.parking_slots',
 'DELETE FROM sp_v3.legacy_events',
 "UPDATE sp_v3.audit_logs SET outcome='tampered'",
 'ALTER TABLE sp_v3.gate_devices DISABLE TRIGGER aa_fix02_gate_chain',
 "SET LOCAL session_replication_role='replica'",
 'SELECT sp_v3.fix02_open_chain()',
])
def test_runtime_privilege_denials(ready,sql):
    with pytest.raises(DBAPIError) as exc:
        with ready[1].transaction() as s:s.execute(text(sql))
    assert exc.value.orig.sqlstate=='42501'

def test_runtime_select_insert_update_and_function_acl(ready):
    owner,app,repo,actor=ready
    sid=pending_session(ready)
    with app.transaction() as s:
        assert s.scalar(text("select has_schema_privilege(current_user,'sp_v3','USAGE')"))
        assert not s.scalar(text("select has_schema_privilege(current_user,'sp_v3','CREATE')"))
        assert s.scalar(text("select has_function_privilege(current_user,'sp_v3.has_complete_evidence(uuid,text,text)','EXECUTE')"))
        for name in ['fix02_open_chain','fix02_gate_chain_guard','fix02_close_chain','fix01_control_lock']:
            assert not s.scalar(text('select has_function_privilege(current_user,:name,\'EXECUTE\')'),{'name':'sp_v3.'+name+'()'})
        s.execute(text('UPDATE sp_v3.parking_sessions SET revision=revision+1 WHERE session_id=:id'),{'id':sid})
        assert s.scalar(text('SELECT revision FROM sp_v3.parking_sessions WHERE session_id=:id'),{'id':sid})==1

def test_owner_credential_is_rejected_as_runtime(ready):
    probe=Database(ready[0].url)
    try:
        with pytest.raises(DBAPIError) as exc:
            with probe.transaction() as s:s.execute(text('select 1'))
        assert exc.value.orig.sqlstate=='42501'
    finally:probe.dispose()
    with pytest.raises(PermissionError,match='explicit owner'):
        ready[1].migrate('head')

def test_upgrade_backfills_single_unambiguous_current_open(ready):
    owner,app,repo,actor=ready;sid=pending_session(ready);acquire(app,sid);opened=command(app,sid)
    owner.migrate('0002_gate_owner',downgrade=True)
    with owner.engine.connect() as c:
        assert c.scalar(text('select version_num from public.alembic_version'))=='0002_gate_owner'
    owner.migrate('head')
    with app.transaction() as s:assert s.get(GateDevice,'ENTRY').current_open_command_id==opened

def test_upgrade_refuses_ambiguous_history_without_rewriting_data(ready):
    owner,app,repo,actor=ready;sid=pending_session(ready);acquire(app,sid)
    first=command(app,sid);confirm(app,first);command(app,sid)
    owner.migrate('0002_gate_owner',downgrade=True)
    with pytest.raises(IntegrityError,match='FIX02 ambiguous or mismatched existing owner chain'):
        owner.migrate('head')
    with owner.engine.connect() as c:
        assert c.scalar(text('select version_num from public.alembic_version'))=='0002_gate_owner'
        assert c.scalar(text('select count(*) from sp_v3.gate_commands'))==2
        assert c.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_schema='sp_v3' AND table_name='gate_devices' AND column_name='current_open_command_id'"))==0
