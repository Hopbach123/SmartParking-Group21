"""P02 persistence operations only: no HTTP routes, MQTT publisher or auth server."""
import base64
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID,uuid4
from sqlalchemy import select,text,exists
from sqlalchemy.exc import IntegrityError,OperationalError
from .models import (RuntimeState,OperatorUser,Device,Card,ParkingSlot,ParkingSession,GateDevice,
 GateCommand,Outbox,IdempotencyRecord,AuditLog,NON_TERMINAL)

def canonical_plate(raw):
 if not isinstance(raw,str) or not 5<=len(raw)<=20 or not re.fullmatch(r'[A-Za-z0-9 .-]+',raw):raise ValueError('INVALID_PLATE')
 value=re.sub('[ .-]','',raw.upper())
 if not re.fullmatch('[A-Z0-9]{5,12}',value):raise ValueError('INVALID_PLATE')
 return value
def token_digest(raw):
 if not isinstance(raw,str) or not re.fullmatch('[A-Za-z0-9_-]{43}',raw):raise ValueError('INVALID_CARD_TOKEN')
 decoded=base64.urlsafe_b64decode(raw+'=')
 if len(decoded)!=32 or base64.urlsafe_b64encode(decoded).decode().rstrip('=')!=raw:raise ValueError('INVALID_CARD_TOKEN')
 return hashlib.sha256(raw.encode()).hexdigest()
def fingerprint(body):return hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
@dataclass(frozen=True)
class Result:
 status:int
 body:dict
class Repository:
 def __init__(self,database):self.database=database
 def _control(self,s):return s.scalar(select(RuntimeState).where(RuntimeState.singleton==1).with_for_update())
 def _actor(self,s,actor,admin=False):
  user=s.get(OperatorUser,actor)
  if not user or not user.active or user.role not in (('ADMIN',) if admin else ('ADMIN','OPERATOR')):raise PermissionError('FORBIDDEN')
 def _cached(self,s,actor,op,request_id,digest):
  row=s.get(IdempotencyRecord,(actor,op,request_id))
  if row:
   if row.request_hash!=digest:return self._error('IDEMPOTENCY_CONFLICT',request_id,409)
   return Result(row.http_status,row.response_json)
 def _error(self,code,request_id,status):
  return Result(status,{'schema_version':'3.0','error':{'code':code,'message':'Request denied','correlation_id':str(request_id),'request_id':str(request_id),'retryable':False}})
 def _finish(self,s,control,actor,op,rid,digest,result,resource,*,audit_details=None):
  now=s.scalar(select(text('clock_timestamp()')))
  s.add(IdempotencyRecord(actor_id=actor,operation=op,request_id=rid,request_hash=digest,http_status=result.status,response_json=result.body,created_at=now))
  details={'code':result.body.get('error',{}).get('code','ACCEPTED'),**(audit_details or {})}
  s.add(AuditLog(actor_id=actor,action=op,resource=resource,outcome=str(result.status),correlation_id=rid,received_at=now,details=details))
  control.revision+=1;control.updated_at=now;s.flush();return result
 def register_card(self,actor,request_id,label,card_token,*,fault=None):
  actor,request_id=UUID(str(actor)),UUID(str(request_id));token_hash=token_digest(card_token)
  if not isinstance(label,str) or not 1<=len(label)<=80 or any(ord(c)<32 or ord(c)==127 for c in label) or not label.strip(' '):raise ValueError('INVALID_LABEL')
  label=label.strip(' ');digest=fingerprint({'label':label,'token_digest':token_hash});op='cards.create'
  with self.database.transaction() as s:
   control=self._control(s);self._actor(s,actor,admin=True)
   cached=self._cached(s,actor,op,request_id,digest)
   if cached:return cached
   if s.scalar(select(Card.card_id).where(Card.token_hash==token_hash)):
    return self._finish(s,control,actor,op,request_id,digest,self._error('CARD_TOKEN_REGISTERED',request_id,409),'card')
   now=s.scalar(select(text('clock_timestamp()')));card_id=uuid4()
   s.add(Card(card_id=card_id,token_hash=token_hash,registration_actor_id=actor,registration_request_id=request_id,label=label,status='ACTIVE',created_at=now,revision=0));s.flush()
   if fault:fault('after_card_insert')
   return self._finish(s,control,actor,op,request_id,digest,Result(201,dict(request_id=str(request_id),card_id=str(card_id),label=label,status='ACTIVE')),str(card_id))
 def reserve_entry(self,actor,request_id,plate,card_token,*,fault=None,_verified_card_id=None):
  actor,request_id=UUID(str(actor)),UUID(str(request_id));normalized=canonical_plate(plate);token_hash=token_digest(card_token) if _verified_card_id is None else fingerprint({'verified_card_id':str(_verified_card_id)})
  digest=fingerprint({'plate':normalized,'token_digest':token_hash});op='entry.scan'
  for attempt in range(3):
   try:
    with self.database.transaction() as s:
     control=self._control(s);self._actor(s,actor)
     cached=self._cached(s,actor,op,request_id,digest)
     if cached:return cached
     def deny(code,status=409):return self._finish(s,control,actor,op,request_id,digest,self._error(code,request_id,status),'entry')
     device=s.get(Device,'esp32-01')
     if not device or device.state!='ONLINE':return deny('DEVICE_UNAVAILABLE',503)
     card=s.scalar(select(Card).where(Card.card_id==_verified_card_id if _verified_card_id is not None else Card.token_hash==token_hash).with_for_update())
     if not card or card.status!='ACTIVE':return deny('CARD_DENIED',403)
     active=select(ParkingSession).where(ParkingSession.state.in_(NON_TERMINAL))
     if s.scalar(active.where(ParkingSession.card_id==card.card_id)):return deny('CARD_ACTIVE_SESSION')
     if s.scalar(active.where(ParkingSession.plate_normalized==normalized)):return deny('PLATE_ACTIVE_SESSION')
     gate=s.scalar(select(GateDevice).where(GateDevice.gate_id=='ENTRY').with_for_update())
     if gate.owner_session_id is not None or s.scalar(select(GateCommand.command_id).where(GateCommand.gate_id=='ENTRY',GateCommand.state=='PENDING')):return deny('GATE_BUSY')
     if not gate.trusted or not gate.confirmed or gate.state!='CLOSED':return deny('GATE_UNTRUSTED',503)
     if s.scalar(select(ParkingSlot.slot_id).where((ParkingSlot.trusted==False)|(ParkingSlot.occupancy=='UNKNOWN'))):return deny('BASELINE_UNTRUSTED',503)
     held=exists(select(ParkingSession.session_id).where(ParkingSession.slot_id==ParkingSlot.slot_id,ParkingSession.state.in_(NON_TERMINAL)))
     slot=s.scalar(select(ParkingSlot).where(ParkingSlot.trusted==True,ParkingSlot.occupancy=='EMPTY',~held).order_by(ParkingSlot.slot_id).with_for_update(skip_locked=True))
     if slot is None:return deny('PARKING_CAPACITY_EXHAUSTED')
     now=s.scalar(select(text('clock_timestamp()')));sid,cid=uuid4(),uuid4()
     row=ParkingSession(session_id=sid,card_id=card.card_id,slot_id=slot.slot_id,plate_raw=plate,plate_normalized=normalized,state='CREATED',recovery_from_state=None,recovery_reason=None,created_by=actor,created_at=now,updated_at=now,entry_at=None,exit_at=None,revision=0)
     s.add(row);s.flush();row.state='RESERVED';s.flush();row.state='ENTRY_PENDING';s.flush()
     if fault:fault('after_reservation')
     command=GateCommand(command_id=cid,gate_id='ENTRY',session_id=sid,action='OPEN',state='PENDING',dispatch_state='READY',terminal_at=None,run_id=control.run_id,mode_epoch=device.mode_epoch,boot_id=device.boot_id,connection_id=device.connection_id,request_hash=digest,clear_event_id=None,parent_open_command_id=None,created_at=now,deadline_at=now+timedelta(seconds=5),ack_at=None,error_code=None)
     # Owner and command remain atomic; acquire owner before guarded INSERT.
     gate.owner_session_id=sid;gate.state='OPENING';gate.confirmed=False;gate.revision+=1;s.flush()
     s.add(command);s.flush()
     payload=dict(schema_version='3.0',event_id=str(uuid4()),command_id=str(cid),gate_id='ENTRY',action='OPEN',session_id=str(sid),slot_id=slot.slot_id,device_id='esp32-01',target_boot_id=str(device.boot_id),target_connection_id=str(device.connection_id),run_id=str(control.run_id),mode_epoch=device.mode_epoch,issued_at=now.isoformat().replace('+00:00','Z'),expires_at=(now+timedelta(seconds=5)).isoformat().replace('+00:00','Z'),clear_event_id=None)
     s.add(Outbox(outbox_id=uuid4(),command_id=cid,payload=payload,state='READY',run_id=control.run_id,created_at=now,attempted_at=None))
     result=Result(202,dict(schema_version='3.0',request_id=str(request_id),decision='ACCEPTED',session_id=str(sid),assigned_slot=slot.slot_id,gate_id='ENTRY',command_id=str(cid),session_state='ENTRY_PENDING',command_state='PENDING',stream_id=str(control.stream_id),revision=control.revision+1))
     if fault:fault('before_commit')
     return self._finish(s,control,actor,op,request_id,digest,result,str(sid))
   except (IntegrityError,OperationalError) as exc:
    code=getattr(getattr(exc,'orig',None),'sqlstate',None)
    if code not in ('23505','40001','40P01'):raise
    if attempt==2:return self._error('DB_RETRY_EXHAUSTED',request_id,503)
 def claim_outbox(self,command_id):
  """Persist one attempt marker only. No network call or background dispatcher."""
  with self.database.transaction() as s:
   control=self._control(s);row=s.scalar(select(Outbox).where(Outbox.command_id==UUID(str(command_id))).with_for_update())
   if row is None or row.state!='READY' or row.run_id!=control.run_id:return None
   cmd=s.get(GateCommand,row.command_id);session=s.get(ParkingSession,cmd.session_id);device=s.get(Device,'esp32-01')
   gate=s.get(GateDevice,cmd.gate_id)
   if not gate.trusted or gate.owner_session_id!=cmd.session_id:return None
   now=s.scalar(select(text('clock_timestamp()')))
   if cmd.state!='PENDING' or session.state=='RECOVERY' or now>=cmd.deadline_at or device.state!='ONLINE' or (device.boot_id,device.connection_id,device.mode_epoch)!=(cmd.boot_id,cmd.connection_id,cmd.mode_epoch):return None
   row.state='ATTEMPTED';row.attempted_at=now;cmd.dispatch_state='ATTEMPTED';s.flush();return dict(row.payload)
 def restart_recover(self):
  """Run before any future dispatcher. Suppress every old actuation; never publish."""
  with self.database.transaction() as s:
   control=self._control(s);now=s.scalar(select(text('clock_timestamp()')))
   for row in s.scalars(select(Outbox).where(Outbox.state.in_(('READY','ATTEMPTED'))).with_for_update()):
    row.state='SUPPRESSED' if row.state=='READY' else 'AMBIGUOUS'
    cmd=s.get(GateCommand,row.command_id)
    if cmd.state=='PENDING':cmd.state='TIMEOUT';cmd.dispatch_state=row.state;cmd.terminal_at=now;cmd.error_code='BACKEND_RESTART'
   for session in s.scalars(select(ParkingSession).where(ParkingSession.state.in_(NON_TERMINAL))):
    if session.state!='RECOVERY':session.recovery_from_state=session.state;session.state='RECOVERY';session.recovery_reason='BACKEND_RESTART';session.updated_at=now;session.revision+=1
   for slot in s.scalars(select(ParkingSlot)):slot.trusted=False;slot.occupancy='UNKNOWN';slot.revision+=1
   for gate in s.scalars(select(GateDevice)):gate.trusted=False;gate.confirmed=False;gate.state='UNKNOWN';gate.revision+=1
   device=s.get(Device,'esp32-01');device.state='UNKNOWN';device.mode_epoch+=1;device.baseline_at=None
   control.run_id=uuid4();control.stream_id=uuid4();control.revision=0;control.updated_at=now;s.flush()
   return {'run_id':str(control.run_id),'stream_id':str(control.stream_id)}
