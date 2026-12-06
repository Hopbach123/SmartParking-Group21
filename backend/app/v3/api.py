"""Isolated FastAPI v3 process. No legacy routes or operational v1 config."""
from contextlib import asynccontextmanager,contextmanager
from datetime import datetime,timezone,timedelta
from uuid import UUID,uuid4
import asyncio,base64,hashlib,json,secrets
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import FastAPI,Request,WebSocket
from fastapi.responses import JSONResponse,Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select,text,func
from .models import *
from .database import Database
from .mqtt_runtime import BackendTransport
from .parking import ParkingRepository,snapshot,session_view,alert_view,z,alert
from .repository import fingerprint,Result
from . import wire
from .ingestion import Ingestion
from .mqtt_wire import canonical,decode,PREFIX,DEVICE

class ApiError(Exception):
 def __init__(self,status,code,retry_after=None):self.status=status;self.code=code;self.retry_after=retry_after
def digest(value):return hashlib.sha256(value.encode()).hexdigest()
def strict_json(raw):
 from .mqtt_wire import object_pairs
 if len(raw)>16384:raise ApiError(422,'INVALID_REQUEST')
 try:return json.loads(raw.decode('utf-8'),object_pairs_hook=object_pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
 except (ValueError,UnicodeError):raise ApiError(422,'INVALID_REQUEST')
def cursor_encode(t,id):return base64.urlsafe_b64encode((z(t)+'|'+str(id)).encode()).decode().rstrip('=')
def cursor_decode(value):
 try:
  t,id=base64.urlsafe_b64decode(value+'='*(-len(value)%4)).decode().split('|');return datetime.fromisoformat(t.replace('Z','+00:00')),UUID(id)
 except Exception:raise ApiError(422,'INVALID_CURSOR')

def create_app(settings):
 mode=settings.get('mode','SIMULATION')
 if mode not in ('SIMULATION','LIVE'):raise ValueError('Runtime mode must be SIMULATION or LIVE')
 origins=settings.get('origins',['http://127.0.0.1:5173']);db=Database(settings['database_url'])
 if settings.get('mqtt_public_demo') and (mode!='SIMULATION' or settings.get('environment')!='test'):raise ValueError('Public broker requires SIMULATION test environment')
 transport=BackendTransport(db,settings['mqtt_host'],settings['mqtt_port'],settings['mqtt_user'],settings['mqtt_password'],tls=settings.get('mqtt_tls',False),ca_file=settings.get('mqtt_ca_file'),client_id=settings.get('mqtt_client_id'),public_demo=settings.get('mqtt_public_demo',False))
 repo=ParkingRepository(db);hasher=PasswordHasher();dummy=hasher.hash(secrets.token_urlsafe(32))
 @asynccontextmanager
 async def lifespan(app):
  transport.start()
  try:yield
  finally:transport.close();db.dispose()
 app=FastAPI(title='SmartParking v3',version='3.0',lifespan=lifespan)
 app.state.database=db;app.state.transport=transport;app.state.repository=repo
 app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=False,allow_methods=['GET','POST','PATCH'],allow_headers=['Authorization','Content-Type'])
 @app.middleware('http')
 async def no_store(request,call_next):
  if request.headers.get('origin') and request.headers['origin'] not in origins:return JSONResponse({'schema_version':'3.0','error':{'code':'FORBIDDEN','message':'Request denied','correlation_id':str(uuid4()),'request_id':None,'retryable':False}},status_code=403)
  try:response=await call_next(request)
  except Exception as error:
   transport._report_failure('http_request',error)
   response=await errors(request,ApiError(503,'DATABASE_UNAVAILABLE'))
  response.headers['Cache-Control']='no-store';return response
 @app.exception_handler(ApiError)
 async def errors(request,exc):
  return JSONResponse(dict(schema_version='3.0',error=dict(code=exc.code,message='Request denied',correlation_id=str(uuid4()),request_id=None,retryable=exc.status==503)),status_code=exc.status,headers={'Retry-After':str(exc.retry_after)} if exc.retry_after else None)
 async def body(request,model):
  try:return model.model_validate(strict_json(await request.body()))
  except ApiError:raise
  except ValueError:raise ApiError(422,'INVALID_REQUEST')
 def rate(s,key,operation,limit,seconds):
  now=s.scalar(text('select clock_timestamp()'));window=datetime.fromtimestamp(int(now.timestamp())//seconds*seconds,timezone.utc)
  row=s.get(RateLimitBucket,(digest(key),operation,window))
  if row:row.attempts+=1
  else:row=RateLimitBucket(bucket_hash=digest(key),operation=operation,window_start=window,attempts=1);s.add(row)
  s.flush();return row.attempts<=limit
 def auth(request,roles):
  header=request.headers.get('authorization','')
  if not header.startswith('Bearer '):raise ApiError(401,'AUTH_REQUIRED')
  with db.transaction() as s:
   s.scalar(select(RuntimeState).with_for_update())
   session=s.scalar(select(AuthSession).where(AuthSession.token_hash==digest(header[7:])))
   now=s.scalar(text('select clock_timestamp()'))
   if session is None or session.revoked_at:raise ApiError(401,'AUTH_INVALID')
   if now>=session.expires_at:raise ApiError(401,'AUTH_EXPIRED')
   user=s.get(OperatorUser,session.user_id)
   if not user.active or user.role not in roles or mode=='LIVE' and user.role=='SIMULATION':raise ApiError(403,'FORBIDDEN')
   return dict(id=user.user_id,role=user.role,username=user.username,auth_id=session.auth_id,expires_at=session.expires_at)
 def scan_rate(user):
  with db.transaction() as s:
   s.scalar(select(RuntimeState).with_for_update());allowed=rate(s,str(user['id']),'scans',30,60)
  if not allowed:raise ApiError(429,'RATE_LIMITED',60)
 def audit(s,user,action,resource,outcome,correlation=None,details=None):
  s.add(AuditLog(actor_id=user['id'] if user else None,action=action,resource=str(resource),outcome=str(outcome),correlation_id=correlation or uuid4(),received_at=s.scalar(text('select clock_timestamp()')),details=details or {}))

 @app.get('/health')
 def health():
  healthy=db.ownership_state=='ACTIVE' and transport.connected.is_set()
  return JSONResponse({'status':'ok' if healthy else 'unavailable',
                       'writer':db.ownership_state,'mqtt':'CONNECTED' if transport.connected.is_set() else 'DISCONNECTED'},
                      status_code=200 if healthy else 503)
 @app.post('/api/v3/auth/login')
 async def login(request:Request):
  data=await body(request,wire.LoginRequest);token=None;error=None
  with db.transaction() as s:
   r=s.scalar(select(RuntimeState).with_for_update());now=s.scalar(text('select clock_timestamp()'))
   allowed1=rate(s,data.username,'login-account',5,60);allowed2=rate(s,request.client.host,'login-ip',30,60)
   user=s.scalar(select(OperatorUser).where(OperatorUser.username==data.username))
   try:valid=hasher.verify(user.password_hash if user else dummy,data.password)
   except VerificationError:valid=False
   if not allowed1 or not allowed2:error=ApiError(429,'RATE_LIMITED',60)
   elif not user or not user.active or not valid:error=ApiError(401,'AUTH_INVALID')
   elif mode=='LIVE' and user.role=='SIMULATION':error=ApiError(403,'FORBIDDEN')
   else:
    token=secrets.token_urlsafe(32);expiry=now+timedelta(hours=8)
    s.add(AuthSession(auth_id=uuid4(),user_id=user.user_id,token_hash=digest(token),expires_at=expiry,revoked_at=None,created_at=now))
   audit(s,{'id':user.user_id} if user else None,'auth.login','auth',error.status if error else 200)
  if error:raise error
  return dict(access_token=token,token_type='Bearer',expires_at=z(expiry),role=user.role)
 @app.get('/api/v3/auth/me')
 def me(request:Request):
  u=auth(request,('ADMIN','OPERATOR','SIMULATION'));return dict(user_id=str(u['id']),username=u['username'],role=u['role'],expires_at=z(u['expires_at']))
 @app.post('/api/v3/auth/logout',status_code=204)
 def logout(request:Request):
  u=auth(request,('ADMIN','OPERATOR','SIMULATION'))
  with db.transaction() as s:s.get(AuthSession,u['auth_id']).revoked_at=s.scalar(text('select clock_timestamp()'))
  return Response(status_code=204)
 @app.post('/api/v3/auth/ws-ticket')
 def ticket(request:Request):
  u=auth(request,('ADMIN','OPERATOR','SIMULATION'));origin=request.headers.get('origin')
  if origin not in origins:raise ApiError(403,'FORBIDDEN')
  token=secrets.token_urlsafe(32)
  with db.transaction() as s:
   now=s.scalar(text('select clock_timestamp()'));expiry=now+timedelta(seconds=30)
   s.add(WSTicket(ticket_id=uuid4(),auth_id=u['auth_id'],ticket_hash=digest(token),origin=origin,expires_at=expiry,used_at=None))
  return dict(ticket=token,expires_at=z(expiry))
 @app.post('/api/v3/admin/cards',status_code=201)
 async def card(request:Request):
  u=auth(request,('ADMIN',));data=await body(request,wire.CardCreate);result=repo.register_card(u['id'],data.request_id,data.label,data.card_token)
  return JSONResponse(result.body,status_code=result.status)
 @app.get('/api/v3/admin/cards/{card_id}')
 def get_card(card_id:UUID,request:Request):
  auth(request,('ADMIN',))
  with db.transaction() as s:
   row=s.get(Card,card_id)
   if row is None:raise ApiError(404,'NOT_FOUND')
   return dict(card_id=str(row.card_id),status=row.status,revision=row.revision)
 @app.patch('/api/v3/admin/cards/{card_id}')
 async def update_card(card_id:UUID,request:Request):
  u=auth(request,('ADMIN',));data=await body(request,wire.CardUpdate)
  with db.transaction() as s:
   r=repo._control(s);key='cards.update';rid=UUID(data.request_id);fp=fingerprint(data.model_dump());cached=repo._cached(s,u['id'],key,rid,fp)
   if cached:return JSONResponse(cached.body,status_code=cached.status)
   row=s.get(Card,card_id)
   if row is None:raise ApiError(404,'NOT_FOUND')
   if row.revision!=data.expected_revision:result=repo._error('REVISION_CONFLICT',rid,409)
   else:
    row.status=data.status;row.revision+=1;result=Result(200,dict(card_id=str(row.card_id),status=row.status,revision=row.revision))
   repo._finish(s,r,u['id'],key,rid,fp,result,str(card_id))
   return JSONResponse(result.body,status_code=result.status)
 async def scan(request,exit=False):
  u=auth(request,('ADMIN','OPERATOR'));data=await body(request,wire.ScanRequest);scan_rate(u)
  if not transport.connected.is_set():raise ApiError(503,'BROKER_UNAVAILABLE')
  with db.transaction() as s:
   now=s.scalar(text('select clock_timestamp()'))
   blocked=s.scalar(select(RateLimitBucket.window_start).where(RateLimitBucket.bucket_hash==digest(str(u['id'])),RateLimitBucket.operation=='scan-block',RateLimitBucket.window_start>now).order_by(RateLimitBucket.window_start.desc()))
   if blocked:raise ApiError(429,'RATE_LIMITED',max(1,int((blocked-now).total_seconds())))
  result=(repo.reserve_exit if exit else repo.reserve_entry)(u['id'],data.request_id,data.plate,data.card_token)
  if result.status==202:transport.dispatch(UUID(result.body['command_id']))
  elif result.status==403:
   with db.transaction() as s:
    r=repo._control(s);now=s.scalar(text('select clock_timestamp()'));rate(s,str(u['id']),'invalid-credentials',10,60)
    window=datetime.fromtimestamp(int(now.timestamp())//60*60,timezone.utc)
    invalid=s.get(RateLimitBucket,(digest(str(u['id'])),'invalid-credentials',window))
    if invalid.attempts>=10:s.add(RateLimitBucket(bucket_hash=digest(str(u['id'])),operation='scan-block',window_start=now+timedelta(seconds=60),attempts=1))
    alert(s,now,result.body['error']['code'],u['id'],'WARNING');r.revision+=1;r.updated_at=now
  return JSONResponse(result.body,status_code=result.status)
 @app.post('/api/v3/entry/scan')
 async def entry(request:Request):return await scan(request)
 @app.post('/api/v3/exit/scan')
 async def exit(request:Request):return await scan(request,True)
 @app.get('/api/v3/parking/snapshot')
 def get_snapshot(request:Request):
  u=auth(request,('ADMIN','OPERATOR','SIMULATION'))
  with db.transaction() as s:
   repo._control(s);allowed=rate(s,str(u['id']),'snapshot',60,60)
  if not allowed:raise ApiError(429,'RATE_LIMITED',60)
  return snapshot(db,transport,mode)
 @app.get('/api/v3/sessions')
 def sessions(request:Request,state:str|None=None,cursor:str|None=None,limit:int=50):
  auth(request,('ADMIN','OPERATOR'))
  if not 1<=limit<=100:raise ApiError(422,'INVALID_REQUEST')
  with db.transaction() as s:
   query=select(ParkingSession).order_by(ParkingSession.created_at,ParkingSession.session_id)
   if state:
    if state not in (*NON_TERMINAL,'COMPLETED','CANCELLED'):raise ApiError(422,'INVALID_REQUEST')
    query=query.where(ParkingSession.state==state)
   if cursor:
    t,id=cursor_decode(cursor);query=query.where((ParkingSession.created_at>t)|((ParkingSession.created_at==t)&(ParkingSession.session_id>id)))
   rows=list(s.scalars(query.limit(limit+1)));more=len(rows)>limit;rows=rows[:limit]
   return dict(items=[session_view(x) for x in rows],next_cursor=cursor_encode(rows[-1].created_at,rows[-1].session_id) if more else None)
 @app.get('/api/v3/sessions/{session_id}')
 def session(session_id:UUID,request:Request):
  auth(request,('ADMIN','OPERATOR'))
  with db.transaction() as s:
   row=s.get(ParkingSession,session_id)
   if row is None:raise ApiError(404,'NOT_FOUND')
   return session_view(row)
 @app.get('/api/v3/gates/{gate_id}/commands/{command_id}')
 def command(gate_id:str,command_id:UUID,request:Request):
  auth(request,('ADMIN','OPERATOR'))
  with db.transaction() as s:
   row=s.get(GateCommand,command_id)
   if row is None or row.gate_id!=gate_id:raise ApiError(404,'NOT_FOUND')
   return dict(command_id=str(row.command_id),session_id=str(row.session_id),gate_id=row.gate_id,action=row.action,state=row.state,dispatch_state=row.dispatch_state,deadline_at=z(row.deadline_at),ack_at=z(row.ack_at),error_code=row.error_code)
 @app.get('/api/v3/alerts')
 def alerts(request:Request,status:str|None=None,cursor:str|None=None,limit:int=50):
  auth(request,('ADMIN','OPERATOR'))
  if not 1<=limit<=100:raise ApiError(422,'INVALID_REQUEST')
  with db.transaction() as s:
   query=select(Alert).order_by(Alert.created_at,Alert.alert_id)
   if status:
    if status not in ('OPEN','ACKNOWLEDGED','RESOLVED'):raise ApiError(422,'INVALID_REQUEST')
    query=query.where(Alert.status==status)
   if cursor:
    t,id=cursor_decode(cursor);query=query.where((Alert.created_at>t)|((Alert.created_at==t)&(Alert.alert_id>id)))
   rows=list(s.scalars(query.limit(limit+1)));more=len(rows)>limit;rows=rows[:limit]
   return dict(items=[alert_view(x) for x in rows],next_cursor=cursor_encode(rows[-1].created_at,rows[-1].alert_id) if more else None)
 async def act_alert(id,request,resolve):
  u=auth(request,('ADMIN',) if resolve else ('ADMIN','OPERATOR'));data=await body(request,wire.AlertAction)
  with db.transaction() as s:
   r=repo._control(s);op='alerts.resolve' if resolve else 'alerts.acknowledge';rid=UUID(data.request_id);fp=fingerprint(data.model_dump());cached=repo._cached(s,u['id'],op,rid,fp)
   if cached:return JSONResponse(cached.body,status_code=cached.status)
   row=s.get(Alert,id)
   if row is None:raise ApiError(404,'NOT_FOUND')
   now=s.scalar(text('select clock_timestamp()'));device=s.get(Device,'esp32-01')
   active=row.code=='RECOVERY_REQUIRED' or row.code=='DEVICE_OFFLINE' and device.state!='ONLINE' or row.code in ('SEQUENCE_GAP','EVENT_CONFLICT') and device.state!='ONLINE' or now<row.last_seen_at+timedelta(seconds=60)
   if row.code=='GATE_TIMEOUT':
    gate=s.get(GateDevice,row.entity_id)
    active=active or gate is None or not gate.trusted or gate.state!='CLOSED' or not gate.confirmed
   if row.code=='SENSOR_MISMATCH':
    slot=s.get(ParkingSlot,row.entity_id);active=active or slot is None or not slot.trusted
   if row.revision!=data.expected_revision:result=repo._error('REVISION_CONFLICT',rid,409)
   elif resolve and active:result=repo._error('ALERT_CONDITION_ACTIVE',rid,409)
   else:
    row.status='RESOLVED' if resolve else 'ACKNOWLEDGED';row.resolved_at=now if resolve else None;row.revision+=1;result=Result(200,alert_view(row))
   repo._finish(s,r,u['id'],op,rid,fp,result,str(id));return JSONResponse(result.body,status_code=result.status)
 @app.post('/api/v3/alerts/{alert_id}/acknowledge')
 async def acknowledge(alert_id:UUID,request:Request):return await act_alert(alert_id,request,False)
 @app.post('/api/v3/alerts/{alert_id}/resolve')
 async def resolve(alert_id:UUID,request:Request):return await act_alert(alert_id,request,True)
 @app.get('/api/v3/audit')
 def audits(request:Request,correlation_id:UUID|None=None,limit:int=50,cursor:str|None=None):
  auth(request,('ADMIN',))
  if not 1<=limit<=100:raise ApiError(422,'INVALID_REQUEST')
  with db.transaction() as s:
   query=select(AuditLog).order_by(AuditLog.received_at,AuditLog.id)
   if correlation_id:query=query.where(AuditLog.correlation_id==correlation_id)
   if cursor:
    try:
     stamp,id=base64.urlsafe_b64decode(cursor+'='*(-len(cursor)%4)).decode().split('|');stamp=datetime.fromisoformat(stamp.replace('Z','+00:00'));id=int(id)
    except Exception:raise ApiError(422,'INVALID_CURSOR')
    query=query.where((AuditLog.received_at>stamp)|((AuditLog.received_at==stamp)&(AuditLog.id>id)))
   rows=list(s.scalars(query.limit(limit+1)));more=len(rows)>limit;rows=rows[:limit]
   next_cursor=base64.urlsafe_b64encode((z(rows[-1].received_at)+'|'+str(rows[-1].id)).encode()).decode().rstrip('=') if more else None
   return dict(items=[dict(id=x.id,actor_id=str(x.actor_id) if x.actor_id else None,action=x.action,resource=x.resource,outcome=x.outcome,correlation_id=str(x.correlation_id),received_at=z(x.received_at),details=x.details) for x in rows],next_cursor=next_cursor)
 @app.get('/api/v3/admin/overview')
 def admin_overview(request:Request):
  auth(request,('ADMIN',))
  with db.transaction() as s:
   users=list(s.scalars(select(OperatorUser).order_by(OperatorUser.username)))
   devices=list(s.scalars(select(Device).order_by(Device.device_id)))
   logs=list(s.scalars(select(AuditLog).order_by(AuditLog.received_at.desc(),AuditLog.id.desc()).limit(30)))
   return dict(
    users=[dict(user_id=str(u.user_id),username=u.username,role=u.role,active=u.active) for u in users],
    devices=[dict(device_id=d.device_id,state=d.state,last_seen=z(d.last_seen)) for d in devices],
    audit=[dict(id=a.id,action=a.action,outcome=a.outcome,resource=a.resource,received_at=z(a.received_at)) for a in logs],
   )
 @app.post('/api/v3/simulator/events',status_code=202)
 async def inject(request:Request):
  u=auth(request,('SIMULATION',))
  if mode!='SIMULATION' or settings.get('environment')!='test' or settings.get('device_source')=='WOKWI':raise ApiError(403,'FORBIDDEN')
  data=await body(request,wire.SimulatorRequest)
  payload=canonical(data.payload).encode()
  try:decode(data.topic,payload)
  except ValueError:raise ApiError(422,'TOPIC_PAYLOAD_MISMATCH')
  with db.transaction() as s:
   repo._control(s);allowed=rate(s,str(u['id']),'simulator.events.rate',60,1)
  if not allowed:raise ApiError(429,'RATE_LIMITED',1)
  with db.transaction() as s:
   r=repo._control(s);rid=UUID(data.request_id);op='simulator.events';fp=fingerprint({'topic':data.topic,'payload':data.payload})
   cached=repo._cached(s,u['id'],op,rid,fp)
   if cached:return JSONResponse(cached.body,status_code=cached.status)
   class BorrowedTransaction:
    @contextmanager
    def transaction(self):yield s
   result=Ingestion(BorrowedTransaction()).receive(data.topic,payload)
   receipt=repo._finish(s,r,u['id'],op,rid,fp,Result(202,{'accepted':True}),'simulator')
  if result.get('resync'):transport.client.publish(PREFIX+'/devices/'+DEVICE+'/resync_request',canonical(result['resync']),qos=1,retain=False)
  for cid in result.get('commands',[]):transport.dispatch(UUID(cid))
  return JSONResponse(receipt.body,status_code=receipt.status)
 @app.get('/api/v3/ready')
 def ready(request:Request):
  auth(request,('ADMIN',));value=snapshot(db,transport,mode)
  checks=dict(database=db.ownership_state=='ACTIVE',mqtt=transport.connected.is_set(),device=value['connection']['device']=='ONLINE',identities=len(value['slots'])==4 and len(value['gates'])==2)
  okay=all(checks.values());return JSONResponse(dict(ready=okay,checks=checks),status_code=200 if okay else 503)
 @app.websocket('/ws/v3/parking')
 async def websocket(ws:WebSocket):
  origin=ws.headers.get('origin');protocols=ws.scope.get('subprotocols',[]);tokens=[x[7:] for x in protocols if x.startswith('ticket.')]
  if origin not in origins or 'smartparking.v3' not in protocols or len(tokens)!=1:await ws.close(code=1008);return
  try:
   with db.transaction() as s:
    repo._control(s);now=s.scalar(text('select clock_timestamp()'));ticket=s.scalar(select(WSTicket).where(WSTicket.ticket_hash==digest(tokens[0])).with_for_update())
    if not ticket or ticket.origin!=origin or ticket.used_at or now>=ticket.expires_at:raise ApiError(401,'AUTH_INVALID')
    a=s.get(AuthSession,ticket.auth_id);u=s.get(OperatorUser,a.user_id)
    if a.revoked_at or now>=a.expires_at or not u.active or mode=='LIVE' and u.role=='SIMULATION':raise ApiError(403,'FORBIDDEN')
    ticket.used_at=now;auth_id=a.auth_id;last=None
   await ws.accept(subprotocol='smartparking.v3')
   last_sent=0
   while True:
    with db.transaction() as s:
     a=s.get(AuthSession,auth_id);u=s.get(OperatorUser,a.user_id);now=s.scalar(text('select clock_timestamp()'))
     if a.revoked_at or now>=a.expires_at or not u.active or mode=='LIVE' and u.role=='SIMULATION':await ws.close(code=1008);return
    data=snapshot(db,transport,mode);key=(data['stream_id'],data['revision'])
    if key!=last or asyncio.get_running_loop().time()-last_sent>=5:
     await asyncio.wait_for(ws.send_json(dict(type='parking.snapshot',schema_version='3.0',stream_id=data['stream_id'],revision=data['revision'],data=data)),timeout=3);last=key
     last_sent=asyncio.get_running_loop().time()
    await asyncio.sleep(.5)
  except Exception:
   try:await ws.close(code=1008)
   except Exception:pass
 from .extension_api import install
 install(app,db,transport,auth,body,ApiError,rate,settings)
 from .anpr_api import install as install_anpr
 install_anpr(app,db,transport,auth,ApiError,settings)
 return app
