"""RC2 parking commands, explicit evidence aggregation and read snapshots."""
from datetime import timedelta
from uuid import UUID,uuid4
from sqlalchemy import select,text,func
from .models import *
from .repository import Repository,Result,canonical_plate,token_digest,fingerprint

def z(value):return value.isoformat().replace('+00:00','Z') if value else None

def alert(s,now,code,entity,severity='CRITICAL'):
 row=s.scalar(select(Alert).where(Alert.code==code,Alert.entity_id==str(entity),Alert.status!='RESOLVED'))
 if row:row.occurrences+=1;row.last_seen_at=now;row.revision+=1
 else:s.add(Alert(alert_id=uuid4(),code=code,entity_id=str(entity),severity=severity,status='OPEN',occurrences=1,created_at=now,last_seen_at=now,resolved_at=None,revision=0))

def recover(s,session,now,reason):
 if session.state not in NON_TERMINAL:return
 if session.state!='RECOVERY':
  session.recovery_from_state=session.state;session.state='RECOVERY';session.recovery_reason=reason;session.updated_at=now;session.revision+=1
 slot=s.get(ParkingSlot,session.slot_id);slot.trusted=False;slot.occupancy='UNKNOWN';slot.revision+=1
 alert(s,now,'RECOVERY_REQUIRED',session.session_id)

class ParkingRepository(Repository):
 def reserve_exit(self,actor,request_id,plate,card_token,*,_verified_card_id=None,
                  _verified_arrival_id=None,_lost_reason=None):
  actor,rid=UUID(str(actor)),UUID(str(request_id));normalized=canonical_plate(plate)
  digest_token=token_digest(card_token) if _verified_card_id is None else fingerprint({'verified_card_id':str(_verified_card_id)})
  intent={'plate':normalized,'token_digest':digest_token}
  if _lost_reason:intent.update(arrival_id=str(_verified_arrival_id),lost_reason=_lost_reason)
  digest=fingerprint(intent);op='exit.lost_card' if _lost_reason else 'exit.scan'
  with self.database.transaction() as s:
   r=self._control(s);self._actor(s,actor,admin=bool(_lost_reason));cached=self._cached(s,actor,op,rid,digest)
   if cached:return cached
   def deny(code,status=409):return self._finish(s,r,actor,op,rid,digest,self._error(code,rid,status),'exit')
   d=s.get(Device,'esp32-01')
   if d.state!='ONLINE':return deny('DEVICE_UNAVAILABLE',503)
   card=s.scalar(select(Card).where(Card.card_id==_verified_card_id if _verified_card_id is not None else Card.token_hash==digest_token))
   if not card or card.status!='ACTIVE' and not _lost_reason:return deny('CREDENTIAL_MISMATCH',403)
   states=('ACTIVE','ENTRY_PENDING') if _verified_arrival_id else ('ACTIVE',)
   session=s.scalar(select(ParkingSession).where(ParkingSession.card_id==card.card_id,ParkingSession.plate_normalized==normalized,ParkingSession.state.in_(states)).with_for_update())
   if session is None:return deny('CREDENTIAL_MISMATCH',403)
   slot=s.get(ParkingSlot,session.slot_id);gate=s.get(GateDevice,'EXIT')
   if gate.owner_session_id is not None:return deny('GATE_BUSY')
   if not gate.trusted or not gate.confirmed or gate.state!='CLOSED':return deny('GATE_UNTRUSTED',503)
   extension_exists=s.scalar(text("select to_regprocedure('sp_v3_ext.valid_departure(uuid,boolean)')"))
   departure=bool(extension_exists and s.scalar(text('select sp_v3_ext.valid_departure(:sid,false)'),{'sid':session.session_id}))
   crossed=None
   if session.state=='ENTRY_PENDING':
    if not _verified_arrival_id or not s.scalar(text("select to_regprocedure('sp_v3_ext.no_park_entry(uuid)')")):return deny('ENTRY_EVIDENCE_REQUIRED')
    crossed=s.execute(text("select * from sp_v3_ext.current_crossing(:sid,'ENTRY') where open_id=sp_v3_ext.no_park_entry(:sid)"),{'sid':session.session_id}).one_or_none()
    if crossed is None:return deny('ENTRY_EVIDENCE_REQUIRED')
   if not slot.trusted or (slot.occupancy!='OCCUPIED' and not departure and crossed is None):return deny('BASELINE_UNTRUSTED',503)
   now=s.scalar(text('select clock_timestamp()'))
   if crossed is not None or _lost_reason:
    s.execute(text("""
     insert into sp_v3_ext.exit_verifications(session_id,arrival_id,entry_open_id,lost_card,verified_by,reason,verified_at)
     values(:sid,:aid,:open,:lost,:actor,:reason,:now)
    """),{'sid':session.session_id,'aid':_verified_arrival_id,'open':crossed.open_id if crossed else None,
          'lost':bool(_lost_reason),'actor':actor,'reason':_lost_reason or 'Verified ENTRY crossing with assigned slot empty','now':now})
   if _lost_reason:
    card.status='BLOCKED';card.revision+=1
    s.execute(text("update sp_v3_ext.pool_cards set state='LOST' where card_id=:id"),{'id':card.card_id})
    s.flush()
   if crossed:session.entry_at=crossed.closed_at
   session.state='EXIT_PENDING';session.updated_at=now;session.revision+=1
   gate.owner_session_id=session.session_id;gate.state='OPENING';gate.confirmed=False;gate.revision+=1;s.flush()
   command=make_command(s,r,d,session,'EXIT','OPEN',now,digest)
   if departure:s.execute(text('update sp_v3_ext.slot_departures set bound_exit_open_id=:cid where session_id=:sid and invalidated_at is null'),{'cid':command.command_id,'sid':session.session_id})
   body=dict(schema_version='3.0',request_id=str(rid),decision='ACCEPTED',session_id=str(session.session_id),assigned_slot=session.slot_id,gate_id='EXIT',command_id=str(command.command_id),session_state='EXIT_PENDING',command_state='PENDING',stream_id=str(r.stream_id),revision=r.revision+1)
   return self._finish(s,r,actor,op,rid,digest,Result(202,body),str(session.session_id),
                       audit_details={'reason':_lost_reason,'card_id':str(card.card_id)} if _lost_reason else None)

def make_command(s,r,d,session,gate,action,now,digest,parent=None,clear=None):
 cid=uuid4();deadline=now+timedelta(seconds=5)
 cmd=GateCommand(command_id=cid,gate_id=gate,session_id=session.session_id,action=action,state='PENDING',dispatch_state='READY',terminal_at=None,run_id=r.run_id,mode_epoch=d.mode_epoch,boot_id=d.boot_id,connection_id=d.connection_id,request_hash=digest,parent_open_command_id=parent,clear_event_id=clear,created_at=now,deadline_at=deadline,ack_at=None,error_code=None)
 s.add(cmd);s.flush()
 payload=dict(schema_version='3.0',event_id=str(uuid4()),command_id=str(cid),gate_id=gate,action=action,session_id=str(session.session_id),slot_id=session.slot_id,device_id=d.device_id,target_boot_id=str(d.boot_id),target_connection_id=str(d.connection_id),run_id=str(r.run_id),mode_epoch=d.mode_epoch,issued_at=z(now),expires_at=z(deadline),clear_event_id=str(clear) if clear else None)
 s.add(Outbox(outbox_id=uuid4(),command_id=cid,payload=payload,state='READY',run_id=r.run_id,created_at=now,attempted_at=None));s.flush()
 return cmd

def evidence(s,event,cmd,kind):
 if s.scalar(select(SessionEvidence.event_id).where(SessionEvidence.session_id==cmd.session_id,SessionEvidence.command_id==cmd.command_id,SessionEvidence.kind==kind)):return False
 s.add(SessionEvidence(event_id=event.event_id,session_id=cmd.session_id,command_id=cmd.command_id,gate_id=cmd.gate_id,kind=kind,run_id=cmd.run_id,mode_epoch=cmd.mode_epoch,received_at=event.received_at));s.flush();return True

def complete(s,r,d,session,now):
 if session.state not in ('ENTRY_PENDING','EXIT_PENDING'):return
 gate='ENTRY' if session.state=='ENTRY_PENDING' else 'EXIT';sensor='SLOT_OCCUPIED' if gate=='ENTRY' else 'SLOT_EMPTY'
 if s.scalar(text('select sp_v3.has_complete_evidence(:sid,:gate,:sensor)'),{'sid':session.session_id,'gate':gate,'sensor':sensor}):
  if gate=='ENTRY':session.state='ACTIVE';session.entry_at=now
  else:session.state='COMPLETED';session.exit_at=now
  session.updated_at=now;session.revision+=1;s.flush()

def apply_ack(s,r,d,cmd,session,gate,event,value,now):
 outbox=s.scalar(select(Outbox).where(Outbox.command_id==cmd.command_id))
 if outbox is None or outbox.state!='ATTEMPTED':return [],'ACK_WITHOUT_ATTEMPT'
 if value['status']=='ERROR':
  cmd.state='ERROR';cmd.error_code=value['error_code'];cmd.terminal_at=now;outbox.state='AMBIGUOUS';cmd.dispatch_state='AMBIGUOUS'
  gate.state='ERROR';gate.confirmed=False;gate.trusted=False;recover(s,session,now,'DEVICE_COMMAND_ERROR');s.flush();return [],'COMMAND_ERROR'
 cmd.state='CONFIRMED';cmd.ack_at=now;cmd.terminal_at=now;cmd.dispatch_state='ACKED';outbox.state='ACKED';s.flush()
 evidence(s,event,cmd,'OPEN_ACK' if cmd.action=='OPEN' else 'CLOSE_ACK')
 gate.state='OPEN' if cmd.action=='OPEN' else 'CLOSED';gate.confirmed=True;gate.confirmed_at=now;gate.revision+=1
 if cmd.action=='CLOSE':gate.owner_session_id=None
 s.flush();complete(s,r,d,session,now)
 return [],'ACK_ACCEPTED'

def apply_passage(s,r,d,cmd,session,gate,event,value,now):
 kind=value['status'];prior='OPEN_ACK' if kind=='ENTERED' else 'ENTERED'
 if not s.scalar(select(SessionEvidence.event_id).where(SessionEvidence.command_id==cmd.command_id,SessionEvidence.kind==prior)):
  recover(s,session,now,'PASSAGE_OUT_OF_ORDER');gate.trusted=False;gate.confirmed=False;gate.state='UNKNOWN';return [],'PASSAGE_REJECTED'
 if not gate.trusted:return [],'PASSAGE_UNTRUSTED'
 if kind=='CLEARED' and now>=cmd.ack_at+timedelta(seconds=30):recover(s,session,now,'CLEAR_TIMEOUT');return [],'LATE_PASSAGE'
 if not evidence(s,event,cmd,kind):return [],'DUPLICATE_EVIDENCE'
 if kind=='CLEARED':
  old=s.scalar(select(GateCommand.command_id).where(GateCommand.parent_open_command_id==cmd.command_id))
  if old:return [],'DUPLICATE_CLEAR'
  gate.state='CLOSING';gate.confirmed=False;gate.revision+=1;s.flush()
  close=make_command(s,r,d,session,gate.gate_id,'CLOSE',now,cmd.request_hash,cmd.command_id,event.event_id)
  return [str(close.command_id)],'CLEAR_ACCEPTED'
 return [],'PASSAGE_ACCEPTED'

def apply_sensor(s,r,d,event,value,previous,trusted,now):
 if not value['session_id']:return
 session=s.get(ParkingSession,UUID(value['session_id']));cmd=s.get(GateCommand,UUID(value['command_id']))
 if session is None or cmd is None:return
 expected='ENTRY' if value['occupied'] else 'EXIT'
 if session.state!=expected+'_PENDING':return
 if (cmd.session_id,cmd.gate_id,cmd.action,cmd.run_id,cmd.mode_epoch,cmd.boot_id,cmd.connection_id,session.slot_id)!=(session.session_id,expected,'OPEN',r.run_id,d.mode_epoch,d.boot_id,d.connection_id,value['slot_id']):
  recover(s,session,now,'SENSOR_MISMATCH');alert(s,now,'SENSOR_MISMATCH',value['slot_id']);return
 if not trusted or previous!=('EMPTY' if value['occupied'] else 'OCCUPIED'):return
 if now>=cmd.created_at+timedelta(seconds=60) and not (
  expected=='ENTRY' and s.scalar(text("select to_regprocedure('sp_v3_ext.current_crossing(uuid,text)')"))
  and s.scalar(text("select exists(select 1 from sp_v3_ext.current_crossing(:sid,'ENTRY'))"),{'sid':session.session_id})
 ):recover(s,session,now,'SESSION_TIMEOUT');return
 evidence(s,event,cmd,'SLOT_OCCUPIED' if value['occupied'] else 'SLOT_EMPTY');complete(s,r,d,session,now)

def session_view(s):
 return dict(session_id=str(s.session_id),plate=s.plate_normalized,card_id=str(s.card_id),slot_id=s.slot_id,state=s.state,recovery_from_state=s.recovery_from_state,recovery_reason=s.recovery_reason,created_at=z(s.created_at),entry_at=z(s.entry_at),exit_at=z(s.exit_at),revision=s.revision)

def alert_view(a):return dict(alert_id=str(a.alert_id),code=a.code,severity=a.severity,status=a.status,entity_id=a.entity_id,occurrences=a.occurrences,revision=a.revision)

def snapshot(database,transport,mode):
 with database.transaction() as s:
  r=s.get(RuntimeState,1);d=s.get(Device,'esp32-01')
  sessions=list(s.scalars(select(ParkingSession).where(ParkingSession.state.in_(NON_TERMINAL))))
  held={x.slot_id:str(x.session_id) for x in sessions}
  slots=[dict(slot_id=x.slot_id,occupancy=x.occupancy,trusted=x.trusted,reserved_by=held.get(x.slot_id),received_at=z(x.received_at)) for x in s.scalars(select(ParkingSlot).order_by(ParkingSlot.slot_id))]
  pending={x.gate_id:str(x.command_id) for x in s.scalars(select(GateCommand).where(GateCommand.state=='PENDING'))}
  gates=[dict(gate_id=g.gate_id,state=g.state,trusted=g.trusted,confirmed=g.confirmed,pending_command_id=pending.get(g.gate_id),owner_session_id=str(g.owner_session_id) if g.owner_session_id else None) for g in s.scalars(select(GateDevice).order_by(GateDevice.gate_id))]
  alerts=list(s.scalars(select(Alert).where(Alert.status!='RESOLVED').order_by(Alert.last_seen_at.desc())))
  occupied=sum(x['occupancy']=='OCCUPIED' for x in slots);empty=sum(x['occupancy']=='EMPTY' for x in slots);available=sum(x['trusted'] and x['occupancy']=='EMPTY' and not x['reserved_by'] for x in slots)
  return dict(schema_version='3.0',source=mode,stream_id=str(r.stream_id),revision=r.revision,generated_at=z(s.scalar(text('select clock_timestamp()'))),slots=slots,gates=gates,connection=dict(mqtt='CONNECTED' if transport.connected.is_set() else 'DISCONNECTED',device=d.state,synchronized=d.state=='ONLINE' and all(x['trusted'] for x in slots),run_id=str(r.run_id),mode_epoch=d.mode_epoch),sessions=[session_view(x) for x in sessions],alerts=[alert_view(x) for x in alerts[:20]],occupied=occupied,empty=empty,unknown=4-occupied-empty,available=available,full=occupied==4,capacity_exhausted=available==0,open_alert_count=len(alerts))
