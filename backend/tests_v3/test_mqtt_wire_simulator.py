from datetime import datetime,timezone,timedelta
from uuid import uuid4
import json
import pytest
from app.v3.mqtt_wire import PREFIX,DEVICE,decode,canonical
from app.v3.simulator import Simulator

def setup_sim():
    sent=[];now=datetime.now(timezone.utc)
    sim=Simulator(lambda *args:sent.append(args),clock=lambda:now)
    challenge=dict(schema_version='3.0',resync_id=str(uuid4()),device_id=DEVICE,
        target_boot_id=sim.boot_id,target_connection_id=sim.connection_id,run_id=str(uuid4()),mode_epoch=1,issued_at=now.isoformat().replace('+00:00','Z'))
    sim.resync(challenge)
    return sim,sent,now

def intent(sim,now,gate='ENTRY',action='OPEN'):
    return dict(schema_version='3.0',event_id=str(uuid4()),command_id=str(uuid4()),gate_id=gate,action=action,
        session_id=str(uuid4()),slot_id='P01',device_id=DEVICE,target_boot_id=sim.boot_id,
        target_connection_id=sim.connection_id,run_id=sim.run_id,mode_epoch=sim.mode_epoch,
        issued_at=now.isoformat().replace('+00:00','Z'),expires_at=(now+timedelta(seconds=5)).isoformat().replace('+00:00','Z'),clear_event_id=str(uuid4()) if action=='CLOSE' else None)

def test_two_independent_gates_ack_does_not_infer_passage():
    sim,sent,now=setup_sim();a=intent(sim,now);b=intent(sim,now,'EXIT')
    assert sim.command(a)==sim.command(b)=='APPLIED'
    assert sim.gates['ENTRY']['status']==sim.gates['EXIT']['status']=='OPEN'
    assert all(g['passage']=='CLEAR' for g in sim.gates.values())
    assert not any('/passage' in p[0] for p in sent)
    sim.passage('ENTRY','ENTERED')
    assert sim.gates['EXIT']['passage']=='CLEAR'

def test_dedup_conflict_expiry_wrong_context_no_actuation():
    sim,sent,now=setup_sim();a=intent(sim,now)
    assert sim.command(a)=='APPLIED';count=len(sent)
    assert sim.command(a)=='DUPLICATE';assert len(sent)==count
    assert sim.command(dict(a,event_id=str(uuid4())))=='CONFLICT'
    assert sim.command(dict(intent(sim,now),run_id=str(uuid4())))=='WRONG_CONTEXT'
    old=intent(sim,now-timedelta(seconds=10));assert sim.command(old)=='EXPIRED'

def test_reconnect_preserves_boot_sequence_no_auto_open():
    sim,sent,now=setup_sim();boot=sim.boot_id;seq=sim.seq;connection=sim.connection_id
    sim.offline();sim.reconnect()
    assert sim.boot_id==boot and sim.seq>seq and sim.connection_id!=connection
    assert sim.gates['ENTRY']['status']==sim.gates['EXIT']['status']=='CLOSED'
    assert sim.command(intent(sim,now))=='UNTRUSTED'

def test_ack_loss_and_explicit_passage_sensor():
    sim,sent,now=setup_sim();sim.ack_loss.add('ENTRY');a=intent(sim,now)
    sim.command(a);assert not any('/ack' in p[0] for p in sent)
    sim.passage('ENTRY','ENTERED');sim.passage('ENTRY','CLEARED');sim.slot('P01',True,'ENTRY')
    assert sim.slots['P01'] and sim.gates['ENTRY']['passage']=='CLEAR'
    assert all(p[2:]==(1,False) for p in sent)

@pytest.mark.parametrize('bad',[b'{"seq":1,"seq":2}',b'NaN',b'\xff',b'[]',b'{}',b'x'*16385])
def test_invalid_wire_rejected(bad):
    with pytest.raises((ValueError,UnicodeError)):decode(PREFIX+'/devices/'+DEVICE+'/heartbeat',bad)

@pytest.mark.parametrize('option',[{'retained':True},{'qos':0}])
def test_transport_envelope_rejected(option):
    sim,sent,now=setup_sim();topic,payload,*_=sent[0]
    with pytest.raises(ValueError):decode(topic,payload,**option)

def test_topic_slot_gate_pairing_and_strict_types():
    sim,sent,now=setup_sim();topic,payload=sim.slot('P01',True)
    with pytest.raises(ValueError):decode(topic.replace('P01','P02'),payload)
    value=json.loads(payload);value['occupied']=1
    with pytest.raises(ValueError):decode(topic,canonical(value).encode())
