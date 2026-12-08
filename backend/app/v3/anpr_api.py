"""Versioned ANPR HTTP boundary. Existing manual arrival API stays unchanged."""
import asyncio
import base64
import binascii
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID
from datetime import datetime,timezone,timedelta
import httpx
from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import Field,ValidationError
from typing import Literal
from .wire import Strict,Id
from .extension import ExtensionError
from .anpr import Anpr
from .repository import fingerprint

BASE='/api/v3-ext/anpr/v1'
class Recognize(Strict):
    request_id:Id
    image_source:Literal['SIMULATED_IMAGE','IMAGE_UPLOAD']
    image_base64:str=Field(min_length=16,max_length=2800000)
    recover:bool=False

class Confirm(Strict):
    request_id:Id
    expected_revision:int=Field(ge=0)
    selected_read_event_id:Id
    recognition_id:Id
    confirmed_plate:str=Field(min_length=5,max_length=20)
    correction_reason:str=Field(default='',max_length=300)

class Capture(Strict):
    request_id:Id
    recover:bool=False

def install(app,db,transport,auth,ApiError,settings):
    path=settings.get('anpr_config') or os.getenv('SPV3_ANPR_CONFIG')
    config=json.loads(Path(path).read_text(encoding='utf8')) if path else None
    if config:
        url=urlsplit(config['worker_url'])
        if url.scheme!='http' or url.hostname!='127.0.0.1' or url.username or url.password or not url.port:
            raise ValueError('ANPR worker requires explicit loopback URL')
    slots=asyncio.Semaphore(2)
    allow_demo=bool(config and config.get('allow_demo_images') and settings.get('mode')=='SIMULATION' and settings.get('environment')=='test')
    service=Anpr(transport.extension,config['storage_root'],allow_demo_image_reuse=allow_demo) if config else None

    def enabled():
        if not service:raise ApiError(503,'ANPR_NOT_CONFIGURED')
        return service

    def call(fn,*args,**kwargs):
        try:return fn(*args,**kwargs)
        except ExtensionError as e:raise ApiError(409,str(e))
        except ValueError:raise ApiError(422,'INVALID_ANPR_REQUEST')

    async def payload(request,model):
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>2801000:raise ApiError(413,'IMAGE_SIZE_LIMIT')
        try:
            from .mqtt_wire import object_pairs
            value=json.loads(data.decode('utf8'),object_pairs_hook=object_pairs,
                parse_constant=lambda _:(_ for _ in ()).throw(ValueError()))
            return model.model_validate(value)
        except (ValueError,UnicodeError,ValidationError):raise ApiError(422,'INVALID_ANPR_REQUEST')

    async def worker(method,path,**kwargs):
        async with httpx.AsyncClient(timeout=min(15,config.get('timeout_seconds',8)),trust_env=False) as client:
            return await client.request(method,config['worker_url']+path,
                headers={'X-SPV3-OCR-Key':config['worker_key']},**kwargs)

    @app.get(BASE+'/health')
    async def health(request:Request):
        auth(request,('ADMIN','OPERATOR'))
        if not config:return dict(enabled=False,status='NOT_CONFIGURED',allow_demo_images=False)
        try:
            response=await worker('GET','/health');response.raise_for_status()
            return dict(enabled=True,allow_demo_images=allow_demo,**response.json())
        except (httpx.HTTPError,ValueError):return JSONResponse(dict(enabled=True,status='OFFLINE',allow_demo_images=allow_demo),status_code=503)

    @app.post(BASE+'/arrivals/{aid}/recognitions',status_code=202)
    async def recognize(aid:UUID,request:Request):
        user=auth(request,('ADMIN','OPERATOR'));svc=enabled()
        if not allow_demo:raise ApiError(403,'DEMO_IMAGE_SOURCE_DISABLED')
        if slots.locked():raise ApiError(429,'OCR_BUSY')
        data=await payload(request,Recognize)
        try:image=base64.b64decode(data.image_base64,validate=True)
        except (binascii.Error,ValueError):raise ApiError(422,'INVALID_IMAGE')
        if len(image)>2097152:raise ApiError(413,'IMAGE_SIZE_LIMIT')
        if not (image.startswith(b'\x89PNG\r\n\x1a\n') or image.startswith(b'\xff\xd8\xff')):raise ApiError(422,'INVALID_IMAGE')
        async with slots:
            job,created=call(svc.start,user['id'],UUID(data.request_id),aid,data.image_source,image,recover=data.recover)
            if not created:return JSONResponse(jsonable_encoder(call(svc.view,job['recognition_id'])),status_code=200)
            try:
                response=await worker('POST','/recognize',content=image,params={'recover':str(data.recover).lower()})
                response.raise_for_status()
                value=response.json()
                result=call(svc.finish,job['recognition_id'],value)
            except httpx.TimeoutException:result=call(svc.finish,job['recognition_id'],error='OCR_TIMEOUT')
            except (httpx.HTTPError,ValueError):result=call(svc.finish,job['recognition_id'],error='WORKER_UNAVAILABLE')
            return JSONResponse(jsonable_encoder(result),status_code=202)

    @app.post(BASE+'/arrivals/{aid}/capture',status_code=202)
    async def capture(aid:UUID,request:Request):
        user=auth(request,('ADMIN','OPERATOR'));svc=enabled();data=await payload(request,Capture)
        if slots.locked():raise ApiError(429,'OCR_BUSY')
        digest=fingerprint(dict(operation='camera-capture',arrival=str(aid),recover=data.recover))
        prior=call(svc.prior_request,user['id'],UUID(data.request_id),digest)
        if prior:return JSONResponse(jsonable_encoder(prior),status_code=200)
        ctx=call(svc.capture_context,user['id'],aid)
        job=None
        async with slots:
            try:
                photo=await worker('POST','/capture/'+ctx['gate_id']);photo.raise_for_status();photo=photo.json()
                if photo['image_source'] not in ('LIVE_CAMERA','VIRTUAL_CAMERA'):raise ValueError()
                captured=datetime.fromisoformat(photo['captured_at'])
                if captured.tzinfo is None or not ctx['requested_at']<=captured<=datetime.now(timezone.utc)+timedelta(seconds=1):raise ValueError()
                image=base64.b64decode(photo['image_base64'],validate=True)
                if not image.startswith(b'\xff\xd8\xff') or len(image)>2097152:raise ValueError()
                job,created=call(svc.start,user['id'],UUID(data.request_id),aid,photo['image_source'],image,
                    recover=data.recover,captured_at=captured,expected_context=ctx['context'],request_fingerprint=digest)
                if not created:return JSONResponse(jsonable_encoder(call(svc.view,job['recognition_id'])),status_code=200)
                response=await worker('POST','/recognize',content=image,params={'recover':str(data.recover).lower()});response.raise_for_status()
                value=response.json();value['capture']={k:v for k,v in photo.items() if k!='image_base64'}
                return JSONResponse(jsonable_encoder(call(svc.finish,job['recognition_id'],value)),status_code=202)
            except (httpx.HTTPError,ValueError,KeyError,TypeError):
                if job:return JSONResponse(jsonable_encoder(call(svc.finish,job['recognition_id'],error='CAMERA_OR_OCR_UNAVAILABLE')),status_code=202)
                raise ApiError(503,'CAMERA_UNAVAILABLE')

    @app.post(BASE+'/preview')
    async def preview(request:Request):
        auth(request,('ADMIN','OPERATOR'));enabled()
        if not allow_demo:raise ApiError(403,'DEMO_IMAGE_SOURCE_DISABLED')
        if slots.locked():raise ApiError(429,'OCR_BUSY')
        data=await payload(request,Recognize)
        try:image=base64.b64decode(data.image_base64,validate=True)
        except (binascii.Error,ValueError):raise ApiError(422,'INVALID_IMAGE')
        if len(image)>2097152:raise ApiError(413,'IMAGE_SIZE_LIMIT')
        async with slots:
            try:
                response=await worker('POST','/recognize',content=image,params={'recover':str(data.recover).lower()})
                response.raise_for_status()
                return dict(**response.json(),image_source=data.image_source,workflow_eligible=False)
            except httpx.TimeoutException:raise ApiError(504,'OCR_TIMEOUT')
            except (httpx.HTTPError,ValueError):raise ApiError(503,'WORKER_UNAVAILABLE')

    @app.get(BASE+'/recognitions/{rid}')
    def observation(rid:UUID,request:Request):
        auth(request,('ADMIN','OPERATOR'));return call(enabled().view,rid)

    @app.get(BASE+'/recognitions/{rid}/image')
    def image(rid:UUID,request:Request):
        auth(request,('ADMIN','OPERATOR'));svc=enabled();call(svc.view,rid)
        try:data=svc.image_path(rid).read_bytes()
        except FileNotFoundError:raise ApiError(404,'IMAGE_NOT_FOUND')
        return dict(image_base64=base64.b64encode(data).decode(),content_type='image/png' if data.startswith(b'\x89PNG') else 'image/jpeg')

    @app.post(BASE+'/arrivals/{aid}/authorize',status_code=202)
    async def authorize(aid:UUID,request:Request):
        user=auth(request,('ADMIN','OPERATOR'));data=await payload(request,Confirm)
        if not transport.connected.is_set():raise ApiError(503,'MQTT_UNAVAILABLE')
        result=call(enabled().authorize,user['id'],UUID(data.request_id),aid,data.expected_revision,
            UUID(data.selected_read_event_id),UUID(data.recognition_id),data.confirmed_plate,data.correction_reason)
        if result.status==202:transport.dispatch(UUID(result.body['command_id']))
        return JSONResponse(result.body,status_code=result.status)
