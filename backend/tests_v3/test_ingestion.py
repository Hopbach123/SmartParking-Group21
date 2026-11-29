from uuid import uuid4
from sqlalchemy import text,select
import pytest
from app.v3.ingestion import Ingestion
from app.v3.simulator import Simulator
from app.v3.mqtt_wire import canonical,PREFIX,DEVICE
from app.v3.models import Device,ParkingSlot,DeviceEvent,GateDevice

pytestmark=pytest.mark.postgres

def pair(pg):
    app=pg[1];ing=Ingestion(app);sent=[]
    sim=Simulator(lambda t,p,q,r:sent.append((t,p,q,r)))
    sim.heartbeat();t,p,q,r=sent.pop();result=ing.receive(t,p)
    assert result['resync'];sim.resync(result['resync'])
    t,p,q,r=sent.pop();assert ing.receive(t,p)['outcome']=='SNAPSHOT_ACCEPTED'
    return ing,sim,sent,app

def test_heartbeat_snapshot_four_slots_and_two_gates(pg):
    ing,sim,sent,app=pair(pg)
    with app.transaction() as s:
        assert s.get(Device,DEVICE).state=='ONLINE'
        assert all(x.trusted and x.occupancy=='EMPTY' for x in s.scalars(select(ParkingSlot)))
        assert all(x.trusted and x.confirmed and x.state=='CLOSED' for x in s.scalars(select(GateDevice)))

def test_duplicate_same_hash_and_conflict_revoke(pg):
    ing,sim,sent,app=pair(pg);t,p=sim.slot('P01',True)
    assert ing.receive(t,p)['outcome']=='SLOT_OBSERVED'
    assert ing.receive(t,p)['outcome']=='DUPLICATE'
    import json
    v=json.loads(p);v['occupied']=False
    assert ing.receive(t,canonical(v).encode())['outcome']=='EVENT_CONFLICT'
    with app.transaction() as s:
        assert all(not x.trusted and x.occupancy=='UNKNOWN' for x in s.scalars(select(ParkingSlot)))

def test_out_of_order_gap_snapshot_does_not_replay_transition(pg):
    ing,sim,sent,app=pair(pg)
    old=sim.slot('P01',True);later=sim.slot('P02',True)
    result=ing.receive(*later);assert result['outcome']=='SEQUENCE_GAP'
    assert ing.receive(*old)['outcome']=='SYNCING_IGNORED'
    sim.resync(result['resync']);t,p,q,r=sent[-1]
    assert ing.receive(t,p)['outcome']=='SNAPSHOT_ACCEPTED'
    with app.transaction() as s:
        assert s.get(ParkingSlot,'P01').occupancy=='OCCUPIED'
        assert s.scalar(text('select count(*) from sp_v3.session_evidence'))==0
        assert s.scalar(text('select count(*) from sp_v3.parking_sessions'))==0

def test_old_connection_lwt_cannot_revoke_reconnected_device(pg):
    ing,sim,sent,app=pair(pg)
    t,p=sim.offline();old=(t,p);assert ing.receive(t,p)['outcome']=='OFFLINE'
    t,p=sim.reconnect();result=ing.receive(t,p);sim.resync(result['resync'])
    t,p,q,r=sent[-1];ing.receive(t,p)
    assert ing.receive(*old)['outcome']=='WRONG_DEVICE_CONTEXT'
    with app.transaction() as s:assert s.get(Device,DEVICE).state=='ONLINE'

def test_snapshot_must_exceed_observed_watermark(pg):
    ing,sim,sent,app=pair(pg)
    sim.seq+=2;t,p=sim.heartbeat();result=ing.receive(t,p)
    sim.resync(result['resync']);snapshot=sent[-1]
    t,p=sim.heartbeat();ing.receive(t,p)
    assert ing.receive(snapshot[0],snapshot[1])['outcome']=='STALE_SNAPSHOT'

def test_watchdog_invalidates_observations(pg):
    ing,sim,sent,app=pair(pg)
    with pg[0].transaction() as s:
        s.execute(text("UPDATE sp_v3.devices SET last_seen=clock_timestamp()-interval '31 seconds'"))
    assert ing.watchdog()
    with app.transaction() as s:
        assert s.get(Device,DEVICE).state=='OFFLINE'
        assert all(x.occupancy=='UNKNOWN' and not x.trusted for x in s.scalars(select(ParkingSlot)))

def test_reboot_retires_old_boot_and_no_auto_commands(pg):
    ing,sim,sent,app=pair(pg);old=sim.heartbeat();sim.boot_id=str(uuid4());sim.connection_id=str(uuid4());sim.seq=0
    t,p=sim.heartbeat();assert ing.receive(t,p)['resync']
    assert ing.receive(*old)['outcome']=='RETIRED_BOOT'
    with app.transaction() as s:assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==0

def test_backend_restart_same_device_connection_requires_fresh_challenge(pg):
    from app.v3.repository import Repository
    ing,sim,sent,app=pair(pg)
    Repository(app).restart_recover()
    t,p=sim.heartbeat();result=ing.receive(t,p)
    assert result['resync'] is not None
    sim.resync(result['resync']);t,p,q,r=sent[-1]
    assert ing.receive(t,p)['outcome']=='SNAPSHOT_ACCEPTED'
    with app.transaction() as s:
        assert s.get(Device,DEVICE).state=='ONLINE'
        assert s.scalar(text('select count(*) from sp_v3.gate_commands'))==0
