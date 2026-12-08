"""Real OCR + PostgreSQL FSM with labelled device fixtures, NOT Wokwi evidence."""
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID,uuid4
import httpx
import pytest
from sqlalchemy import text
from tests_v3.test_anpr import anpr_case
from app.v3.models import Device,DeviceEvent,RuntimeState,GateCommand,GateDevice,ParkingSession,ParkingSlot
from app.v3.parking import apply_ack,apply_passage,apply_sensor
from app.v3.repository import Repository
from app.v3.extension import ExtensionError,observe_slot
from app.v3.rfid_pool import RFIDPool


@pytest.mark.parametrize('reuse_image',[False,True])
def test_two_cards_real_pixel_ocr_entry_exit_and_return(anpr_case,reuse_image):
    setting=os.getenv('SPV3_ANPR_REAL_CONFIG')
    if not setting:pytest.skip('Explicit real worker and separately generated pixel corpus required')
    cfg=json.loads(Path(setting).read_text(encoding='utf8'))
    assert cfg['worker_url'].startswith('http://127.0.0.1:')
    images=Path(os.environ['SPV3_ANPR_FLOW_IMAGES'])
    c=anpr_case;db=c['db'];pool=RFIDPool(c['ext']);repo=Repository(db)
    c['anpr'].allow_demo_image_reuse=reuse_image
    c['event']('ARRIVAL_OFF',c['aid'])
    green=hashlib.sha256(b'ANPR_FIXTURE_GREEN').hexdigest()
    arm=pool.arm(c['actor'],'rfid-exit','Fixture Green');challenge=UUID(arm['challenge_id'])
    c['event']('ENROLLMENT_ARMED',reader='rfid-exit',challenge=challenge)
    _,read=c['event']('RFID_READ',reader='rfid-exit',uid=green,challenge=challenge)
    pool.register(c['actor'],uuid4(),challenge,read)
    sequence=[0];generations={'ENTRY':1,'EXIT':0}

    def observe(kind,cid=None,slot=None,occupied=None):
        with db.transaction() as s:
            now=s.scalar(text('select clock_timestamp()'));r=s.get(RuntimeState,1);d=s.get(Device,'esp32-01')
            sequence[0]+=1
            topic='smartparking/group21/v3/devices/esp32-01/slots/'+slot+'/state' if slot else 'ANPR_LABELLED_DEVICE_FIXTURE/'+kind
            e=DeviceEvent(event_id=uuid4(),device_id=d.device_id,boot_id=d.boot_id,connection_id=d.connection_id,
                seq=sequence[0],topic=topic,payload_hash=hashlib.sha256(str(uuid4()).encode()).hexdigest(),received_at=now,outcome='ACCEPTED')
            s.add(e);s.flush()
            if slot:
                p=s.get(ParkingSlot,slot);previous=p.occupancy;p.occupancy='OCCUPIED' if occupied else 'EMPTY';p.trusted=True;p.received_at=now
                s.flush()
                command=s.get(GateCommand,cid) if cid else None
                v=dict(slot_id=slot,occupied=occupied,session_id=str(command.session_id) if command else None,command_id=str(cid) if cid else None)
                observe_slot(s,r,d,e,v,previous,True,now);apply_sensor(s,r,d,e,v,previous,True,now)
                return
            cmd=s.get(GateCommand,cid);session=s.get(ParkingSession,cmd.session_id);gate=s.get(GateDevice,cmd.gate_id)
            if kind=='ACK':
                commands,outcome=apply_ack(s,r,d,cmd,session,gate,e,dict(status='OPEN' if cmd.action=='OPEN' else 'CLOSED'),now)
                assert outcome=='ACK_ACCEPTED'
            else:
                commands,outcome=apply_passage(s,r,d,cmd,session,gate,e,dict(status=kind),now)
                assert outcome in ('PASSAGE_ACCEPTED','CLEAR_ACCEPTED')
            return commands

    def attempt(cid):
        assert repo.claim_outbox(cid)
        with db.transaction() as s:assert s.scalar(text('select sp_v3.enter_publish(:id)'),{'id':cid})
        # No broker publish: only a labelled application-ACK fixture follows.
        observe('ACK',cid)

    def crossing(answer,entry):
        cid=UUID(answer.body['command_id']);attempt(cid);observe('ENTERED',cid)
        close=UUID(observe('CLEARED',cid)[0]);attempt(close)
        if entry:observe('SLOT',cid,answer.body['assigned_slot'],True)
        with db.transaction() as s:
            assert s.get(ParkingSession,UUID(answer.body['session_id'])).state==('ACTIVE' if entry else 'COMPLETED')

    def recognition(aid,file):
        data=(images/file).read_bytes()
        job,_=c['anpr'].start(c['actor'],uuid4(),aid,'SIMULATED_IMAGE',data)
        # Actual HTTP engine reads pixels; expected plate is not transmitted.
        with httpx.Client(timeout=15,trust_env=False) as worker:
            response=worker.post(cfg['worker_url']+'/recognize',content=data,headers={'X-SPV3-OCR-Key':cfg['worker_key']})
            response.raise_for_status()
        result=c['anpr'].finish(job['recognition_id'],response.json())
        assert result['recognition_status']=='READY'
        return result

    def authorize(gate,uid,plate,file,check_mismatch=False):
        aid=uuid4();reader='rfid-entry' if gate=='ENTRY' else 'rfid-exit'
        generations[gate]+=1;generation=generations[gate]
        assert c['event']('ARRIVAL_ON',aid,reader=reader,generation=generation)[0]=='ARRIVAL_ACCEPTED'
        job=recognition(aid,file)
        assert job['plate_normalized']==plate
        _,event=c['event']('RFID_READ',aid,uid=uid,reader=reader,generation=generation)
        with db.transaction() as s:rev=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':aid})
        if check_mismatch:
            with db.transaction() as s:before=s.scalar(text('select count(*) from sp_v3.gate_commands'))
            with pytest.raises(ExtensionError,match='CARD_OR_PLATE_MISMATCH'):
                c['anpr'].authorize(c['actor'],uuid4(),aid,rev,event,job['recognition_id'],'99A99999','Fixture independently verified mismatch')
            # Correct OCR paired with the other actual registered fixture card
            # must also fail at the backend, even when bypassing the UI popup.
            _,wrong_event=c['event']('RFID_READ',aid,uid=green if uid==c['uid'] else c['uid'],reader=reader,generation=generation)
            with db.transaction() as s:wrong_rev=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':aid})
            with pytest.raises(ExtensionError,match='CARD_OR_PLATE_MISMATCH'):
                c['anpr'].authorize(c['actor'],uuid4(),aid,wrong_rev,wrong_event,job['recognition_id'],plate)
            _,event=c['event']('RFID_READ',aid,uid=uid,reader=reader,generation=generation)
            with db.transaction() as s:rev=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':aid})
            with db.transaction() as s:assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==before
        result=c['anpr'].authorize(c['actor'],uuid4(),aid,rev,event,job['recognition_id'],plate)
        assert result.status==202
        c['event']('ARRIVAL_OFF',aid,reader=reader,generation=generation)
        return result,job

    a,entry_a=authorize('ENTRY',c['uid'],'68A20467','a-entry.png');crossing(a,True)
    b,entry_b=authorize('ENTRY',green,'38B135790','b-entry.png');crossing(b,True)
    assert a.body['assigned_slot']!=b.body['assigned_slot']
    for answer,uid,plate,file,entry_job in [(a,c['uid'],'68A20467','a-entry.png' if reuse_image else 'a-exit.png',entry_a),(b,green,'38B135790','b-entry.png' if reuse_image else 'b-exit.png',entry_b)]:
        sid=UUID(answer.body['session_id']);observe('DEPARTURE',slot=answer.body['assigned_slot'],occupied=False)
        with db.transaction() as s:
            assert s.get(ParkingSession,sid).state=='ACTIVE'
            assert s.scalar(text('select sp_v3_ext.valid_departure(:id,false)'),{'id':sid})
        exited,exit_job=authorize('EXIT',uid,plate,file,check_mismatch=True)
        assert (exit_job['image_sha256']==entry_job['image_sha256'])==reuse_image
        assert exit_job['recognition_id']!=entry_job['recognition_id']
        crossing(exited,False)
        cards=pool.inventory();card=next(i for i in cards if i['fingerprint']==uid[:12])
        assert card['state']=='RETURN_PENDING'
        assert pool.update(c['actor'],uuid4(),card['card_id'],'RETURN',sid,'Fixture card physically returned').status==200
        assert next(i for i in pool.inventory() if i['card_id']==card['card_id'])['state']=='AVAILABLE'
    # Same UID can be issued to a different vehicle only after explicit return.
    again,_=authorize('ENTRY',c['uid'],'15C50829','reuse-entry.png')
    assert UUID(again.body['session_id']) not in (UUID(a.body['session_id']),UUID(b.body['session_id']))
    with db.transaction() as s:
        assert s.scalar(text("select count(*) from sp_v3.parking_sessions where state='COMPLETED'"))==2
        assert s.scalar(text("select count(*) from sp_v3_ext.anpr_recognitions where state='CONSUMED'"))==5
