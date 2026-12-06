"""Single-writer durable RC2 sequencing and observation ingestion.

No network I/O inside a DB transaction. Returned resync intents are published by
the transport after commit; snapshots never manufacture session transitions.
"""
from datetime import timedelta
import hashlib
from uuid import UUID,uuid4
from sqlalchemy import select,text,or_
from .mqtt_wire import decode,canonical,PREFIX,DEVICE
from .models import (RuntimeState,Device,DeviceBoot,DeviceEvent,ParkingSlot,GateDevice,
                     GateCommand,ParkingSession,Outbox,AuditLog,SessionEvidence,NON_TERMINAL)
from .parking import apply_ack,apply_passage,apply_sensor,recover,alert

class Ingestion:
    def __init__(self,database):self.database=database

    def _audit(self,s,now,code,resource):
        s.add(AuditLog(actor_id=None,action='mqtt.'+code,resource=resource,outcome=code,
            correlation_id=uuid4(),received_at=now,details={'code':code}))

    def _revoke(self,s,now,reason):
        for g in s.scalars(select(GateDevice).order_by(GateDevice.gate_id)):
            g.confirmed=False;g.trusted=False;g.state='UNKNOWN';g.revision+=1
        for slot in s.scalars(select(ParkingSlot).order_by(ParkingSlot.slot_id)):
            slot.trusted=False;slot.occupancy='UNKNOWN';slot.revision+=1
        for session in s.scalars(select(ParkingSession).where(ParkingSession.state.in_(NON_TERMINAL))):
            if session.state!='RECOVERY':
                session.recovery_from_state=session.state;session.state='RECOVERY'
                session.recovery_reason=reason;session.updated_at=now;session.revision+=1
                alert(s,now,'RECOVERY_REQUIRED',session.session_id)

    def _challenge(self,s,r,d,now):
        d.mode_epoch+=1;d.resync_id=uuid4();d.state='SYNCING'
        # baseline_at is NULL until a trusted snapshot; challenge issue time is
        # an append-only audit observation, not a device-supplied timestamp.
        d.baseline_at=None
        self._audit(s,now,'RESYNC_ISSUED',str(d.resync_id))
        return dict(schema_version='3.0',resync_id=str(d.resync_id),device_id=DEVICE,
            target_boot_id=str(d.boot_id),target_connection_id=str(d.connection_id),
            run_id=str(r.run_id),mode_epoch=d.mode_epoch,issued_at=now.isoformat().replace('+00:00','Z'))

    def receive(self,topic,payload,*,retained=False,qos=1):
        value=decode(topic,payload,retained=retained,qos=qos)
        digest=hashlib.sha256((topic+'\n'+canonical(value)).encode()).hexdigest()
        with self.database.transaction() as s:
            # Finalize outcome before the event's one append-only INSERT.
            s.autoflush=False
            r=s.scalar(select(RuntimeState).with_for_update());d=s.get(Device,DEVICE)
            now=s.scalar(text('select clock_timestamp()'));challenge=None
            boot=UUID(value['boot_id']);connection=UUID(value['connection_id'])
            eid=UUID(value['event_id']);seq=value.get('seq')
            def finish(code):
                r.revision+=1;r.updated_at=now;s.flush()
                return {'outcome':code,'resync':challenge}
            def reject(code,revoke=False):
                self._audit(s,now,code,str(eid))
                if revoke:self._revoke(s,now,code)
                return finish(code)
            prior_boot=s.get(DeviceBoot,(DEVICE,boot))
            if prior_boot and prior_boot.retired_at is not None:return reject('RETIRED_BOOT')
            if topic.endswith('/heartbeat') and ((boot,connection)!=(d.boot_id,d.connection_id) or d.state in ('UNKNOWN','OFFLINE')):
                # Boot replacement retirement requires an additive column grant;
                # the existing runtime privilege boundary is checked before use.
                if d.boot_id and boot!=d.boot_id:
                    old=s.get(DeviceBoot,(DEVICE,d.boot_id))
                    if old:old.retired_at=now
                if prior_boot is None:s.add(DeviceBoot(device_id=DEVICE,boot_id=boot,first_seen_at=now,retired_at=None))
                if boot!=d.boot_id:d.last_seq=0;d.max_observed_seq=0
                self._revoke(s,now,'DEVICE_RECONNECTED');d.boot_id=boot;d.connection_id=connection
                challenge=self._challenge(s,r,d,now)
            if (boot,connection)!=(d.boot_id,d.connection_id):return reject('WRONG_DEVICE_CONTEXT')
            existing=s.get(DeviceEvent,eid)
            if seq is not None and existing is None:
                existing=s.scalar(select(DeviceEvent).where(DeviceEvent.device_id==DEVICE,DeviceEvent.boot_id==boot,DeviceEvent.seq==seq))
            observed=d.max_observed_seq
            if seq is not None:d.max_observed_seq=max(observed,seq)
            if existing:
                if existing.topic==topic and existing.payload_hash==digest:return finish('DUPLICATE')
                self._revoke(s,now,'EVENT_CONFLICT')
                if d.state!='SYNCING':challenge=self._challenge(s,r,d,now)
                return reject('EVENT_CONFLICT')
            event=DeviceEvent(event_id=eid,device_id=DEVICE,boot_id=boot,connection_id=connection,
                seq=seq,topic=topic,payload_hash=digest,received_at=now,outcome='RECEIVED')
            s.add(event)
            def record(code):event.outcome=code;return finish(code)
            if topic.endswith('/status'):
                self._revoke(s,now,'DEVICE_OFFLINE');d.state='OFFLINE';d.baseline_at=None
                alert(s,now,'DEVICE_OFFLINE',DEVICE)
                return record('OFFLINE')
            d.last_seen=now
            if d.state!='ONLINE' and not topic.endswith('/snapshot'):
                return record('SYNCING_IGNORED')
            if 'run_id' in value and (UUID(value['run_id']),value['mode_epoch'])!=(r.run_id,d.mode_epoch):
                return record('WRONG_RUN_EPOCH')
            if topic.endswith('/snapshot'):
                issued=s.scalar(select(AuditLog.received_at).where(AuditLog.action=='mqtt.RESYNC_ISSUED',AuditLog.resource==str(d.resync_id)))
                if d.state!='SYNCING' or UUID(value['resync_id'])!=d.resync_id or issued is None or now>=issued+timedelta(seconds=10):
                    return record('INVALID_SNAPSHOT_CHALLENGE')
                if seq<=observed:return record('STALE_SNAPSHOT')
                for reading in value['slots']:
                    slot=s.get(ParkingSlot,reading['slot_id']);slot.occupancy='OCCUPIED' if reading['occupied'] else 'EMPTY'
                    slot.trusted=True;slot.received_at=now;slot.revision+=1
                for reading in value['gates']:
                    gate=s.get(GateDevice,reading['gate_id'])
                    safe=(reading['status']=='CLOSED' and reading['passage']=='CLEAR' and reading['active_command_id'] is None
                          and gate.owner_session_id is None
                          and not s.scalar(select(GateCommand.command_id).where(GateCommand.gate_id==gate.gate_id,GateCommand.state=='PENDING')))
                    gate.state='CLOSED' if safe else 'UNKNOWN';gate.trusted=safe;gate.confirmed=safe
                    gate.confirmed_at=now if safe else None;gate.revision+=1
                d.state='ONLINE';d.last_seq=seq;d.max_observed_seq=seq;d.baseline_at=now
                return record('SNAPSHOT_ACCEPTED')
            if d.state!='ONLINE':return record('SYNCING_IGNORED')
            if seq<=d.last_seq:return record('STALE')
            if seq!=d.last_seq+1:
                self._revoke(s,now,'SEQUENCE_GAP');challenge=self._challenge(s,r,d,now)
                alert(s,now,'SEQUENCE_GAP',DEVICE,'WARNING')
                return record('SEQUENCE_GAP')
            d.last_seq=seq
            if '/slots/' in topic:
                slot=s.get(ParkingSlot,value['slot_id']);previous=slot.occupancy;trusted=slot.trusted;slot.occupancy='OCCUPIED' if value['occupied'] else 'EMPTY'
                slot.trusted=True;slot.received_at=now;slot.revision+=1
                event.outcome='ACCEPTED';s.flush()
                from .extension import observe_slot
                observe_slot(s,r,d,event,value,previous,trusted,now)
                apply_sensor(s,r,d,event,value,previous,trusted,now)
                return finish('SLOT_OBSERVED')
            if topic.endswith('/heartbeat'):return record('HEARTBEAT_ACCEPTED')
            cmd=s.get(GateCommand,UUID(value['command_id']))
            gate=s.get(GateDevice,value['gate_id'])
            session=s.get(ParkingSession,UUID(value['session_id']))
            if cmd is None or session is None or cmd.session_id!=session.session_id or cmd.gate_id!=value['gate_id'] or gate.owner_session_id!=cmd.session_id:
                return record('CONTROL_CORRELATION_REJECTED')
            if (cmd.run_id,cmd.mode_epoch,cmd.boot_id,cmd.connection_id)!=(r.run_id,d.mode_epoch,d.boot_id,d.connection_id) or session.state=='RECOVERY':
                return record('CONTROL_CONTEXT_REJECTED')
            if topic.endswith('/ack'):
                if cmd.state!='PENDING' or now>=cmd.deadline_at:return record('LATE_ACK')
                if value['status'] not in ('ERROR','OPENED' if cmd.action=='OPEN' else 'CLOSED'):
                    return record('ACK_ACTION_REJECTED')
            elif cmd.action!='OPEN' or cmd.state!='CONFIRMED':return record('PASSAGE_WITHOUT_OPEN_ACK')
            event.outcome='ACCEPTED';s.flush()
            commands,code=apply_ack(s,r,d,cmd,session,gate,event,value,now) if topic.endswith('/ack') else apply_passage(s,r,d,cmd,session,gate,event,value,now)
            result=finish(code);result['commands']=commands;return result

    def watchdog(self):
        with self.database.transaction() as s:
            r=s.scalar(select(RuntimeState).with_for_update());d=s.get(Device,DEVICE)
            now=s.scalar(text('select clock_timestamp()'))
            expired=False
            if d.state=='SYNCING':
                issued=s.scalar(select(AuditLog.received_at).where(AuditLog.action=='mqtt.RESYNC_ISSUED',AuditLog.resource==str(d.resync_id)))
                expired=issued is not None and now>=issued+timedelta(seconds=10)
            elif d.state=='ONLINE':expired=d.last_seen is None or now>=d.last_seen+timedelta(seconds=30)
            command_expired=False;observation_expired=False
            if d.state=='ONLINE':
                for slot in s.scalars(select(ParkingSlot).order_by(ParkingSlot.slot_id)):
                    if slot.trusted and (slot.received_at is None or now>=slot.received_at+timedelta(seconds=30)):
                        slot.trusted=False;slot.occupancy='UNKNOWN';slot.revision+=1;observation_expired=True
                        for session in s.scalars(select(ParkingSession).where(ParkingSession.slot_id==slot.slot_id,ParkingSession.state.in_(NON_TERMINAL))):
                            if session.state!='RECOVERY':recover(s,session,now,'SENSOR_FRESHNESS_TIMEOUT')
                        alert(s,now,'SENSOR_MISMATCH',slot.slot_id,'WARNING')
            for cmd in s.scalars(select(GateCommand).where(GateCommand.state=='PENDING',GateCommand.deadline_at<=now)):
                # Load before changing the command. A SELECT autoflush must not
                # persist TIMEOUT before dispatch_state is finalized, because
                # terminal commands are immutable at the database boundary.
                outbox=s.scalar(select(Outbox).where(Outbox.command_id==cmd.command_id))
                cmd.state='TIMEOUT';cmd.terminal_at=now;cmd.error_code='ACK_TIMEOUT'
                if outbox and outbox.state in ('READY','ATTEMPTED'):
                    outbox.state='SUPPRESSED' if outbox.state=='READY' else 'AMBIGUOUS'
                    cmd.dispatch_state=outbox.state
                gate=s.get(GateDevice,cmd.gate_id)
                gate.trusted=False;gate.confirmed=False;gate.state='UNKNOWN';gate.revision+=1
                session=s.get(ParkingSession,cmd.session_id)
                if session.state in NON_TERMINAL and session.state!='RECOVERY':
                    session.recovery_from_state=session.state;session.state='RECOVERY'
                    session.recovery_reason='ACK_TIMEOUT';session.updated_at=now;session.revision+=1
                slot=s.get(ParkingSlot,session.slot_id)
                slot.trusted=False;slot.occupancy='UNKNOWN';slot.revision+=1
                command_expired=True
                alert(s,now,'GATE_TIMEOUT',cmd.gate_id);alert(s,now,'RECOVERY_REQUIRED',session.session_id)
            verified_crossing=s.scalar(text("select to_regprocedure('sp_v3_ext.current_crossing(uuid,text)')"))
            for session in s.scalars(select(ParkingSession).where(ParkingSession.state.in_(('ENTRY_PENDING','EXIT_PENDING')))):
                gate_id='ENTRY' if session.state=='ENTRY_PENDING' else 'EXIT'
                opened=s.scalar(select(GateCommand).where(GateCommand.session_id==session.session_id,GateCommand.gate_id==gate_id,GateCommand.action=='OPEN').order_by(GateCommand.created_at.desc()))
                waiting_for_slot=(opened and gate_id=='ENTRY' and verified_crossing and
                    s.scalar(text("select exists(select 1 from sp_v3_ext.current_crossing(:sid,'ENTRY'))"),{'sid':session.session_id}))
                if not waiting_for_slot and opened and (now>=opened.created_at+timedelta(seconds=60) or opened.ack_at and now>=opened.ack_at+timedelta(seconds=30) and not s.scalar(select(SessionEvidence.event_id).where(SessionEvidence.command_id==opened.command_id,SessionEvidence.kind=='CLEARED'))):
                    recover(s,session,now,'SESSION_EVIDENCE_TIMEOUT');command_expired=True
            if expired:
                self._revoke(s,now,'DEVICE_TIMEOUT');d.state='OFFLINE';d.baseline_at=None
            if expired or command_expired or observation_expired:
                r.revision+=1;r.updated_at=now
            return expired or command_expired or observation_expired
