"""Real FastAPI/PG/private MQTT/producer demo check; all data is synthetic."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,secrets,subprocess,sys,tempfile,time,traceback
from uuid import uuid4
import httpx,psycopg
from sqlalchemy import URL,text
from argon2 import PasswordHasher
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'backend'))
from app.v3.database import Database
from app.v3.mqtt_runtime import SimulatorTransport
def main():
 p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--owner-file',type=Path,required=True);p.add_argument('--runtime-file',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);p.add_argument('--keep-running',action='store_true');a=p.parse_args()
 assert a.run.replace('_','').isalnum()
 e=a.evidence;e.mkdir(parents=True,exist_ok=True);private=Path(tempfile.gettempdir())/('spv3-demo-'+a.run);private.mkdir(exist_ok=False)
 dbname='spv3_test_demo_'+a.run;name='spv3-demo-'+a.run;image='eclipse-mosquitto@sha256:75d6662dee52c947dc9dd9c29f1d8d7ffef78ddaf38001caa09755681e8bbc98';mqttport=58886;apiport=58003
 commands=[];results=[];process=None;producer=None;log=None;owner=None
 def docker(args):
  result=subprocess.run(['docker',*args],capture_output=True,text=True,timeout=60);commands.append({'command':['docker',*args],'exit_code':result.returncode,'stdout':result.stdout,'stderr':result.stderr});assert result.returncode==0,result.stderr;return result.stdout+result.stderr
 def save():
  (e/'commands.json').write_text(json.dumps(commands,indent=2));(e/'results.json').write_text(json.dumps(results,indent=2,default=str))
 def wait(check,seconds=10,interval=.1):
  deadline=time.monotonic()+seconds
  while time.monotonic()<deadline:
   try:
    if check():return
   except (httpx.HTTPError,ConnectionError):pass
   time.sleep(interval)
  raise AssertionError('Demo integration condition timed out')
 try:
  c=json.loads(a.owner_file.read_text(encoding='utf-8-sig'));secret=json.loads(a.runtime_file.read_text())
  assert c['host']=='127.0.0.1' and c['port']==55432
  with psycopg.connect(**{**c,'dbname':'postgres'},autocommit=True) as ctl:
   assert Path(ctl.execute("select current_setting('data_directory')").fetchone()[0]).resolve()==(a.owner_file.parent/'host-pgdata').resolve()
   assert not ctl.execute('select 1 from pg_database where datname=%s',(dbname,)).fetchone();ctl.execute('CREATE DATABASE '+dbname)
  def url(user,password):return URL.create('postgresql+psycopg',username=user,password=password,host=c['host'],port=c['port'],database=dbname).render_as_string(hide_password=False)
  owner=Database(url(c['user'],c['password']),app_role=False);owner.migrate('head')
  password=secrets.token_urlsafe(18);users={}
  with owner.engine.begin() as ctl:
   for role in ['ADMIN','OPERATOR','SIMULATION']:
    uid=uuid4();username='demo-'+role.lower();users[role]={'id':str(uid),'username':username,'password':password}
    ctl.execute(text('INSERT INTO sp_v3.operator_users VALUES(:id,:username,:hash,:role,true,clock_timestamp())'),{'id':uid,'username':username,'hash':PasswordHasher().hash(password),'role':role})
  creds={'spv3_backend':secrets.token_urlsafe(30),'spv3_simulator':secrets.token_urlsafe(30)}
  (private/'passwd').write_text(''.join(u+':'+pw+'\n' for u,pw in creds.items()))
  acl='''user spv3_backend
topic read smartparking/group21/v3/devices/esp32-01/heartbeat
topic read smartparking/group21/v3/devices/esp32-01/status
topic read smartparking/group21/v3/devices/esp32-01/snapshot
topic read smartparking/group21/v3/devices/esp32-01/slots/+/state
topic read smartparking/group21/v3/gates/+/ack
topic read smartparking/group21/v3/gates/+/passage
topic write smartparking/group21/v3/devices/esp32-01/resync_request
topic write smartparking/group21/v3/gates/+/command
user spv3_simulator
topic write smartparking/group21/v3/devices/esp32-01/heartbeat
topic write smartparking/group21/v3/devices/esp32-01/status
topic write smartparking/group21/v3/devices/esp32-01/snapshot
topic write smartparking/group21/v3/devices/esp32-01/slots/+/state
topic write smartparking/group21/v3/gates/+/ack
topic write smartparking/group21/v3/gates/+/passage
topic read smartparking/group21/v3/devices/esp32-01/resync_request
topic read smartparking/group21/v3/gates/+/command
'''
  (private/'acl').write_text(acl);(private/'mosquitto.conf').write_text('listener 1883\nallow_anonymous false\npassword_file /mosquitto/config/passwd\nacl_file /mosquitto/config/acl\npersistence false\nlog_type all\n')
  docker(['run','--rm','--network','none','--mount','type=bind,source='+str(private)+',target=/mosquitto/config',image,'mosquitto_passwd','-U','/mosquitto/config/passwd'])
  docker(['run','-d','--name',name,'--label','smartparking.task='+name,'-p',f'127.0.0.1:{mqttport}:1883','--mount','type=bind,source='+str(private)+',target=/mosquitto/config,readonly',image])
  settings=dict(database_url=url('sp_v3_app',secret['password']),mqtt_host='127.0.0.1',mqtt_port=mqttport,mqtt_user='spv3_backend',mqtt_password=creds['spv3_backend'],mode='SIMULATION',environment='test',origins=['http://127.0.0.1:5174','http://localhost:5174'])
  configpath=private/'backend.secret.json';configpath.write_text(json.dumps(settings));(private/'demo-users.secret.json').write_text(json.dumps(users,indent=2))
  simpath=private/'simulator.secret.json';simpath.write_text(json.dumps(dict(host='127.0.0.1',port=mqttport,username='spv3_simulator',password=creds['spv3_simulator'],auto_drive=True)))
  env=os.environ.copy();env.update(SPV3_CONFIG=str(configpath),PYTHONDONTWRITEBYTECODE='1')
  cmd=[sys.executable,'-B','-m','uvicorn','app.v3.server:factory','--factory','--host','127.0.0.1','--port',str(apiport),'--no-access-log']
  log=(e/'backend.log').open('w',encoding='utf-8');process=subprocess.Popen(cmd,cwd=R/'backend',env=env,stdout=log,stderr=log)
  commands.append({'command':cmd,'pid':process.pid,'status':'STARTED','config':'external private JSON; credentials not packaged'})
  http=httpx.Client(base_url=f'http://127.0.0.1:{apiport}',timeout=5)
  wait(lambda:http.get('/health').status_code==200)
  login=http.post('/api/v3/auth/login',json={'username':users['ADMIN']['username'],'password':password});assert login.status_code==200,login.text
  headers={'Authorization':'Bearer '+login.json()['access_token']}
  producer=SimulatorTransport('127.0.0.1',mqttport,'spv3_simulator',creds['spv3_simulator'],auto_drive=True);producer.start()
  wait(lambda:http.get('/api/v3/ready',headers=headers).status_code==200)
  token=secrets.token_urlsafe(32);rid=str(uuid4())
  card=http.post('/api/v3/admin/cards',headers=headers,json=dict(request_id=rid,label='Demo synthetic card',card_token=token));assert card.status_code==201,card.text
  replay=http.post('/api/v3/admin/cards',headers=headers,json=dict(request_id=rid,label='Demo synthetic card',card_token=token));assert replay.json()==card.json() and replay.status_code==201
  results.append({'backend_start_and_login':'PASS','private_MQTT_handshake':'PASS','card_registration_replay':'PASS'})
  entry=http.post('/api/v3/entry/scan',headers=headers,json=dict(request_id=str(uuid4()),plate='51A-123.45',card_token=token));assert entry.status_code==202,entry.text
  sid=entry.json()['session_id'];wait(lambda:http.get('/api/v3/sessions/'+sid,headers=headers).json().get('state')=='ACTIVE')
  wrong=http.post('/api/v3/exit/scan',headers=headers,json=dict(request_id=str(uuid4()),plate='51A99999',card_token=token));assert wrong.status_code==403,wrong.text
  exit=http.post('/api/v3/exit/scan',headers=headers,json=dict(request_id=str(uuid4()),plate='51A12345',card_token=token));assert exit.status_code==202,exit.text
  wait(lambda:http.get('/api/v3/sessions/'+sid,headers=headers).json().get('state')=='COMPLETED')
  snap=http.get('/api/v3/parking/snapshot',headers=headers);assert snap.status_code==200,snap.text
  assert snap.json()['available']==4 and snap.json()['occupied']==0
  assert all(g['owner_session_id'] is None and g['state']=='CLOSED' for g in snap.json()['gates'])
  assert http.get('/api/parking/gate').status_code==404
  assert http.post('/api/v3/entry/scan',json={}).status_code==401
  op=http.post('/api/v3/auth/login',json={'username':users['OPERATOR']['username'],'password':password});assert op.status_code==200
  assert http.post('/api/v3/admin/cards',headers={'Authorization':'Bearer '+op.json()['access_token']},json={}).status_code==403
  ticket=http.post('/api/v3/auth/ws-ticket',headers={**headers,'Origin':'http://127.0.0.1:5174'});assert ticket.status_code==200,ticket.text
  import asyncio,websockets
  async def wscheck():
   async with websockets.connect(f'ws://127.0.0.1:{apiport}/ws/v3/parking',origin='http://127.0.0.1:5174',subprotocols=['smartparking.v3','ticket.'+ticket.json()['ticket']]) as ws:
    data=json.loads(await asyncio.wait_for(ws.recv(),timeout=3));assert data['data']['available']==4
    followup=json.loads(await asyncio.wait_for(ws.recv(),timeout=7));assert followup['type']=='parking.snapshot'
  asyncio.run(wscheck())
  with owner.engine.connect() as ctl:
   assert ctl.scalar(text('select count(*) from sp_v3.session_evidence'))==10
   assert ctl.scalar(text("select count(*) from sp_v3.gate_commands where state='CONFIRMED'"))==4
   assert ctl.scalar(text("select count(*) from sp_v3.outbox where state='ACKED'"))==4
   assert ctl.scalar(text('select count(*) from sp_v3.audit_logs'))>0
  results.append({'ENTRY_to_ACTIVE_to_EXIT_COMPLETED':'PASS','session_id':sid,'both_gates_closed_and_released':True,'available':4,'DB_evidence_rows':10,'confirmed_commands':4,'outbox_ACKED':4,'wrong_plate_403':'PASS','unauthenticated_401':'PASS','OPERATOR_card_create_403':'PASS','legacy_route_404':'PASS','WebSocket_ticket_snapshot':'PASS','hardware':'NOT_USED'})
  # Real stability window, longer than the reported 56-second disconnect.
  initial_boot=producer.sim.boot_id;initial_connection=producer.sim.connection_id
  start=time.monotonic()
  while time.monotonic()-start<65:
   time.sleep(5)
   observed=http.get('/api/v3/parking/snapshot',headers=headers).json()
   assert observed['connection']['device']=='ONLINE' and observed['connection']['mqtt']=='CONNECTED'
   assert producer.sim.connection_id==initial_connection and producer.reconnect_attempts==0
  results.append({'65_second_stability':'PASS','simulator_reconnects':producer.reconnect_attempts})
  # Keep heartbeat online but stop only slot observations.
  producer.slot_refresh_enabled.clear()
  wait(lambda:all(x['occupancy']=='UNKNOWN' for x in http.get('/api/v3/parking/snapshot',headers=headers).json()['slots']),seconds=42,interval=2)
  stale_slots=http.get('/api/v3/parking/snapshot',headers=headers).json()
  assert stale_slots['connection']['device']=='ONLINE' and stale_slots['available']==0
  producer.slot_refresh_enabled.set()
  wait(lambda:http.get('/api/v3/parking/snapshot',headers=headers).json()['connection']['synchronized'],seconds=22,interval=2)
  results.append({'slot_freshness_independent_of_heartbeat':'PASS'})
  # Keep MQTT alive but stop device telemetry; freshness must fail closed.
  producer.telemetry_enabled.clear()
  wait(lambda:http.get('/api/v3/parking/snapshot',headers=headers).json()['connection']['device']=='OFFLINE',seconds=42,interval=2)
  stale=http.get('/api/v3/parking/snapshot',headers=headers).json()
  assert all(x['occupancy']=='UNKNOWN' and not x['trusted'] for x in stale['slots'])
  assert stale['available']==0
  producer.telemetry_enabled.set()
  wait(lambda:http.get('/api/v3/ready',headers=headers).status_code==200,seconds=22)
  # Drop only this simulator connection, preserve boot/dedup, use one reconnect worker.
  producer.client.disconnect()
  wait(lambda:producer.connected.is_set() and producer.sim.connection_id!=initial_connection,seconds=22)
  wait(lambda:http.get('/api/v3/ready',headers=headers).status_code==200,seconds=22)
  assert producer.sim.boot_id==initial_boot
  with owner.engine.connect() as ctl:
   assert ctl.scalar(text('select count(*) from sp_v3.gate_commands'))==4
   assert ctl.scalar(text("select count(*) from sp_v3.outbox where state='ACKED'"))==4
  results.append({'telemetry_timeout_UNKNOWN':'PASS','snapshot_recovery':'PASS','producer_reconnect':'PASS','OPEN_replay':'NONE','reconnect_attempts':producer.reconnect_attempts})
  print(json.dumps(results,indent=2))
  save()
  if a.keep_running:
   print('Demo running. Private config/user files:',private,flush=True)
   while True:time.sleep(1)
 except Exception:
  (e/'failure.txt').write_text(traceback.format_exc(),encoding='utf-8');raise
 finally:
  if producer:
   try:producer.close()
   except Exception:pass
  if process:
   process.terminate()
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:process.kill();process.wait()
   commands.append({'backend_exit_code':process.returncode})
  if log:log.close()
  if owner:owner.dispose()
  try:(e/'broker.log').write_text(docker(['logs',name]),encoding='utf-8')
  except Exception:pass
  try:docker(['rm','-f',name])
  except Exception:pass
  save()
if __name__=='__main__':main()
