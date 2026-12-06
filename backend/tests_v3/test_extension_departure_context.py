"""Slot departure before the first reader event after reconnect stays valid."""
import json
from uuid import uuid4
from sqlalchemy import select, text
from app.v3.extension import Extension, context, encoded, observe_slot
from app.v3.models import Device, DeviceEvent, ParkingSlot, RuntimeState
from app.v3.mqtt_wire import canonical
from app.v3.extension_wire import PREFIX
from tests_v3.test_gate_recovery import recovery_case, arm, event


def test_new_reader_context_keeps_fresh_departure_and_retires_old_arrival(recovery_case):
    app = recovery_case[1]
    recovery,rid,probe = arm(recovery_case)
    recovery.receive(*event(probe)); recovery.claim(rid); recovery.claim(rid,enter=True)
    recovery.receive(*event(probe,'ACK'))
    sid = recovery_case[-1]
    old_arrival, fresh_arrival = uuid4(), uuid4()
    with app.transaction() as s:
        r=s.get(RuntimeState,1); d=s.get(Device,'esp32-01')
        now=s.scalar(text('select clock_timestamp()')); current=context(r,d)
        old={**current,'connection_id':str(uuid4())}
        s.execute(text("insert into sp_v3_ext.source_state values(1,cast(:ctx as jsonb),5)"),{'ctx':encoded(old)})
        s.execute(text("""insert into sp_v3_ext.arrivals(arrival_id,gate_id,context,generation,state,created_at,last_seen_at,expires_at)
          values(:id,'ENTRY',cast(:ctx as jsonb),1,'WAITING_CREDENTIAL',:now,:now,:now+interval '60 seconds')"""),{'id':old_arrival,'ctx':encoded(old),'now':now})
        p=s.get(ParkingSlot,'P01');p.occupancy='EMPTY';p.trusted=True;p.received_at=now
        e=DeviceEvent(event_id=uuid4(),device_id=d.device_id,boot_id=d.boot_id,connection_id=d.connection_id,
            seq=2,topic='smartparking/group21/v3/devices/esp32-01/slots/P01/state',payload_hash='a'*64,received_at=now,outcome='ACCEPTED')
        s.add(e);s.flush()
        observe_slot(s,r,d,e,{'slot_id':'P01','occupied':False},'OCCUPIED',True,now)
    wire=dict(schema_version='qr-rfid-arrival/1',event_id=str(uuid4()),device_id='esp32-01',**current,
              seq=1,kind='ARRIVAL_ON',reader_id='rfid-exit',arrival_id=str(fresh_arrival),generation=1)
    assert Extension(app).receive(PREFIX+'/readers/rfid-exit/events',canonical(wire).encode())=='ARRIVAL_ACCEPTED'
    with app.transaction() as s:
        assert s.scalar(text('select sp_v3_ext.valid_departure(:sid,false)'),{'sid':sid}) is True
        assert s.scalar(text('select invalidated_at from sp_v3_ext.slot_departures where session_id=:sid'),{'sid':sid}) is None
        assert s.scalar(text('select state from sp_v3_ext.arrivals where arrival_id=:id'),{'id':old_arrival})=='CANCELLED'
        assert s.scalar(text('select state from sp_v3_ext.arrivals where arrival_id=:id'),{'id':fresh_arrival})=='WAITING_CREDENTIAL'
        # A genuine stream gap still invalidates current evidence.
        wire.update(event_id=str(uuid4()),seq=3,kind='ARRIVAL_REFRESH')
    assert Extension(app).receive(PREFIX+'/readers/rfid-exit/events',canonical(wire).encode())=='GAP'
    with app.transaction() as s:
        assert s.scalar(text('select sp_v3_ext.valid_departure(:sid,false)'),{'sid':sid}) is False
