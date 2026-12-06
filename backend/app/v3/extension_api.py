from uuid import UUID
from typing import Literal
from fastapi import Request,WebSocket
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from datetime import datetime,timezone
import asyncio,hashlib
from sqlalchemy import select
from .models import WSTicket,AuthSession,OperatorUser
from pydantic import Field
from sqlalchemy import text
from .wire import Strict,Id
from .extension import Extension,ExtensionError,one
from .extension_wire import PREFIX
from .mqtt_wire import canonical
from .rfid_pool import RFIDPool
from .parking_exceptions import ParkingExceptions

class Create(Strict):
 request_id:Id
 label:str=Field(min_length=1,max_length=80)
 plate:str=Field(min_length=5,max_length=20)
class Claim(Strict):
 enrollment_id:Id
 token:str=Field(min_length=43,max_length=43)
class Challenge(Strict):
 reader_id:str=Field(pattern='^rfid-(entry|exit)$')
class Bind(Strict):
 request_id:Id
 expected_revision:int=Field(ge=0)
 reader_event_id:Id
class Authorize(Strict):
 request_id:Id
 expected_revision:int=Field(ge=0)
 selected_read_event_id:Id
 confirmed_plate:str=Field(min_length=5,max_length=20)
class PoolIntake(Challenge):
 label:str=Field(min_length=1,max_length=80)
class PoolRegistration(Strict):
 request_id:Id
 reader_event_id:Id
class PoolAction(Strict):
 request_id:Id
 action:Literal['RETURN','BLOCK','UNBLOCK','LOST']
 session_id:Id|None=None
 reason:str=Field(default='',max_length=300)
class SessionReview(Strict):
 request_id:Id
 expected_revision:int=Field(ge=0)
 confirmed_plate:str=Field(min_length=5,max_length=20)
 reason:str=Field(min_length=1,max_length=300)
class LostExit(SessionReview):
 session_id:Id
class SessionAction(SessionReview):
 action:Literal['MOVE_SLOT','PRESERVE_HOLD','RESUME_ACTIVE']
 target_slot:Literal['P01','P02','P03','P04']|None=None
class GateRecoveryRequest(SessionReview):
 session_id:Id
 vehicle_parked_confirmed:Literal[True]
 barrier_inspected:Literal[True]
class ExitRecoveryRequest(SessionReview):
 session_id:Id
 disposition:Literal['RETRY_EXIT','COMPLETE_EXIT']
 card_verified:Literal[True]
 vehicle_location_confirmed:Literal[True]
 barrier_inspected:Literal[True]

def install(app,db,transport,auth,body,ApiError,rate,settings):
 service=transport.extension
 pool=RFIDPool(service)
 exceptions=ParkingExceptions(service)
 base='/api/v3-ext/qr-rfid/v1'
 def call(method,*args):
  try:return method(*args)
  except ExtensionError as error:raise ApiError(409,str(error))
  except ValueError:raise ApiError(422,'INVALID_EXTENSION_REQUEST')
 def publish_challenge(method,*args):
  if not transport.connected.is_set():raise ApiError(503,'MQTT_UNAVAILABLE')
  value=call(method,*args)
  result=transport.client.publish(PREFIX+'/readers/'+value['reader_id']+'/enroll',canonical(value),qos=1,retain=False)
  if result.rc!=0:raise ApiError(503,'MQTT_PUBLISH_FAILED')
  return value
 def response(result,dispatch=False):
  if dispatch and result.status==202:transport.dispatch(UUID(result.body['command_id']))
  return JSONResponse(result.body,status_code=result.status)
 @app.get('/api/v3-ext/gate-recovery/v1/requests')
 def gate_recovery_status(request:Request):
  auth(request,('ADMIN','OPERATOR'));return transport.recovery.view()
 @app.post('/api/v3-ext/gate-recovery/v1/requests')
 async def recover_gate(request:Request):
  user=auth(request,('ADMIN',));data=await body(request,GateRecoveryRequest)
  if not transport.connected.is_set():raise ApiError(503,'MQTT_UNAVAILABLE')
  result=call(transport.recovery.request,user['id'],UUID(data.request_id),UUID(data.session_id),data.expected_revision,
              data.confirmed_plate,data.reason,data.vehicle_parked_confirmed,data.barrier_inspected)
  if result.status==202:transport.dispatch_recovery(UUID(result.body['recovery_id']),probe=True)
  return response(result)
 @app.post('/api/v3-ext/gate-recovery/v2/requests')
 async def recover_exit(request:Request):
  user=auth(request,('ADMIN',));data=await body(request,ExitRecoveryRequest)
  if not transport.connected.is_set():raise ApiError(503,'MQTT_UNAVAILABLE')
  result=call(transport.recovery.request_exit,user['id'],UUID(data.request_id),UUID(data.session_id),data.expected_revision,
              data.confirmed_plate,data.reason,data.disposition,data.card_verified,data.vehicle_location_confirmed,data.barrier_inspected)
  if result.status==202:transport.dispatch_recovery(UUID(result.body['recovery_id']),probe=True)
  return response(result)
 @app.post(base+'/enrollments')
 async def create(request:Request):
  user=auth(request,('ADMIN',));data=await body(request,Create)
  return call(service.enrollment,user['id'],UUID(data.request_id),data.label,data.plate)
 @app.post(base+'/claim')
 async def claim(request:Request):
  data=await body(request,Claim)
  with db.transaction() as s:
   service.control(s);allowed=rate(s,request.client.host,'ext.claim',10,60)
  if not allowed:raise ApiError(429,'RATE_LIMITED',60)
  return call(service.claim,UUID(data.enrollment_id),data.token)
 @app.post(base+'/enrollments/{eid}/challenge')
 async def challenge(eid:UUID,request:Request):
  user=auth(request,('ADMIN',));data=await body(request,Challenge)
  return publish_challenge(service.challenge,user['id'],eid,data.reader_id)
 @app.post(base+'/enrollments/{eid}/bind')
 async def bind(eid:UUID,request:Request):
  user=auth(request,('ADMIN',));data=await body(request,Bind)
  return call(service.bind,user['id'],eid,UUID(data.reader_event_id),data.expected_revision,UUID(data.request_id))
 @app.get(base+'/status')
 def status(request:Request):
  auth(request,('ADMIN','OPERATOR'));return service.view()
 @app.get(base+'/enrollments/{eid}')
 def enrollment(eid:UUID,request:Request):
  auth(request,('ADMIN',))
  result=next((e for e in service.view()['enrollments'] if str(e['enrollment_id'])==str(eid)),None)
  if not result:raise ApiError(404,'NOT_FOUND')
  return result
 @app.get(base+'/readers')
 def readers(request:Request):
  auth(request,('ADMIN','OPERATOR'));return service.view()['readers']
 @app.get(base+'/bindings')
 def bindings(request:Request):
  auth(request,('ADMIN','OPERATOR'));return service.view()['bindings']
 @app.get(base+'/arrivals')
 def arrivals(request:Request):
  auth(request,('ADMIN','OPERATOR'));return service.view()['arrivals']
 @app.post(base+'/arrivals/{aid}/authorize')
 async def authorize(aid:UUID,request:Request):
  user=auth(request,('ADMIN','OPERATOR'));data=await body(request,Authorize)
  result=call(service.authorize,user['id'],aid,UUID(data.request_id),data.expected_revision,UUID(data.selected_read_event_id),data.confirmed_plate)
  return response(result,dispatch=True)
 @app.post(base+'/arrivals/{aid}/lost-card')
 async def lost_exit(aid:UUID,request:Request):
  user=auth(request,('ADMIN',));data=await body(request,LostExit)
  result=call(exceptions.lost_exit,user['id'],UUID(data.request_id),aid,data.expected_revision,
              UUID(data.session_id),data.confirmed_plate,data.reason.strip())
  return response(result,dispatch=True)
 @app.post(base+'/sessions/{sid}/review')
 async def session_review(sid:UUID,request:Request):
  data=await body(request,SessionAction)
  user=auth(request,('ADMIN','OPERATOR') if data.action=='MOVE_SLOT' else ('ADMIN',))
  return response(call(exceptions.update_session,user['id'],UUID(data.request_id),sid,data.expected_revision,
                       data.action,data.confirmed_plate,data.reason.strip(),data.target_slot))
 @app.get(base+'/cards')
 def inventory(request:Request,q:str=''):
  auth(request,('ADMIN','OPERATOR'))
  if len(q)>80:raise ApiError(422,'INVALID_EXTENSION_REQUEST')
  return pool.inventory(q)
 @app.post(base+'/cards/challenges')
 async def pool_intake(request:Request):
  user=auth(request,('ADMIN',));data=await body(request,PoolIntake)
  return publish_challenge(pool.arm,user['id'],data.reader_id,data.label)
 @app.post(base+'/cards/challenges/{challenge_id}/register')
 async def pool_register(challenge_id:UUID,request:Request):
  user=auth(request,('ADMIN',));data=await body(request,PoolRegistration)
  return response(call(pool.register,user['id'],UUID(data.request_id),challenge_id,UUID(data.reader_event_id)))
 @app.get(base+'/cards/{card_id}/history')
 def pool_history(card_id:UUID,request:Request):
  auth(request,('ADMIN','OPERATOR'))
  return call(pool.history,card_id)
 @app.post(base+'/cards/{card_id}/actions')
 async def pool_update(card_id:UUID,request:Request):
  data=await body(request,PoolAction)
  user=auth(request,('ADMIN','OPERATOR') if data.action=='RETURN' else ('ADMIN',))
  return response(call(pool.update,user['id'],UUID(data.request_id),card_id,data.action,
                       UUID(data.session_id) if data.session_id else None,data.reason.strip()))
 @app.websocket('/ws/v3-ext/qr-rfid/v1')
 async def extension_ws(ws:WebSocket):
  origin=ws.headers.get('origin');protocols=ws.scope.get('subprotocols',[]);tickets=[p[7:] for p in protocols if p.startswith('ticket.')]
  if origin not in settings.get('origins',[]) or 'smartparking.v3-ext' not in protocols or len(tickets)!=1:await ws.close(code=1008);return
  try:
   with db.transaction() as s:
    service.control(s);now=s.scalar(text('select clock_timestamp()'))
    ticket=s.scalar(select(WSTicket).where(WSTicket.ticket_hash==hashlib.sha256(tickets[0].encode()).hexdigest()).with_for_update())
    if not ticket or ticket.used_at or ticket.origin!=origin or now>=ticket.expires_at:raise ValueError('Invalid extension ticket')
    session=s.get(AuthSession,ticket.auth_id);user=s.get(OperatorUser,session.user_id)
    if session.revoked_at or now>=session.expires_at or not user.active or user.role not in ('ADMIN','OPERATOR'):raise ValueError('Denied')
    ticket.used_at=now;auth_id=session.auth_id
   await ws.accept(subprotocol='smartparking.v3-ext')
   while True:
    with db.transaction() as s:
     session=s.get(AuthSession,auth_id);user=s.get(OperatorUser,session.user_id);now=s.scalar(text('select clock_timestamp()'))
     if session.revoked_at or now>=session.expires_at or not user.active:raise ValueError('Expired')
    await asyncio.wait_for(ws.send_json(jsonable_encoder(service.view())),timeout=3)
    await asyncio.sleep(1)
  except Exception:
   try:await ws.close(code=1008)
   except Exception:pass
