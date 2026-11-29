from app.v3.mqtt_runtime import SimulatorTransport
from test_mqtt_wire_simulator import setup_sim,intent

def test_gate_safety_unknown_and_blocked_reject_close_independently():
    sim,sent,now=setup_sim()
    for gate in ('ENTRY','EXIT'):
        assert sim.command(intent(sim,now,gate))=='APPLIED'
        for state in ('BLOCKED','UNKNOWN'):
            sim.safety(gate,state)
            assert sim.command(intent(sim,now,gate,'CLOSE'))=='NOT_CLEAR'
            assert sim.gates[gate]['status']=='OPEN'
        sim.safety(gate,'CLEAR')
        assert sim.command(intent(sim,now,gate,'CLOSE'))=='APPLIED'

def test_refresh_has_four_slots_and_cannot_forge_session_evidence():
    import json
    sim,sent,now=setup_sim();sim.command(intent(sim,now));sent.clear()
    sim.refresh_slots()
    assert len(sent)==4
    assert {json.loads(p[1])['slot_id'] for p in sent}=={'P01','P02','P03','P04'}
    assert all(json.loads(p[1])['session_id'] is None and json.loads(p[1])['command_id'] is None for p in sent)

def test_simulator_disconnect_revokes_context_without_actuation():
    producer=SimulatorTransport('127.0.0.1',1883,'test','test')
    producer.connected.set();producer.sim.run_id='old';producer.sim.mode_epoch=1
    producer._disconnect()
    assert not producer.connected.is_set()
    assert not producer.sim.connected and producer.sim.run_id is None
    assert producer.sim.command({})=='UNTRUSTED'
    assert producer.sim.sensor_view()['ENTRY']['safety_zone']=='UNKNOWN'
    producer.close()
    assert producer._reconnect_once() is False
    assert producer.reconnect_attempts==0

def test_profile_rejects_extra_slots_hardware_and_policy_changes(tmp_path):
    import json
    import pytest
    from app.v3.sensor_config import load_sensor_profile
    profile=load_sensor_profile()
    for key,value in [('slots',profile['slots']+['P05']),('hardware_enabled',True),('device_freshness_seconds',60)]:
        path=tmp_path/'sensor.json';path.write_text(json.dumps({**profile,key:value}))
        with pytest.raises(ValueError):load_sensor_profile(path)

def test_reconnect_worker_stops_after_bounded_failures(monkeypatch):
    producer=SimulatorTransport('127.0.0.1',1883,'test','test');attempts=[]
    monkeypatch.setattr(producer.stopped,'wait',lambda seconds:False)
    def failed():attempts.append(1);raise OSError('test network unavailable')
    monkeypatch.setattr(producer,'_reconnect_once',failed)
    producer._heartbeat()
    assert len(attempts)==8
    assert producer.stopped.is_set()
    assert producer.errors==['SIMULATOR_RECONNECT_EXHAUSTED']

def test_old_auto_drive_cannot_emit_after_connection_replacement(monkeypatch):
    producer=SimulatorTransport('127.0.0.1',1883,'test','test')
    monkeypatch.setattr(producer.stopped,'wait',lambda seconds:False)
    # No old command details should be used after connection identity changes.
    producer._drive({},'old-connection')
    assert not producer.errors and producer.sim.seq==0
    producer.close()
