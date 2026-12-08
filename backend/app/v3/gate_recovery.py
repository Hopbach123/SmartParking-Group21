"""Explicit ADMIN-reviewed CLOSE recovery with its own evidence/outbox ledger."""
from datetime import timedelta
from uuid import UUID, uuid4
from sqlalchemy import select
from .extension import ExtensionError, context, encoded, execute, one
from .models import Device, GateDevice, ParkingSession, ParkingSlot, AuditLog
from .parking import z
from .repository import Repository, Result, canonical_plate, fingerprint
from .gate_recovery_wire import PREFIX, decode_event


class GateRecovery:
    def __init__(self, extension):
        self.extension, self.db = extension, extension.db

    @staticmethod
    def available(s):
        return bool(execute(s, "select to_regclass('sp_v3_ext.gate_recoveries')").scalar_one())

    @staticmethod
    def exit_available(s):
        return bool(execute(s,"select to_regprocedure('sp_v3_ext.exit_recovery_closure_valid(uuid,uuid)')").scalar_one())

    def _current(self, s, row, r, d, now):
        session = s.get(ParkingSession, row['session_id'])
        gate = s.get(GateDevice, row['gate_id'])
        user = one(s, "select 1 from sp_v3.operator_users where user_id=:id and active and role='ADMIN'", id=row['verified_by'])
        expected='EXIT_PENDING' if row.get('disposition','ENTRY_PARKED')!='ENTRY_PARKED' else 'ENTRY_PENDING'
        current=bool(user and session and session.state=='RECOVERY' and session.recovery_from_state==expected
                    and session.revision==row['prior_revision'] and gate.owner_session_id==session.session_id
                    and gate.current_open_command_id==row['original_open_id'] and d.state=='ONLINE'
                    and d.last_seen and d.last_seen>now-timedelta(seconds=30) and row['context']==context(r,d)
                    and not one(s, "select 1 from sp_v3.gate_commands where gate_id=:id and state='PENDING'", id=row['gate_id']))
        if current and expected=='EXIT_PENDING':
            current=bool(execute(s,"select sp_v3_ext.exit_recovery_current(v) from sp_v3_ext.gate_recoveries v where recovery_id=:id",id=row['recovery_id']).scalar_one())
        return current

    @staticmethod
    def _occupied(s, sid, now):
        session = s.get(ParkingSession, sid)
        slot = s.get(ParkingSlot, session.slot_id)
        return bool(slot.trusted and slot.occupancy=='OCCUPIED' and slot.received_at and slot.received_at>now-timedelta(seconds=30))

    @classmethod
    def _location_ready(cls,s,row,now):
        if row.get('disposition')!='COMPLETE_EXIT':return cls._occupied(s,row['session_id'],now)
        session=s.get(ParkingSession,row['session_id']);slot=s.get(ParkingSlot,session.slot_id)
        return bool(slot.trusted and slot.occupancy=='EMPTY' and slot.received_at and slot.received_at>now-timedelta(seconds=30))

    @staticmethod
    def _base(row):
        return dict(schema_version='gate-recovery/2' if row['gate_id']=='EXIT' else 'gate-recovery/1', device_id='esp32-01', recovery_id=str(row['recovery_id']),
                    challenge_id=str(row['challenge_id']), command_id=str(row['command_id']),
                    session_id=str(row['session_id']), gate_id=row['gate_id'], **row['context'])

    def request(self, actor, request_id, sid, revision, plate, reason, parked, open_confirmed):
        repo = Repository(self.db)
        plate = canonical_plate(plate)
        intent = dict(session_id=str(sid), revision=revision, plate=plate, reason=reason, parked=parked, open=open_confirmed)
        digest = fingerprint(intent)
        with self.db.transaction() as s:
            r = self.extension.control(s)
            try:
                repo._actor(s, actor, admin=True)
            except PermissionError as error:
                # A business RBAC denial must not be mistaken for lease loss.
                if str(error)!='FORBIDDEN': raise
                raise ExtensionError('FORBIDDEN') from None
            prior = repo._cached(s, actor, 'ext.gate_recovery', request_id, digest)
            if prior: return prior
            if not self.available(s): raise ExtensionError('RECOVERY_EXTENSION_UNAVAILABLE')
            session = s.get(ParkingSession, sid, with_for_update=True)
            if not session or session.plate_normalized!=plate: raise ExtensionError('SESSION_OR_PLATE_MISMATCH')
            if session.revision!=revision: raise ExtensionError('REVISION_CONFLICT')
            if session.state!='RECOVERY' or session.recovery_from_state!='ENTRY_PENDING': raise ExtensionError('RECOVERY_SCOPE_UNSUPPORTED')
            if not reason.strip() or not parked or not open_confirmed: raise ExtensionError('RECOVERY_REVIEW_REQUIRED')
            gate = s.get(GateDevice, 'ENTRY')
            opened = one(s, "select * from sp_v3.gate_commands where command_id=:id and action='OPEN' and state='CONFIRMED'", id=gate.current_open_command_id)
            if gate.owner_session_id!=sid or gate.state not in ('OPEN','UNKNOWN') or not opened or opened['session_id']!=sid:
                raise ExtensionError('RECOVERY_OWNER_MISMATCH')
            if one(s, "select 1 from sp_v3_ext.gate_recoveries where gate_id='ENTRY' and state in ('WAITING_SENSOR','READY','ATTEMPTED','CLOSED')"):
                raise ExtensionError('RECOVERY_ALREADY_PENDING')
            d = s.get(Device,'esp32-01')
            now = execute(s,'select clock_timestamp()').scalar_one()
            row = dict(recovery_id=request_id,session_id=sid,gate_id='ENTRY',original_open_id=opened['command_id'],
                       verified_by=actor,prior_revision=revision,context=context(r,d),challenge_id=uuid4(),command_id=uuid4())
            if not self._current(s,row,r,d,now) or not self._occupied(s,sid,now): raise ExtensionError('RECOVERY_EVIDENCE_REQUIRED')
            execute(s,"""insert into sp_v3_ext.gate_recoveries
              (recovery_id,session_id,gate_id,original_open_id,verified_by,prior_revision,reason,request_hash,context,
               challenge_id,command_id,state,created_at,expires_at)
              values(:id,:sid,'ENTRY',:opened,:actor,:rev,:reason,:hash,cast(:ctx as jsonb),:challenge,:command,
                     'WAITING_SENSOR',:now,:expiry)""",
                    id=request_id,sid=sid,opened=opened['command_id'],actor=actor,rev=revision,reason=reason.strip(),
                    hash=digest,ctx=encoded(row['context']),challenge=row['challenge_id'],command=row['command_id'],now=now,expiry=now+timedelta(seconds=10))
            return repo._finish(s,r,actor,'ext.gate_recovery',request_id,digest,
                Result(202,dict(recovery_id=str(request_id),state='WAITING_SENSOR')),str(sid),
                audit_details={'reason':reason.strip(),'manual_vehicle_parked':True,'manual_barrier_inspected':True,'original_open_id':str(opened['command_id'])})

    def request_exit(self,actor,request_id,sid,revision,plate,reason,disposition,card_verified,location_confirmed,barrier_inspected):
        repo=Repository(self.db);plate=canonical_plate(plate)
        intent=dict(session_id=str(sid),revision=revision,plate=plate,reason=reason,disposition=disposition,
                    card_verified=card_verified,location_confirmed=location_confirmed,barrier_inspected=barrier_inspected)
        digest=fingerprint(intent)
        with self.db.transaction() as s:
            r=self.extension.control(s)
            try:repo._actor(s,actor,admin=True)
            except PermissionError as error:
                if str(error)!='FORBIDDEN':raise
                raise ExtensionError('FORBIDDEN') from None
            cached=repo._cached(s,actor,'ext.exit_recovery',request_id,digest)
            if cached:return cached
            if not self.exit_available(s):raise ExtensionError('RECOVERY_EXTENSION_UNAVAILABLE')
            if disposition not in ('RETRY_EXIT','COMPLETE_EXIT') or not all((card_verified,location_confirmed,barrier_inspected)) or not reason.strip():
                raise ExtensionError('RECOVERY_REVIEW_REQUIRED')
            session=s.get(ParkingSession,sid,with_for_update=True)
            if not session or session.plate_normalized!=plate:raise ExtensionError('SESSION_OR_PLATE_MISMATCH')
            if session.revision!=revision:raise ExtensionError('REVISION_CONFLICT')
            if session.state!='RECOVERY' or session.recovery_from_state!='EXIT_PENDING' or not session.entry_at:
                raise ExtensionError('RECOVERY_SCOPE_UNSUPPORTED')
            gate=s.get(GateDevice,'EXIT');d=s.get(Device,'esp32-01');now=execute(s,'select clock_timestamp()').scalar_one()
            opened=one(s,"select command_id from sp_v3.gate_commands where command_id=:id and session_id=:sid and gate_id='EXIT' and action='OPEN' and state<>'PENDING'",id=gate.current_open_command_id,sid=sid)
            if gate.owner_session_id!=sid or not opened:raise ExtensionError('RECOVERY_OWNER_MISMATCH')
            if one(s,"select 1 from sp_v3.gate_commands where session_id=:sid and state='PENDING'",sid=sid) or one(s,"select 1 from sp_v3.gate_devices where gate_id<>'EXIT' and owner_session_id=:sid",sid=sid):
                raise ExtensionError('GATE_BUSY')
            if one(s,"select 1 from sp_v3_ext.gate_recoveries where gate_id='EXIT' and state in ('WAITING_SENSOR','READY','ATTEMPTED','CLOSED')"):
                raise ExtensionError('RECOVERY_ALREADY_PENDING')
            row=dict(session_id=sid,disposition=disposition)
            active_card=one(s,"select 1 from sp_v3.cards where card_id=:id and status='ACTIVE'",id=session.card_id)
            if d.state!='ONLINE' or not d.last_seen or d.last_seen<=now-timedelta(seconds=30) or not active_card or not self._location_ready(s,row,now):
                raise ExtensionError('RECOVERY_EVIDENCE_REQUIRED')
            execute(s,"""insert into sp_v3_ext.gate_recoveries
             (recovery_id,session_id,gate_id,original_open_id,verified_by,prior_revision,reason,request_hash,context,
              challenge_id,command_id,state,created_at,expires_at,disposition,card_verified,location_confirmed)
             values(:id,:sid,'EXIT',:opened,:actor,:rev,:reason,:hash,cast(:ctx as jsonb),:challenge,:command,
              'WAITING_SENSOR',:now,:expiry,:disposition,true,true)""",id=request_id,sid=sid,opened=opened['command_id'],actor=actor,
                    rev=revision,reason=reason.strip(),hash=digest,ctx=encoded(context(r,d)),challenge=uuid4(),command=uuid4(),
                    now=now,expiry=now+timedelta(seconds=10),disposition=disposition)
            return repo._finish(s,r,actor,'ext.exit_recovery',request_id,digest,
                Result(202,dict(recovery_id=str(request_id),state='WAITING_SENSOR',disposition=disposition)),str(sid),
                audit_details={'reason':reason.strip(),'manual_card_verified':True,'manual_location_confirmed':True,
                               'disposition':disposition,'original_open_id':str(opened['command_id'])})

    def probe(self, rid):
        with self.db.transaction() as s:
            r=self.extension.control(s);now=execute(s,'select clock_timestamp()').scalar_one();d=s.get(Device,'esp32-01')
            row=one(s,'select * from sp_v3_ext.gate_recoveries where recovery_id=:id for update',id=rid)
            if not row or row['state']!='WAITING_SENSOR' or row['probe_sent_at'] or now>=row['expires_at'] or not self._current(s,row,r,d,now): return None
            execute(s,'update sp_v3_ext.gate_recoveries set probe_sent_at=:now where recovery_id=:id',now=now,id=rid)
            review={'manual_review_confirmed':True} if row['gate_id']=='EXIT' else {'vehicle_parked_confirmed':True}
            return dict(self._base(row),kind='CHECK',slot_id=s.get(ParkingSession,row['session_id']).slot_id,
                        barrier_inspected=True,**review,issued_at=z(now),expires_at=z(row['expires_at']))

    def receive(self, topic, payload, retained=False, qos=1):
        value=decode_event(topic,payload,retained,qos);eid=UUID(value['event_id']);rid=UUID(value['recovery_id'])
        with self.db.transaction() as s:
            r=self.extension.control(s);now=execute(s,'select clock_timestamp()').scalar_one();d=s.get(Device,'esp32-01')
            row=one(s,'select * from sp_v3_ext.gate_recoveries where recovery_id=:id for update',id=rid)
            if not row: return None
            digest=fingerprint({'topic':topic,'payload':value})
            old=one(s,'select payload_hash from sp_v3_ext.gate_recovery_events where event_id=:id',id=eid)
            if old: return None  # First receipt is immutable; replay never actuates.
            matches=all(value[k]==v for k,v in self._base(row).items() if k not in ('schema_version','device_id'))
            current=matches and self._current(s,row,r,d,now)
            observation=value['kind']=='OBSERVATION'
            accepted=(current and (row['state']=='WAITING_SENSOR' and row['probe_sent_at'] is not None and now<row['expires_at'] if observation
                                  else row['state']=='ATTEMPTED' and row['publish_entered_at'] is not None and now<row['command_deadline']))
            clear=value['presence']=='CLEAR' and value['safety']=='CLEAR'
            outcome=('SENSOR_CLEAR' if observation else 'CLOSED_ACK') if accepted and clear and value['status']==('READY' if observation else 'CLOSED') else 'REJECTED'
            execute(s,"""insert into sp_v3_ext.gate_recovery_events(event_id,recovery_id,topic,payload,payload_hash,received_at,outcome)
                       values(:id,:rid,:topic,cast(:payload as jsonb),:hash,:now,:outcome)""",id=eid,rid=rid,topic=topic,payload=encoded(value),hash=digest,now=now,outcome=outcome)
            r.revision+=1;r.updated_at=now
            if not accepted: return None
            if outcome=='REJECTED':
                execute(s,"update sp_v3_ext.gate_recoveries set state='ERROR',outcome='SAFETY_OR_DEVICE_REJECTED' where recovery_id=:id",id=rid)
                return None
            if observation:
                if not self._location_ready(s,row,now):
                    execute(s,"update sp_v3_ext.gate_recoveries set state='ERROR',outcome='SLOT_NOT_OCCUPIED' where recovery_id=:id",id=rid);return None
                command=dict(self._base(row),kind='CLOSE',slot_id=s.get(ParkingSession,row['session_id']).slot_id,
                             issued_at=z(now),expires_at=z(now+timedelta(seconds=5)))
                execute(s,"""update sp_v3_ext.gate_recoveries set state='READY',sensor_event_id=:event,sensor_at=:now,
                           command_payload=cast(:payload as jsonb),command_deadline=:deadline where recovery_id=:id""",
                        event=eid,now=now,payload=encoded(command),deadline=now+timedelta(seconds=5),id=rid)
                return rid
            execute(s,"update sp_v3_ext.gate_recoveries set state='CLOSED',closed_event_id=:eid,closed_at=:now,outcome='CLOSED_HELD' where recovery_id=:id",eid=eid,now=now,id=rid)
            gate=s.get(GateDevice,row['gate_id']);gate.state='CLOSED';gate.confirmed=True;gate.trusted=True;gate.confirmed_at=now;gate.revision+=1
            s.flush()
            if self._location_ready(s,row,now):
                gate.owner_session_id=None;gate.current_open_command_id=None;s.flush()
                session=s.get(ParkingSession,row['session_id'])
                outside=row.get('disposition')=='COMPLETE_EXIT'
                session.state='COMPLETED' if outside else 'ACTIVE'
                if row['gate_id']=='ENTRY':session.entry_at=now
                if outside:session.exit_at=now
                session.recovery_from_state=None;session.recovery_reason=None;session.revision+=1;session.updated_at=now;s.flush()
                outcome='ADMIN_VERIFIED_COMPLETED' if outside else 'ADMIN_VERIFIED_ACTIVE'
                execute(s,"update sp_v3_ext.gate_recoveries set state='RESUMED',outcome=:outcome where recovery_id=:id",id=rid,outcome=outcome)
                s.add(AuditLog(actor_id=row['verified_by'],action='ext.gate_recovery.closed',resource=str(row['session_id']),
                    outcome=outcome,correlation_id=rid,received_at=now,details={'disposition':row.get('disposition','ENTRY_PARKED'),
                    'manual_verification':True,'closed_event_id':str(eid),'no_synthetic_rc2_passage':True}))
            return None

    def claim(self,rid,enter=False):
        with self.db.transaction() as s:
            r=self.extension.control(s);now=execute(s,'select clock_timestamp()').scalar_one();d=s.get(Device,'esp32-01')
            row=one(s,'select * from sp_v3_ext.gate_recoveries where recovery_id=:id for update',id=rid)
            expected='ATTEMPTED' if enter else 'READY'
            if not row or row['state']!=expected or enter and row['publish_entered_at'] is not None: return None
            if now>=row['command_deadline'] or now>=row['sensor_at']+timedelta(seconds=5) or not self._current(s,row,r,d,now) or not self._location_ready(s,row,now): return None
            field='publish_entered_at' if enter else 'attempted_at'
            execute(s,"update sp_v3_ext.gate_recoveries set "+field+"=:now,state='ATTEMPTED' where recovery_id=:id",now=now,id=rid)
            return row['command_payload']

    def watchdog(self, restart=False):
        with self.db.transaction() as s:
            r=self.extension.control(s)
            if not self.available(s): return
            now=execute(s,'select clock_timestamp()').scalar_one()
            sql="""update sp_v3_ext.gate_recoveries set state=case when state='ATTEMPTED' then 'AMBIGUOUS' else 'TIMEOUT' end,
                   outcome=:reason where state in ('WAITING_SENSOR','READY','ATTEMPTED')"""
            if not restart: sql+=" and (case when state='WAITING_SENSOR' then expires_at else command_deadline end)<=:now"
            changed=execute(s,sql,reason='BACKEND_RESTART' if restart else 'RECOVERY_DEADLINE',now=now).rowcount
            if changed:r.revision+=1;r.updated_at=now

    def view(self):
        with self.db.transaction() as s:
            if not self.available(s): return {'enabled':False,'items':[]}
            rows=execute(s,"""select recovery_id,session_id,gate_id,state,outcome,reason,created_at,closed_at
                            from sp_v3_ext.gate_recoveries order by created_at desc limit 20""").mappings().all()
            # Advisory read model only. request()/claim() still authorize afresh.
            entry_sessions=execute(s,"""select p.session_id,o.state as original_open_state,
                            o.error_code as original_open_error,
                            coalesce(o.state='CONFIRMED' and o.ack_at is not null,false) as open_acknowledged
                            from sp_v3.parking_sessions p
                            left join sp_v3.gate_devices g on g.gate_id='ENTRY' and g.owner_session_id=p.session_id
                            left join sp_v3.gate_commands o on o.command_id=g.current_open_command_id
                              and o.session_id=p.session_id and o.gate_id='ENTRY' and o.action='OPEN'
                            where p.state='RECOVERY' and p.recovery_from_state='ENTRY_PENDING'""").mappings().all()
            return {'enabled':True,'exit_enabled':self.exit_available(s),'items':[dict(row) for row in rows],
                    'entry_sessions':[dict(row) for row in entry_sessions]}
