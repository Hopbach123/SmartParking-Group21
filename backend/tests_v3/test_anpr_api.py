"""Real HTTP/PG authorization with labelled worker fixtures; never Wokwi evidence."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import base64
import hashlib
import json
import threading
from uuid import uuid4
import httpx
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import text
from tests_v3.test_anpr import anpr_case,start,ready

@pytest.fixture
def api_case(anpr_case,monkeypatch,tmp_path):
    from app.v3 import api as api_module
    from app.v3 import anpr_api
    c=anpr_case
    with c['owner'].transaction() as s:
        s.execute(text('update sp_v3.operator_users set password_hash=:hash where user_id=:id'),
                  {'hash':PasswordHasher().hash('ANPR_FIXTURE_PASSWORD'),'id':c['actor']})
    config=tmp_path/'worker.secret.json'
    config.write_text(json.dumps(dict(worker_url='http://127.0.0.1:58110',worker_key='fixture-local-worker-key',
        storage_root=str(tmp_path),allow_demo_images=True,timeout_seconds=3)),encoding='utf8')
    class Transport:
        def __init__(self,*args,**kwargs):
            self.extension=c['ext'];self.connected=threading.Event();self.connected.set();self.commands=[]
        def start(self):pass
        def close(self):pass
        def dispatch(self,rid):self.commands.append(rid)
    monkeypatch.setattr(api_module,'Database',lambda _:c['db'])
    monkeypatch.setattr(api_module,'BackendTransport',Transport)
    original=httpx.AsyncClient
    handler=[None]
    async def dispatch(request):return await handler[0](request)
    monkeypatch.setattr(anpr_api.httpx,'AsyncClient',lambda **kwargs:original(transport=httpx.MockTransport(dispatch),**kwargs))
    app=api_module.create_app(dict(database_url='fixture-only',mode='SIMULATION',environment='test',
        mqtt_host='127.0.0.1',mqtt_port=1883,mqtt_user='',mqtt_password='',anpr_config=str(config)))
    with TestClient(app) as client:
        login=client.post('/api/v3/auth/login',json={'username':'anpr-admin','password':'ANPR_FIXTURE_PASSWORD'})
        assert login.status_code==200
        client.headers['Authorization']='Bearer '+login.json()['access_token']
        yield c,client,handler,app

def body():
    return dict(request_id=str(uuid4()),image_source='SIMULATED_IMAGE',
        image_base64=base64.b64encode(b'\x89PNG\r\n\x1a\n' + b'LABELLED_HTTP_WORKER_FIXTURE').decode(),recover=False)

def response(request,**changes):
    value=dict(recognition_status='READY',failure_reason=None,image_sha256=hashlib.sha256(request.content).hexdigest(),
        plate_raw='51A12345',plate_normalized='51A12345',ocr_confidence=.99,processing_time_ms=200)
    value.update(changes);return httpx.Response(200,json=value)

def test_http_slow_inference_allows_watchdog_and_cancellation(api_case):
    c,client,handler,app=api_case;entered=threading.Event();release=threading.Event()
    async def slow(request):
        entered.set();await asyncio.to_thread(release.wait,3);return response(request)
    handler[0]=slow
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(client.post,f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/recognitions',json=body())
        assert entered.wait(2)
        assert c['event']('ARRIVAL_REFRESH',c['aid'])[0]=='REFRESH'
        c['ext'].watchdog()
        assert client.get('/health').status_code==200 and not future.done()
        assert c['event']('ARRIVAL_OFF',c['aid'])[0]=='ARRIVAL_OFF'
        release.set();result=future.result(timeout=5)
    assert result.status_code==202 and result.json()['recognition_status']=='STALE'
    assert not app.state.transport.commands

@pytest.mark.parametrize('failure',['timeout','offline','invalid_json','low_confidence','nan','wrong_image'])
def test_http_worker_failures_preserve_parking(api_case,failure):
    c,client,handler,app=api_case
    async def failing(request):
        if failure=='timeout':raise httpx.ReadTimeout('Fixture delayed response')
        if failure=='offline':raise httpx.ConnectError('Fixture disconnected worker')
        if failure=='invalid_json':return httpx.Response(200,content=b'not json')
        if failure=='low_confidence':return response(request,ocr_confidence=.2)
        if failure=='nan':return httpx.Response(200,content=b'{"recognition_status":"READY","processing_time_ms":NaN}')
        return response(request,image_sha256='0'*64)
    handler[0]=failing
    r=client.post(f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/recognitions',json=body())
    assert r.status_code==202 and r.json()['recognition_status']=='FAILED'
    assert client.get('/health').status_code==200 and not app.state.transport.commands
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3.parking_sessions'))==0

def test_http_auth_source_and_payload_limits(api_case):
    c,client,handler,app=api_case;path=f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/recognitions'
    assert client.post(path,json=body(),headers={'Authorization':''}).status_code==401
    data=body();data['image_source']='LIVE_CAMERA'
    assert client.post(path,json=data).status_code==422
    data=body();data['ground_truth']='51A12345'
    assert client.post(path,json=data).status_code==422
    assert client.post(path,content=b'x'*2801001).status_code==413
    assert not app.state.transport.commands


def test_http_demo_upload_same_file_at_entry_and_exit_creates_fresh_jobs(api_case):
    c,client,handler,app=api_case
    async def recognize(request):return response(request)
    handler[0]=recognize
    upload=body();upload['image_source']='IMAGE_UPLOAD'
    first=client.post(f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/recognitions',json=upload)
    assert first.status_code==202 and first.json()['usable']
    c['event']('ARRIVAL_OFF',c['aid'])
    exit_id=uuid4();assert c['event']('ARRIVAL_ON',exit_id,reader='rfid-exit')[0]=='ARRIVAL_ACCEPTED'
    second=client.post(f'/api/v3-ext/anpr/v1/arrivals/{exit_id}/recognitions',json={**upload,'request_id':str(uuid4())})
    assert second.status_code==202 and second.json()['usable']
    assert first.json()['image_sha256']==second.json()['image_sha256']
    assert first.json()['recognition_id']!=second.json()['recognition_id']
    assert not app.state.transport.commands


def test_worker_offline_keeps_existing_manual_authorization(api_case):
    c,client,handler,app=api_case
    async def offline(request):raise httpx.ConnectError('Labelled worker offline fixture')
    handler[0]=offline
    path=f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/recognitions'
    assert client.post(path,json=body()).json()['recognition_status']=='FAILED'
    _,event=c['event']('RFID_READ',c['aid'],uid=c['uid'])
    with c['db'].transaction() as s:revision=s.scalar(text('select revision from sp_v3_ext.arrivals where arrival_id=:id'),{'id':c['aid']})
    response=client.post(f'/api/v3-ext/qr-rfid/v1/arrivals/{c["aid"]}/authorize',json=dict(request_id=str(uuid4()),
        expected_revision=revision,selected_read_event_id=str(event),confirmed_plate='51A12345'))
    assert response.status_code==202 and len(app.state.transport.commands)==1

def test_empty_anpr_downgrade_upgrade_preserves_core(anpr_case):
    c=anpr_case;c['db'].release_ownership()
    with c['owner'].transaction() as s:before=s.scalar(text('select count(*) from sp_v3.cards'))
    c['owner'].migrate('0011_exit_recovery',downgrade=True);c['owner'].migrate('head')
    with c['owner'].transaction() as s:
        assert s.scalar(text('select count(*) from sp_v3.cards'))==before
        assert s.scalar(text('select count(*) from sp_v3_ext.anpr_recognitions'))==0

@pytest.mark.parametrize('kind',['cancel','unconfigured','old_frame','wrong_source'])
def test_camera_source_and_capture_races(api_case,kind):
    from datetime import datetime,timezone,timedelta
    c,client,handler,app=api_case
    async def capture(request):
        if kind=='cancel':c['event']('ARRIVAL_OFF',c['aid'])
        if kind=='unconfigured':return httpx.Response(409,json={'error':'CAMERA_NOT_CONFIGURED'})
        return httpx.Response(200,json=dict(image_base64=base64.b64encode(b'\xff\xd8\xffCAMERA_FIXTURE_BYTES').decode(),
            image_source='SIMULATED_IMAGE' if kind=='wrong_source' else 'LIVE_CAMERA',
            captured_at=(datetime.now(timezone.utc)-timedelta(seconds=30 if kind=='old_frame' else 0)).isoformat(),source_reference='fixture-camera'))
    handler[0]=capture
    r=client.post(f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/capture',json={'request_id':str(uuid4())})
    assert r.status_code in (409,503)
    assert not app.state.transport.commands
    with c['db'].transaction() as s:assert s.scalar(text('select count(*) from sp_v3_ext.anpr_recognitions'))==0

def test_camera_capture_idempotent_and_does_not_accept_frontend_source(api_case):
    from datetime import datetime,timezone
    c,client,handler,app=api_case;captures=[]
    async def camera(request):
        if '/capture/' in request.url.path:
            captures.append(1)
            return httpx.Response(200,json=dict(image_base64=base64.b64encode(b'\xff\xd8\xffCAMERA_FIXTURE_BYTES').decode(),
                image_source='VIRTUAL_CAMERA',captured_at=datetime.now(timezone.utc).isoformat(),source_reference='fixture-camera'))
        return response(request)
    handler[0]=camera;data={'request_id':str(uuid4())};path=f'/api/v3-ext/anpr/v1/arrivals/{c["aid"]}/capture'
    a=client.post(path,json=data);b=client.post(path,json=data)
    assert a.status_code==202 and b.status_code==200 and a.json()['recognition_id']==b.json()['recognition_id']
    assert len(captures)==1 and a.json()['image_source']=='VIRTUAL_CAMERA'
    assert client.post(path,json={**data,'image_source':'LIVE_CAMERA'}).status_code==422
