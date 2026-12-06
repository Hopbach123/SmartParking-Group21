"""QR/RFID extension services. All state changes use the existing leased writer."""
import hashlib,secrets,json
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID,uuid4
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import text,select
from .models import RuntimeState,Device,Card,ParkingSession,ParkingSlot,GateDevice,NON_TERMINAL,IdempotencyRecord,AuditLog
from .repository import Repository,canonical_plate,fingerprint
from .parking import ParkingRepository,recover,alert,session_view
from .extension_wire import decode_event,PREFIX

DEFAULT_POLICY=json.loads(Path(__file__).with_name('extension-policy.json').read_text(encoding='utf-8'))

@dataclass(frozen=True)
class ExtensionPolicy:
 claim_ttl:int=DEFAULT_POLICY['claim_ttl']
 arrival_ttl:int=DEFAULT_POLICY['arrival_ttl']
 departure_warning:int=DEFAULT_POLICY['departure_warning']
 departure_review:int=DEFAULT_POLICY['departure_review']
 challenge_ttl:int=DEFAULT_POLICY['challenge_ttl']
 freshness:int=DEFAULT_POLICY['freshness']
 def __post_init__(self):
  if any(type(v) is not int or v<=0 for v in self.__dict__.values()):raise ValueError('Invalid extension policy')
  if self.departure_warning>=self.departure_review:raise ValueError('Invalid departure thresholds')

def digest(value):return hashlib.sha256(value.encode()).hexdigest()
def context(r,d):return dict(boot_id=str(d.boot_id),connection_id=str(d.connection_id),run_id=str(r.run_id),mode_epoch=d.mode_epoch)
def encoded(value):return json.dumps(value,sort_keys=True)
def one(s,sql,**params):return s.execute(text(sql),params).mappings().first()
def execute(s,sql,**params):return s.execute(text(sql),params)
def available(s):return bool(s.scalar(text("select to_regclass('sp_v3_ext.arrivals')")))
def pool_available(s):return bool(s.scalar(text("select to_regclass('sp_v3_ext.pool_cards')")))

class ExtensionError(ValueError):pass
class Extension:
 def __init__(self,db,policy=None):self.db=db;self.policy=policy or ExtensionPolicy()
 def control(self,s):
  r=s.scalar(select(RuntimeState).with_for_update())
  cfg=s.scalar(text('select configuration from sp_v3_ext.policy where singleton'))
  self.policy=ExtensionPolicy(**cfg)
  return r
 def enrollment(self,actor,rid,label,plate):
  plate=canonical_plate(plate)
  if not isinstance(label,str) or not 1<=len(label.strip())<=80:raise ExtensionError('INVALID_LABEL')
  with self.db.transaction() as s:
   self.control(s);Repository(self.db)._actor(s,actor,admin=True)
   prior=one(s,'select * from sp_v3_ext.enrollments where actor_id=:actor and request_id=:rid',actor=actor,rid=rid)
   if prior:
    if prior['label']!=label or prior['normalized_plate']!=plate:raise ExtensionError('IDEMPOTENCY_CONFLICT')
    return dict(enrollment_id=str(prior['enrollment_id']),state=prior['state'],claim_token=None,expires_at=prior['expires_at'].isoformat())
   eid=uuid4();token=secrets.token_urlsafe(32)
   row=one(s,"insert into sp_v3_ext.enrollments(enrollment_id,actor_id,request_id,label,normalized_plate,claim_hash,expires_at,state) values(:id,:actor,:rid,:label,:plate,:hash,clock_timestamp()+:ttl*interval '1 second','PENDING') returning *",id=eid,actor=actor,rid=rid,label=label,plate=plate,hash=digest(token),ttl=self.policy.claim_ttl)
   return dict(enrollment_id=str(eid),state='PENDING',claim_token=token,expires_at=row['expires_at'].isoformat())
 def claim(self,eid,token):
  if not isinstance(token,str) or len(token)!=43:raise ExtensionError('INVALID_CLAIM')
  with self.db.transaction() as s:
   self.control(s)
   row=one(s,"update sp_v3_ext.enrollments set claimed_at=clock_timestamp(),state='CLAIMED',revision=revision+1 where enrollment_id=:id and claim_hash=:hash and state='PENDING' and expires_at>clock_timestamp() returning enrollment_id",id=eid,hash=digest(token))
   if not row:raise ExtensionError('CLAIM_USED_EXPIRED_OR_INVALID')
   return {'state':'CLAIMED','enrollment_id':str(eid)}
 def ready_reader(self,s,reader):
  d=s.get(Device,'esp32-01');now=s.scalar(text('select clock_timestamp()'))
  if d.state!='ONLINE' or d.last_seen is None or now-d.last_seen>timedelta(seconds=self.policy.freshness):raise ExtensionError('DEVICE_UNTRUSTED')
  if not one(s,'select 1 from sp_v3_ext.reader_bindings where reader_id=:reader and enabled',reader=reader):raise ExtensionError('INVALID_READER')
  if one(s,"select 1 from sp_v3_ext.arrivals a join sp_v3_ext.reader_bindings b using(gate_id) where b.reader_id=:reader and a.present and a.state in('WAITING_CREDENTIAL','READY_FOR_REVIEW','BOUND_TO_SESSION') and a.last_seen_at>:now-:fresh*interval '1 second'",reader=reader,now=now,fresh=self.policy.freshness):raise ExtensionError('READER_BUSY')
  return d,now
 def supersede_challenges(self,s,reader,now):
  execute(s,"update sp_v3_ext.enrollments set challenge_id=null,challenge_expires_at=null,revision=revision+1 where reader_id=:reader and state='CLAIMED' and challenge_id is not null",reader=reader)
  if pool_available(s):
   execute(s,'update sp_v3_ext.pool_intakes set superseded_at=:now where reader_id=:reader and superseded_at is null and expires_at>:now',reader=reader,now=now)
 def uid_registered(self,s,uid):
  return bool(one(s,'select 1 from sp_v3_ext.rfid_bindings where uid_digest=:uid',uid=uid)
     or pool_available(s) and one(s,'select 1 from sp_v3_ext.pool_cards where uid_digest=:uid',uid=uid))
 def challenge(self,actor,eid,reader):
  with self.db.transaction() as s:
   r=self.control(s);Repository(self.db)._actor(s,actor,admin=True);d,now=self.ready_reader(s,reader)
   self.supersede_challenges(s,reader,now)
   challenge=uuid4();ctx=context(r,d)
   row=one(s,"update sp_v3_ext.enrollments set reader_id=:reader,challenge_id=:challenge,challenge_expires_at=least(expires_at,:now+:ttl*interval '1 second'),context=cast(:ctx as jsonb),revision=revision+1 where enrollment_id=:id and state='CLAIMED' and expires_at>:now returning revision",id=eid,reader=reader,challenge=challenge,ttl=self.policy.challenge_ttl,ctx=encoded(ctx),now=now)
   if not row:raise ExtensionError('ENROLLMENT_NOT_CLAIMED')
   return dict(schema_version='qr-rfid-arrival/1',challenge_id=str(challenge),reader_id=reader,**ctx,ttl_seconds=self.policy.challenge_ttl)
 def bind(self,actor,eid,event_id,revision,request_id=None):
  rid=request_id or event_id;fp=fingerprint({'event':str(event_id),'revision':revision})
  with self.db.transaction() as s:
   self.control(s);Repository(self.db)._actor(s,actor,admin=True)
   e=one(s,'select * from sp_v3_ext.enrollments where enrollment_id=:id for update',id=eid)
   if e and e['state']=='BOUND':
    if e['bind_actor']==actor and e['bind_request_id']==rid and e['bind_request_hash']==fp:return {'state':'BOUND','card_id':str(e['bound_card_id'])}
    raise ExtensionError('ENROLLMENT_ALREADY_BOUND')
   if not e or e['state']!='CLAIMED' or e['revision']!=revision:raise ExtensionError('REVISION_CONFLICT')
   ev=one(s,"select * from sp_v3_ext.reader_events where event_id=:event and outcome='ENROLLMENT_READ' and reader_id=:reader and challenge_id=:challenge and context=cast(:ctx as jsonb) and received_at<=:expires and received_at>clock_timestamp()-:ttl*interval '1 second'",event=event_id,reader=e['reader_id'],challenge=e['challenge_id'],ctx=encoded(e['context']),expires=e['challenge_expires_at'],ttl=self.policy.challenge_ttl)
   d=s.get(Device,'esp32-01');r=s.get(RuntimeState,1)
   now=s.scalar(text('select clock_timestamp()'))
   if not ev or d.state!='ONLINE' or d.last_seen is None or now-d.last_seen>timedelta(seconds=self.policy.freshness) or ev['context']!=context(r,d) or min(e['challenge_expires_at'],e['expires_at'])<=now:
    raise ExtensionError('READER_EVIDENCE_REQUIRED')
   if one(s,"select 1 from sp_v3_ext.reader_events where reader_id=:reader and context=cast(:ctx as jsonb) and seq>:seq and outcome in ('ARRIVAL_ACCEPTED','ENROLLMENT_ARMED') and (challenge_id is null or challenge_id<>:challenge)",reader=e['reader_id'],ctx=encoded(ev['context']),seq=ev['seq'],challenge=e['challenge_id']):
    raise ExtensionError('READER_EVIDENCE_REQUIRED')
   if self.uid_registered(s,ev['uid_digest']):raise ExtensionError('RFID_ALREADY_BOUND')
   cid=uuid4();now=s.scalar(text('select clock_timestamp()'))
   s.add(Card(card_id=cid,token_hash=digest(secrets.token_urlsafe(32)),registration_actor_id=actor,registration_request_id=e['request_id'],label=e['label'],status='ACTIVE',created_at=now,revision=0));s.flush()
   execute(s,'insert into sp_v3_ext.rfid_bindings values(:id,:card,:uid,:plate,:enrollment,:now)',id=uuid4(),card=cid,uid=ev['uid_digest'],plate=e['normalized_plate'],enrollment=eid,now=now)
   execute(s,"update sp_v3_ext.enrollments set state='BOUND',bound_card_id=:card,bind_actor=:actor,bind_request_id=:rid,bind_request_hash=:fp,revision=revision+1 where enrollment_id=:id",card=cid,id=eid,actor=actor,rid=rid,fp=fp)
   return {'state':'BOUND','card_id':str(cid)}
 def receive(self,topic,payload,retained=False,qos=1):
  v=decode_event(topic,payload,retained,qos);ctx={k:v[k] for k in ('boot_id','connection_id','run_id','mode_epoch')};h=fingerprint(v)
  with self.db.transaction() as s:
   r=self.control(s);d=s.get(Device,'esp32-01');now=s.scalar(text('select clock_timestamp()'))
   prior=one(s,'select * from sp_v3_ext.reader_events where event_id=:id',id=v['event_id'])
   if prior:
    if prior['payload_hash']==h:return 'DUPLICATE'
    self.invalidate(s,now,'EXT_EVENT_CONFLICT');return 'CONFLICT'
   if d.state!='ONLINE' or context(r,d)!=ctx or d.last_seen is None or now-d.last_seen>timedelta(seconds=self.policy.freshness):return 'UNTRUSTED_CONTEXT'
   reader=one(s,'select * from sp_v3_ext.reader_bindings where reader_id=:reader and enabled',reader=v['reader_id'])
   if not reader:return 'INVALID_READER'
   state=one(s,'select * from sp_v3_ext.source_state where singleton=1')
   if state and state['context']!=ctx:self.invalidate(s,now,'SOURCE_CONTEXT_CHANGED',keep_context=ctx)
   if state and state['context']==ctx and v['seq']<=state['last_seq']:
    self.invalidate(s,now,'EXT_SEQUENCE_CONFLICT');return 'STALE'
   if state and state['context']==ctx and v['seq']!=state['last_seq']+1:
    self.invalidate(s,now,'EXT_SEQUENCE_GAP');execute(s,'update sp_v3_ext.source_state set last_seq=:seq where singleton=1',seq=v['seq']);return 'GAP'
   execute(s,"insert into sp_v3_ext.source_state values(1,cast(:ctx as jsonb),:seq) on conflict(singleton) do update set context=excluded.context,last_seq=excluded.last_seq",ctx=encoded(ctx),seq=v['seq'])
   arrival=one(s,'select * from sp_v3_ext.arrivals where arrival_id=:id',id=v['arrival_id']) if v['arrival_id'] else None
   outcome='REJECTED'
   if v['kind']=='ARRIVAL_ON' and arrival is None:
    busy=one(s,"select 1 from sp_v3_ext.arrivals where gate_id=:gate and present and context=cast(:ctx as jsonb)",gate=reader['gate_id'],ctx=encoded(ctx))
    generation=s.scalar(text('select coalesce(max(generation),0) from sp_v3_ext.arrivals where gate_id=:gate and context=cast(:ctx as jsonb)'),{'gate':reader['gate_id'],'ctx':encoded(ctx)})
    if not busy and v['generation']>generation:
     execute(s,"insert into sp_v3_ext.arrivals(arrival_id,gate_id,context,generation,state,created_at,last_seen_at,expires_at) values(:id,:gate,cast(:ctx as jsonb),:generation,'WAITING_CREDENTIAL',:now,:now,:now+:ttl*interval '1 second')",id=v['arrival_id'],gate=reader['gate_id'],ctx=encoded(ctx),generation=v['generation'],now=now,ttl=self.policy.arrival_ttl);outcome='ARRIVAL_ACCEPTED'
   elif arrival and arrival['gate_id']==reader['gate_id'] and arrival['context']==ctx and arrival['generation']==v['generation']:
    if v['kind']=='ARRIVAL_OFF':
     execute(s,"update sp_v3_ext.arrivals set state=case when state='BOUND_TO_SESSION' then state else 'CANCELLED' end,present=false,selected_read_event_id=null,last_seen_at=:now,revision=revision+1 where arrival_id=:id",now=now,id=v['arrival_id']);outcome='ARRIVAL_OFF'
    elif arrival['state'] in ('WAITING_CREDENTIAL','READY_FOR_REVIEW') and now<arrival['expires_at']:
     if v['kind']=='ARRIVAL_REFRESH':execute(s,'update sp_v3_ext.arrivals set last_seen_at=:now where arrival_id=:id',now=now,id=v['arrival_id']);outcome='REFRESH'
     elif v['kind']=='RFID_READ':outcome='ARRIVAL_READ'
   elif v['kind'] in ('RFID_READ','ENROLLMENT_ARMED') and v['challenge_id']:
    params={'reader':v['reader_id'],'challenge':v['challenge_id'],'now':now,'ctx':encoded(ctx)}
    personal=one(s,"select 1 from sp_v3_ext.enrollments where reader_id=:reader and challenge_id=:challenge and state='CLAIMED' and least(challenge_expires_at,expires_at)>:now and context=cast(:ctx as jsonb)",**params)
    inventory=not personal and pool_available(s) and one(s,"select 1 from sp_v3_ext.pool_intakes where reader_id=:reader and challenge_id=:challenge and expires_at>:now and superseded_at is null and context=cast(:ctx as jsonb)",**params)
    if personal or inventory:
     outcome='ENROLLMENT_ARMED' if v['kind']=='ENROLLMENT_ARMED' else 'ENROLLMENT_READ'
   execute(s,'insert into sp_v3_ext.reader_events values(:id,:hash,:reader,:arrival,:uid,:challenge,cast(:ctx as jsonb),:seq,:now,:outcome)',id=v['event_id'],hash=h,reader=v['reader_id'],arrival=v['arrival_id'],uid=v['uid_digest'],challenge=v['challenge_id'],ctx=encoded(ctx),seq=v['seq'],now=now,outcome=outcome)
   if outcome=='ARRIVAL_READ':execute(s,"update sp_v3_ext.arrivals set state='READY_FOR_REVIEW',selected_read_event_id=:event,last_seen_at=:now,revision=revision+1 where arrival_id=:id",event=v['event_id'],now=now,id=v['arrival_id'])
   return outcome
 def invalidate(self,s,now,reason,*,keep_context=None):
  # Slot observations can arrive before the first reader event after resync.
  # Retire old reader context without invalidating a fresh departure recorded
  # under the already-current device context. Gaps/offline still revoke all.
  scope=' and context<>cast(:keep as jsonb)' if keep_context else ''
  params={'keep':encoded(keep_context)} if keep_context else {}
  execute(s,"update sp_v3_ext.arrivals set state='CANCELLED',selected_read_event_id=null,revision=revision+1 where state in('WAITING_CREDENTIAL','READY_FOR_REVIEW')"+scope,**params)
  execute(s,'update sp_v3_ext.slot_departures set invalidated_at=:now,reason=:reason where invalidated_at is null'+scope,now=now,reason=reason,**params)
 def watchdog(self):
  with self.db.transaction() as s:
   self.control(s);now=s.scalar(text('select clock_timestamp()'));r=s.get(RuntimeState,1);d=s.get(Device,'esp32-01')
   execute(s,"update sp_v3_ext.enrollments set state='EXPIRED',revision=revision+1 where state in('PENDING','CLAIMED') and expires_at<=:now",now=now)
   execute(s,"update sp_v3_ext.arrivals set state='EXPIRED',selected_read_event_id=null,revision=revision+1 where state in('WAITING_CREDENTIAL','READY_FOR_REVIEW') and (expires_at<=:now or last_seen_at<:now-:fresh*interval '1 second' or context<>cast(:ctx as jsonb))",now=now,fresh=self.policy.freshness,ctx=encoded(context(r,d)))
   if d.state!='ONLINE':self.invalidate(s,now,'DEVICE_UNTRUSTED')
   execute(s,"update sp_v3_ext.slot_departures p set invalidated_at=:now,reason='SLOT_UNTRUSTED' from sp_v3.parking_slots slot where p.slot_id=slot.slot_id and not slot.trusted and p.invalidated_at is null",now=now)
   for p in s.execute(text("select p.* from sp_v3_ext.slot_departures p join sp_v3.parking_sessions s on s.session_id=p.session_id where p.invalidated_at is null and s.state in('ACTIVE','EXIT_PENDING')")).mappings():
    if now-p['received_at']>timedelta(seconds=self.policy.departure_warning):
     if not one(s,"select 1 from sp_v3.alerts where code='SENSOR_MISMATCH' and entity_id=:id and status<>'RESOLVED'",id=str(p['session_id'])):alert(s,now,'SENSOR_MISMATCH',p['session_id'],'WARNING')
 def authorize(self,actor,aid,rid,revision,event,plate):
  normalized=canonical_plate(plate);rid=UUID(str(rid));aid=UUID(str(aid));fp=fingerprint(dict(arrival=str(aid),revision=revision,event=str(event),plate=normalized));op='ext.arrival.authorize'
  with self.db.transaction() as s:
   r=self.control(s);repo=Repository(self.db);repo._actor(s,actor)
   cached=repo._cached(s,actor,op,rid,fp)
   if cached:return cached
   a=one(s,'select * from sp_v3_ext.arrivals where arrival_id=:id for update',id=aid);d=s.get(Device,'esp32-01');now=s.scalar(text('select clock_timestamp()'))
   fresh=now-timedelta(seconds=self.policy.freshness)
   if not a or not a['present'] or a['state']!='READY_FOR_REVIEW' or a['revision']!=revision or str(a['selected_read_event_id'])!=str(event) or a['expires_at']<=now or a['last_seen_at']<=fresh or d.state!='ONLINE' or not d.last_seen or d.last_seen<=fresh or a['context']!=context(r,d):raise ExtensionError('ARRIVAL_NOT_CURRENT')
   reading=one(s,"select e.uid_digest from sp_v3_ext.reader_events e join sp_v3_ext.reader_bindings b on b.reader_id=e.reader_id and b.enabled where e.event_id=:event and e.arrival_id=:id and e.outcome='ARRIVAL_READ' and e.context=cast(:ctx as jsonb) and b.gate_id=:gate and e.received_at>:fresh",event=event,id=aid,ctx=encoded(a['context']),gate=a['gate_id'],fresh=fresh)
   if not reading:raise ExtensionError('READER_EVIDENCE_REQUIRED')
   binding=one(s,'select * from sp_v3_ext.rfid_bindings where uid_digest=:uid',uid=reading['uid_digest'])
   inventory=pool_available(s) and one(s,'select * from sp_v3_ext.pool_cards where uid_digest=:uid for update',uid=reading['uid_digest'])
   if inventory:
    if inventory['state']!='READY':raise ExtensionError('CARD_'+inventory['state'])
    card_id=inventory['card_id']
    assigned=one(s,"select s.state,s.plate_normalized from sp_v3_ext.pool_assignments p join sp_v3.parking_sessions s using(session_id) where p.card_id=:card and p.returned_at is null",card=card_id)
    if a['gate_id']=='ENTRY' and assigned:raise ExtensionError('CARD_RETURN_PENDING' if assigned['state']=='COMPLETED' else 'CARD_IN_USE')
    if a['gate_id']=='EXIT' and (not assigned or assigned['plate_normalized']!=normalized):raise ExtensionError('CARD_OR_PLATE_MISMATCH')
   else:
    if not binding or binding['normalized_plate']!=normalized:raise ExtensionError('CARD_OR_PLATE_MISMATCH')
    card_id=binding['card_id']
   class Borrowed:
    @contextmanager
    def transaction(self):yield s
   parking=ParkingRepository(Borrowed())
   if a['gate_id']=='EXIT':
    result=parking.reserve_exit(actor,rid,plate,None,_verified_card_id=card_id,_verified_arrival_id=aid)
   else:
    result=parking.reserve_entry(actor,rid,plate,None,_verified_card_id=card_id)
   if result.status==202:execute(s,"update sp_v3_ext.arrivals set state='BOUND_TO_SESSION',session_id=:sid,revision=revision+1 where arrival_id=:id",sid=result.body['session_id'],id=aid)
   s.add(IdempotencyRecord(actor_id=actor,operation=op,request_id=rid,request_hash=fp,http_status=result.status,response_json=result.body,created_at=now))
   s.add(AuditLog(actor_id=actor,action=op,resource=str(aid),outcome=str(result.status),correlation_id=rid,received_at=now,details={'code':'ACCEPTED' if result.status==202 else 'DENIED'}))
   s.flush();return result
 def view(self):
  with self.db.transaction() as s:
   r=self.control(s);d=s.get(Device,'esp32-01');now=s.scalar(text('select clock_timestamp()'))
   def rows(table):
    orders={'enrollments':'created_at desc','arrivals':'created_at desc','reader_events':'received_at desc','slot_departures':'received_at desc','reader_bindings':'reader_id','rfid_bindings':'created_at desc'}
    if table=='slot_departures':return [dict(x) for x in s.execute(text("select p.* from sp_v3_ext.slot_departures p join sp_v3.parking_sessions s on s.session_id=p.session_id where s.state in('ACTIVE','EXIT_PENDING') order by p.received_at desc limit 100")).mappings()]
    return [dict(x) for x in s.execute(text('select * from sp_v3_ext.'+table+' order by '+orders[table]+' limit 100')).mappings()]
   enrollments=rows('enrollments')
   ready=set()
   if d.state=='ONLINE' and d.last_seen and now-d.last_seen<=timedelta(seconds=self.policy.freshness):
    ready=set(s.execute(text("""
     select distinct e.challenge_id
     from sp_v3_ext.enrollments e
     join sp_v3_ext.reader_events ack using (reader_id,challenge_id,context)
     where e.state='CLAIMED' and e.challenge_expires_at>:now
       and e.context=cast(:ctx as jsonb) and ack.outcome='ENROLLMENT_ARMED'
       and not exists (
        select 1 from sp_v3_ext.reader_events later
        where later.reader_id=ack.reader_id and later.context=ack.context
          and later.seq>ack.seq and (
           later.outcome='ARRIVAL_ACCEPTED'
           or (later.outcome='ENROLLMENT_ARMED' and later.challenge_id<>ack.challenge_id)
          )
       )
    """),{'now':now,'ctx':encoded(context(r,d))}).scalars())
   for e in enrollments:
    e.pop('claim_hash',None)
    e['reader_ready']=e['challenge_id'] in ready
   events=rows('reader_events')[:30]
   bindings=rows('rfid_bindings')
   personal={b.pop('uid_digest'):b for b in bindings}
   pool=pool_available(s)
   inventory={i.uid_digest:i for i in execute(s,'select card_id,uid_digest from sp_v3_ext.pool_cards').all()} if pool else {}
   for e in events:
    uid=e.pop('uid_digest',None)
    if uid:
     e['uid_fingerprint']=uid[:12]
     i=inventory.get(uid);b=personal.get(uid)
     if i:e.update(card_id=str(i.card_id),card_type='POOL')
     elif b:e.update(card_id=str(b['card_id']),card_type='PERSONAL')
   intakes=[];cards=[]
   if pool:
    from .rfid_pool import RFIDPool
    cards=RFIDPool.inventory_view(s)
    if d.state=='ONLINE' and d.last_seen and now-d.last_seen<=timedelta(seconds=self.policy.freshness):
     intakes=[dict(i) for i in execute(s,"select challenge_id,reader_id,label,expires_at from sp_v3_ext.pool_intakes where superseded_at is null and expires_at>:now and context=cast(:ctx as jsonb) order by opened_at desc",now=now,ctx=encoded(context(r,d))).mappings()]
   departures=rows('slot_departures')
   sessions=[]
   crossing=s.scalar(text("select to_regprocedure('sp_v3_ext.current_crossing(uuid,text)')"))
   expected={str(row['session_id']) for row in departures if row['invalidated_at'] is None}
   for session in s.scalars(select(ParkingSession).where(ParkingSession.state.in_(NON_TERMINAL))):
    data=session_view(session)
    entry_pending=session.state=='ENTRY_PENDING'
    if entry_pending or session.state=='EXIT_PENDING':
     gate='ENTRY' if entry_pending else 'EXIT'
     if entry_pending and crossing and one(s,"select 1 from sp_v3_ext.current_crossing(:sid,'ENTRY')",sid=session.session_id):
      data['stage']='INSIDE_WAITING_SLOT'
     elif one(s,"select 1 from sp_v3.session_evidence where session_id=:sid and gate_id=:gate and kind='ENTERED'",sid=session.session_id,gate=gate):
      data['stage']='PASSING_'+gate
     else:data['stage']=gate+'_AUTHORIZED'
    elif session.state=='ACTIVE':
     data['stage']='WAITING_EXIT' if data['session_id'] in expected else 'PARKED'
    else:data['stage']=session.state
    sessions.append(data)
   return dict(schema_version='qr-rfid-arrival/1',enrollments=enrollments,arrivals=rows('arrivals'),readers=rows('reader_bindings'),bindings=bindings,events=events,pool_intakes=intakes,pool_cards=cards,departures=departures,sessions=sessions,device_state=d.state,evidence_trust='SIMULATED/UNAUTHENTICATED_DEMO')

def observe_slot(s,r,d,event,value,previous,trusted,now):
 if not available(s):return
 if value['occupied'] and previous=='EMPTY' and trusted:
  held=s.scalar(select(ParkingSession).where(ParkingSession.slot_id==value['slot_id'],ParkingSession.state.in_(NON_TERMINAL)))
  if held is None:alert(s,now,'SENSOR_MISMATCH',value['slot_id'],'WARNING')
 session=s.scalar(select(ParkingSession).where(ParkingSession.slot_id==value['slot_id'],ParkingSession.state.in_(('ACTIVE','EXIT_PENDING'))))
 if not session:return
 if value['occupied']:
  execute(s,"update sp_v3_ext.slot_departures set invalidated_at=:now,reason='REOCCUPIED' where session_id=:id and invalidated_at is null",now=now,id=session.session_id)
  if session.state=='EXIT_PENDING':recover(s,session,now,'SLOT_REOCCUPIED_DURING_EXIT')
 elif session.state=='ACTIVE' and previous=='OCCUPIED' and trusted:
  execute(s,"insert into sp_v3_ext.slot_departures(departure_id,session_id,slot_id,original_event_id,context,received_at) values(:id,:sid,:slot,:event,cast(:ctx as jsonb),:now)",id=uuid4(),sid=session.session_id,slot=session.slot_id,event=event.event_id,ctx=encoded(context(r,d)),now=now)
