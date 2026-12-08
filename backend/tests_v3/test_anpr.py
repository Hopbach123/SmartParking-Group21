"""Real isolated PostgreSQL + labelled OCR fixtures; no Wokwi claims."""
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID,uuid4
from datetime import datetime,timezone,timedelta
import pytest
import psycopg
from sqlalchemy import URL,text,select
from sqlalchemy.exc import DBAPIError
from app.v3.database import Database
from app.v3.models import Device,RuntimeState,ParkingSlot,GateDevice,ParkingSession
from app.v3.extension import Extension,ExtensionError,context,encoded
from app.v3.extension_wire import PREFIX
from app.v3.rfid_pool import RFIDPool
from app.v3.mqtt_wire import canonical
from app.v3.anpr import Anpr

@pytest.fixture
def anpr_case(tmp_path):
    owner_file=os.getenv('SPV3_RECOVERY_OWNER_FILE')
    if not owner_file:pytest.skip('Explicit PostgreSQL test cluster not configured')
    owner_secret=json.loads(Path(owner_file).read_text(encoding='utf-8-sig'))
    runtime=json.loads(Path(os.environ['SPV3_RECOVERY_RUNTIME_FILE']).read_text(encoding='utf-8-sig'))
    assert owner_secret['host']=='127.0.0.1' and owner_secret['port']==55432
    name='spv3_test_anpr_'+uuid4().hex[:16]
    with psycopg.connect(**{**owner_secret,'dbname':'postgres'},autocommit=True) as db:
        assert Path(db.execute("select current_setting('data_directory')").fetchone()[0]).resolve()==(Path(owner_file).parent/'host-pgdata').resolve()
        db.execute('CREATE DATABASE '+name)
    def url(user,password):return URL.create('postgresql+psycopg',username=user,password=password,host='127.0.0.1',port=55432,database=name).render_as_string(hide_password=False)
    owner=Database(url(owner_secret['user'],owner_secret['password']),app_role=False);owner.migrate('head')
    actor=uuid4()
    with owner.transaction() as s:
        s.execute(text("insert into sp_v3.operator_users values(:id,'anpr-admin','FIXTURE_NO_LOGIN','ADMIN',true,clock_timestamp())"),{'id':actor})
        now=datetime.now(timezone.utc);d=s.get(Device,'esp32-01');d.state='ONLINE';d.boot_id=uuid4();d.connection_id=uuid4();d.mode_epoch=1;d.last_seen=now;d.baseline_at=now
        for slot in s.scalars(select(ParkingSlot)):slot.trusted=True;slot.occupancy='EMPTY';slot.received_at=now
        for gate in s.scalars(select(GateDevice)):gate.trusted=True;gate.confirmed=True;gate.state='CLOSED'
    app=Database(url('sp_v3_app',runtime['password']));app.acquire_ownership()
    ext=Extension(app);pool=RFIDPool(ext);anpr=Anpr(ext,tmp_path);counter=[0]
    with app.transaction() as s:ctx=context(s.get(RuntimeState,1),s.get(Device,'esp32-01'))
    def event(kind,aid=None,uid=None,challenge=None,generation=1,reader='rfid-entry'):
        counter[0]+=1;eid=uuid4()
        v=dict(schema_version='qr-rfid-arrival/1',event_id=str(eid),device_id='esp32-01',**ctx,
            seq=counter[0],kind=kind,reader_id=reader,arrival_id=str(aid) if aid else None,generation=generation,
            uid_digest=uid,challenge_id=str(challenge) if challenge else None)
        return ext.receive(PREFIX+'/readers/'+reader+'/events',canonical(v).encode()),eid
    uid=hashlib.sha256(b'ANPR_FIXTURE_BLUE').hexdigest()
    arm=pool.arm(actor,'rfid-entry','Fixture Blue');challenge=UUID(arm['challenge_id'])
    assert event('ENROLLMENT_ARMED',challenge=challenge)[0]=='ENROLLMENT_ARMED'
    outcome,read=event('RFID_READ',uid=uid,challenge=challenge)
    assert outcome=='ENROLLMENT_READ'
    pool.register(actor,uuid4(),challenge,read)
    aid=uuid4();assert event('ARRIVAL_ON',aid)[0]=='ARRIVAL_ACCEPTED'
    try:yield dict(owner=owner,db=app,ext=ext,anpr=anpr,actor=actor,aid=aid,event=event,uid=uid,ctx=ctx)
    finally:app.dispose();owner.dispose()  # Retain the dedicated test DB/evidence.

def start(c,image=b'PIXEL_FIXTURE_NOT_WOKWI',**kw):
    return c['anpr'].start(c['actor'],kw.pop('request_id',uuid4()),c['aid'],'SIMULATED_IMAGE',image,**kw)[0]

def result(job,plate='51A12345'):
    return dict(recognition_status='READY',failure_reason=None,image_sha256=job['image_sha256'],
                plate_raw=plate,plate_normalized=plate,ocr_confidence=.99,processing_time_ms=10)

def ready(c):
    job=start(c);return c['anpr'].finish(job['recognition_id'],result(job))

def test_recognition_before_rfid_then_authorize_and_idempotency(anpr_case):
    c=anpr_case;job=ready(c)
    outcome,event=c['event']('RFID_READ',c['aid'],uid=c['uid']);assert outcome=='ARRIVAL_READ'
    with c['db'].transaction() as s:revision=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':c['aid']})
    rid=uuid4();args=(c['actor'],rid,c['aid'],revision,event,job['recognition_id'],'51A-123.45')
    authorized=c['anpr'].authorize(*args);assert authorized.status==202
    assert c['anpr'].authorize(*args).body==authorized.body
    with c['db'].transaction() as s:
        assert s.scalar(text('select count(*) from sp_v3.parking_sessions'))==1
        row=s.execute(text('select state,confirmed_plate from sp_v3_ext.anpr_recognitions')).one()
        assert tuple(row)==('CONSUMED','51A12345')
        assert s.scalar(text("select details->>'recognition_id' from sp_v3.audit_logs where action='anpr.authorize'"))==str(job['recognition_id'])

def test_rfid_before_ocr_and_manual_correction_audited(anpr_case):
    c=anpr_case;_,event=c['event']('RFID_READ',c['aid'],uid=c['uid']);job=ready(c)
    with c['db'].transaction() as s:revision=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':c['aid']})
    args=(c['actor'],uuid4(),c['aid'],revision,event,job['recognition_id'],'51A12346')
    with pytest.raises(ExtensionError,match='MANUAL_CORRECTION'):c['anpr'].authorize(*args)
    assert c['anpr'].authorize(*args,'Operator inspected the actual plate').status==202
    with c['db'].transaction() as s:
        audit=s.scalar(text("select details from sp_v3.audit_logs where action='anpr.authorize'"))
        assert audit['manual_correction'] is True and audit['ocr_plate']=='51A12345' and audit['confirmed_plate']=='51A12346'

@pytest.mark.parametrize('change',['cancel','expire','generation','boot','connection','run','epoch','offline','gate','recovery'])
def test_late_results_reject_changed_context(anpr_case,change):
    c=anpr_case;job=start(c)
    # Owner changes are scoped fault injection in this disposable fixture only.
    with c['owner'].transaction() as s:
        if change=='cancel':s.execute(text("update sp_v3_ext.arrivals set state='CANCELLED'"))
        elif change=='expire':s.execute(text("update sp_v3_ext.arrivals set expires_at=clock_timestamp()-interval '1 second'"))
        elif change=='generation':s.execute(text('update sp_v3_ext.arrivals set generation=generation+1'))
        elif change in ('boot','connection'):setattr(s.get(Device,'esp32-01'),change+'_id',uuid4())
        elif change=='run':s.get(RuntimeState,1).run_id=uuid4()
        elif change=='epoch':s.get(Device,'esp32-01').mode_epoch+=1
        elif change=='offline':s.get(Device,'esp32-01').state='OFFLINE'
        elif change=='gate':s.execute(text("update sp_v3_ext.arrivals set gate_id='EXIT'"))
        else:
            gate=s.get(GateDevice,'ENTRY');gate.state='UNKNOWN';gate.trusted=False;gate.confirmed=False
    value=c['anpr'].finish(job['recognition_id'],result(job));assert value['state']=='STALE' and not value['usable'] and value['plate_normalized'] is None
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==0

def test_ready_result_rechecked_after_cancel_and_wrong_arrival(anpr_case):
    c=anpr_case;job=ready(c);_,event=c['event']('RFID_READ',c['aid'],uid=c['uid'])
    with c['db'].transaction() as s:revision=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':c['aid']})
    with pytest.raises(ExtensionError,match='NOT_CURRENT'):c['anpr'].authorize(c['actor'],uuid4(),uuid4(),revision,event,job['recognition_id'],'51A12345')
    c['event']('ARRIVAL_OFF',c['aid'])
    assert not c['anpr'].view(job['recognition_id'])['usable']
    with pytest.raises(ExtensionError,match='NOT_CURRENT'):c['anpr'].authorize(c['actor'],uuid4(),c['aid'],revision,event,job['recognition_id'],'51A12345')

def test_job_duplicate_result_and_request_payload_conflict(anpr_case):
    c=anpr_case;rid=uuid4();image=b'INDEPENDENT_PIXEL_FIXTURE'
    a=start(c,image,request_id=rid);b=start(c,image,request_id=rid);assert a['recognition_id']==b['recognition_id']
    with pytest.raises(ExtensionError,match='IDEMPOTENCY'):start(c,b'OTHER_PIXELS',request_id=rid)
    c['anpr'].finish(a['recognition_id'],result(a));duplicate=c['anpr'].finish(a['recognition_id'],result(a,'59A99999'))
    assert duplicate['plate_normalized']=='51A12345'

def test_runtime_pool_cannot_write_and_lease_termination_rolls_back(anpr_case):
    c=anpr_case;job=start(c)
    with c['db'].engine.begin() as s:
        with pytest.raises(DBAPIError) as denied:
            s.execute(text("insert into sp_v3_ext.anpr_recognitions select :id,:request,actor_id,request_hash,arrival_id,gate_id,arrival_generation,context,arrival_revision,image_source,image_sha256,received_at,captured_at,requested_at,expires_at,state,completed_at,plate_raw,plate_normalized,confidence,processing_time_ms,result_json,failure_reason,consumed_at,consumed_request_id,confirmed_plate,correction_reason,session_id from sp_v3_ext.anpr_recognitions where recognition_id=:old"),{'id':uuid4(),'request':uuid4(),'old':job['recognition_id']})
        assert denied.value.orig.sqlstate=='42501'
    pid=c['db'].ownership_pid
    with c['owner'].engine.begin() as s:
        identity=s.execute(text('select datname,usename from pg_stat_activity where pid=:pid'),{'pid':pid}).one()
        assert identity.usename=='sp_v3_app' and identity.datname.startswith('spv3_test_anpr_')
        s.execute(text('select pg_terminate_backend(:pid)'),{'pid':pid})
    with pytest.raises((DBAPIError,PermissionError)):c['anpr'].finish(job['recognition_id'],result(job))
    with c['owner'].transaction() as s:assert s.scalar(text('select state from sp_v3_ext.anpr_recognitions'))=='PROCESSING'

def test_pending_ocr_does_not_hold_writer_and_timeout_keeps_fsm(anpr_case):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    c=anpr_case;job=start(c);waiting=threading.Event();finish=threading.Event()
    def slow_worker():waiting.set();finish.wait(3);return None
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(slow_worker);assert waiting.wait(1)
        # Actual writer operations complete while inference remains pending.
        assert c['event']('ARRIVAL_REFRESH',c['aid'])[0]=='REFRESH'
        c['ext'].watchdog();assert not future.done();finish.set();future.result()
    value=c['anpr'].finish(job['recognition_id'],error='OCR_TIMEOUT');assert value['state']=='FAILED'
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3.parking_sessions'))==0

def test_downgrade_preserves_nonempty_anpr_history(anpr_case):
    c=anpr_case;ready(c)
    with pytest.raises(Exception,match='Preserve ANPR evidence'):c['owner'].migrate('0011_exit_recovery',downgrade=True)

def test_result_and_cancel_race_never_leave_usable_authority(anpr_case):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    c=anpr_case;job=start(c);barrier=threading.Barrier(2)
    def finish():barrier.wait();return c['anpr'].finish(job['recognition_id'],result(job))
    def cancel():barrier.wait();return c['event']('ARRIVAL_OFF',c['aid'])
    with ThreadPoolExecutor(2) as pool:
        a=pool.submit(finish);b=pool.submit(cancel);a.result();b.result()
    assert not c['anpr'].view(job['recognition_id'])['usable']
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==0

def test_two_recognitions_cannot_authorize_twice(anpr_case):
    c=anpr_case;a=start(c,b'PIXEL_FRAME_A');b=start(c,b'PIXEL_FRAME_B')
    c['anpr'].finish(a['recognition_id'],result(a));c['anpr'].finish(b['recognition_id'],result(b))
    _,event=c['event']('RFID_READ',c['aid'],uid=c['uid'])
    with c['db'].transaction() as s:rev=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':c['aid']})
    assert c['anpr'].authorize(c['actor'],uuid4(),c['aid'],rev,event,a['recognition_id'],'51A12345').status==202
    with pytest.raises(ExtensionError,match='NOT_CURRENT'):c['anpr'].authorize(c['actor'],uuid4(),c['aid'],rev,event,b['recognition_id'],'51A12345')
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3.parking_sessions'))==1


@pytest.mark.parametrize('source,allow_reuse,accepted',[
    ('IMAGE_UPLOAD',True,True),('SIMULATED_IMAGE',True,True),
    ('IMAGE_UPLOAD',False,False),('LIVE_CAMERA',True,False),('VIRTUAL_CAMERA',True,False),
])
def test_repeated_pixels_only_allowed_in_explicit_upload_demo(anpr_case,tmp_path,source,allow_reuse,accepted):
    c=anpr_case;service=Anpr(c['ext'],tmp_path,allow_demo_image_reuse=allow_reuse)
    image=b'LABELLED_IDENTICAL_IMAGE_BYTES'
    first,_=service.start(c['actor'],uuid4(),c['aid'],source,image)
    service.finish(first['recognition_id'],result(first))
    assert c['event']('ARRIVAL_OFF',c['aid'])[0]=='ARRIVAL_OFF'
    exit_id=uuid4();assert c['event']('ARRIVAL_ON',exit_id,reader='rfid-exit')[0]=='ARRIVAL_ACCEPTED'
    if not accepted:
        with pytest.raises(ExtensionError,match='IMAGE_ALREADY_USED_FOR_OTHER_ARRIVAL'):
            service.start(c['actor'],uuid4(),exit_id,source,image)
        return
    second,_=service.start(c['actor'],uuid4(),exit_id,source,image)
    assert second['image_sha256']==first['image_sha256'] and second['recognition_id']!=first['recognition_id']
    assert service.finish(second['recognition_id'],result(second))['usable']
    # File reuse never grants reuse of the ENTRY recognition ID at EXIT.
    with pytest.raises(ExtensionError,match='RECOGNITION_NOT_CURRENT'):
        service.authorize(c['actor'],uuid4(),exit_id,0,uuid4(),first['recognition_id'],'51A12345')
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==0
