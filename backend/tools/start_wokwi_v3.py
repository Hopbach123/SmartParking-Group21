"""Wokwi-only test environment. Never instantiates a Python device producer."""
from pathlib import Path
import argparse,json,os,secrets,socket,subprocess,sys,tempfile,time
from uuid import uuid4
import httpx,psycopg
from sqlalchemy import URL,text
from sqlalchemy.engine import make_url
from alembic.config import Config
from alembic.script import ScriptDirectory
from argon2 import PasswordHasher
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'backend'))
from app.v3.database import Database
from app.v3.mqtt_config import load_mqtt,load_env_file

def ensure_free_listener(port):
 with socket.socket() as probe:
  if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
   probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
  try:probe.bind(('127.0.0.1',port))
  except OSError as error:
   raise RuntimeError(f'Cannot listen on 127.0.0.1:{port} (OS error {error.errno}). Check listeners and excluded TCP port ranges.') from None

def main():
 p=argparse.ArgumentParser()
 p.add_argument('--anpr-config',type=Path,help='Enable the isolated loopback OCR worker; keep its venv/model cache outside source')
 p.add_argument('--frontend',action='store_true',help='Start the existing Vite dashboard if port 5175 is free')
 p.add_argument('--resume',action='store_true',help='Reuse this run, its accounts and its current-head database')
 p.add_argument('--run',required=True);p.add_argument('--owner-file',type=Path,required=True);p.add_argument('--runtime-file',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);p.add_argument('--keep-running',action='store_true');p.add_argument('--mqtt-env',type=Path,required=True);p.add_argument('--api-port',type=int,default=58003);a=p.parse_args()
 if not a.run.isascii() or not a.run.replace('_','').isalnum() or len(a.run)>40:
  p.error('run requires 1–40 ASCII letters, digits or underscores')
 if not 1024<=a.api_port<=65535:p.error('invalid API port')
 ensure_free_listener(a.api_port)
 if not a.mqtt_env.is_file():raise ValueError('Private MQTT env file missing; no fallback')
 load_env_file(a.mqtt_env)
 endpoint=load_mqtt({'mode':'SIMULATION','environment':'test'},require_remote=True)
 if endpoint.tls:endpoint.ssl_context()
 e=a.evidence;e.mkdir(parents=True,exist_ok=False);private=Path(tempfile.gettempdir())/('spv3-demo-'+a.run)
 configpath=private/'backend.secret.json';accounts=private/'demo-users.secret.json'
 if a.resume:
  if not configpath.is_file() or not accounts.is_file():p.error('Existing run configuration and accounts are required to resume')
 else:private.mkdir(exist_ok=False)
 dbname='spv3_test_wokwi_'+a.run;apiport=a.api_port
 commands=[];results=[];process=None;log=None;owner=None;http=None;ocr_process=None;ocr_log=None;ui_process=None;ui_log=None
 def save():
  (e/'commands.json').write_text(json.dumps(commands,indent=2));(e/'results.json').write_text(json.dumps(results,indent=2,default=str))
 def wait(check,seconds=10):
  deadline=time.monotonic()+seconds
  while time.monotonic()<deadline:
   try:
    if check():return
   except (httpx.HTTPError,ConnectionError):pass
   time.sleep(.1)
  raise AssertionError('Demo integration condition timed out')
 def stop_backend():
  nonlocal process
  if process is None:return
  if process.poll() is None:
   # The Windows virtualenv redirector has its own Python child. Stop the
   # complete process tree we started so the old writer cannot retain the port.
   if os.name=='nt':
    subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
   else:process.terminate()
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:process.kill();process.wait()
  commands[-1].update(status='FINISHED',exit_code=process.returncode)
  process=None
  save()
 def start_backend():
  nonlocal process
  ensure_free_listener(apiport)
  env=os.environ.copy()
  env.update(SPV3_CONFIG=str(configpath),PYTHONDONTWRITEBYTECODE='1')
  if a.anpr_config:env['SPV3_ANPR_CONFIG']=str(a.anpr_config.resolve())
  cmd=[sys.executable,'-B','-m','uvicorn','app.v3.server:factory','--factory',
       '--host','127.0.0.1','--port',str(apiport),'--no-access-log']
  process=subprocess.Popen(cmd,cwd=R/'backend',env=env,stdout=log,stderr=log)
  commands.append({'command':cmd,'pid':process.pid,'status':'STARTED'})
  save()
  def ready():
   if process.poll() is not None:raise RuntimeError('Backend stopped before readiness')
   return http.get('/health').status_code==200 and process.poll() is None
  wait(ready,seconds=45)
  commands[-1]['ready']=True
  save()
 try:
  c=json.loads(a.owner_file.read_text(encoding='utf-8-sig'));secret=json.loads(a.runtime_file.read_text())
  assert c['host']=='127.0.0.1' and c['port']==55432
  with psycopg.connect(**{**c,'dbname':'postgres'},autocommit=True) as ctl:
   assert Path(ctl.execute("select current_setting('data_directory')").fetchone()[0]).resolve()==(a.owner_file.parent/'host-pgdata').resolve()
   exists=bool(ctl.execute('select 1 from pg_database where datname=%s',(dbname,)).fetchone())
   if exists!=a.resume:p.error('Use --resume for an existing run, or choose a new run name for provisioning')
   if not exists:ctl.execute('CREATE DATABASE '+dbname)
  def url(user,password):return URL.create('postgresql+psycopg',username=user,password=password,host=c['host'],port=c['port'],database=dbname).render_as_string(hide_password=False)
  owner=Database(url(c['user'],c['password']),app_role=False)
  if a.resume:
   saved=json.loads(configpath.read_text(encoding='utf-8-sig'))
   if (make_url(saved['database_url'])!=make_url(url('sp_v3_app',secret['password'])) or
       (saved.get('device_source'),saved.get('mode'),saved.get('environment'))!=('WOKWI','SIMULATION','test') or
       load_mqtt(saved,environ={})!=endpoint):
    p.error('Saved database, Wokwi profile or broker differs from the requested run')
   expected=ScriptDirectory.from_config(Config(str(R/'backend/alembic-v3.ini'))).get_heads()
   with owner.engine.connect() as ctl:
    if list(ctl.scalars(text('select version_num from public.alembic_version order by 1')))!=sorted(expected):
     p.error('Stored schema differs from source head; explicitly verify backup and migration before resuming')
   users=json.loads(accounts.read_text(encoding='utf-8-sig'))
  else:
   owner.migrate('head')
   users={}
   with owner.engine.begin() as ctl:
    for role in ['ADMIN','OPERATOR']:
     password=secrets.token_urlsafe(18)
     uid=uuid4();username='demo-'+role.lower();users[role]={'id':str(uid),'username':username,'password':password}
     ctl.execute(text('INSERT INTO sp_v3.operator_users VALUES(:id,:username,:hash,:role,true,clock_timestamp())'),{'id':uid,'username':username,'hash':PasswordHasher().hash(password),'role':role})
   settings=dict(database_url=url('sp_v3_app',secret['password']),**endpoint.settings(),
                mode='SIMULATION',environment='test',device_source='WOKWI',
                origins=['http://127.0.0.1:5174','http://localhost:5174','http://127.0.0.1:5175','http://localhost:5175'])
   configpath.write_text(json.dumps(settings));accounts.write_text(json.dumps(users,indent=2))
  if a.anpr_config:
   ocr=json.loads(a.anpr_config.read_text(encoding='utf8'))
   from urllib.parse import urlsplit
   target=urlsplit(ocr['worker_url'])
   if target.hostname!='127.0.0.1' or target.scheme!='http' or not target.port:raise ValueError('OCR requires loopback worker')
   def ocr_ready():
    with httpx.Client(timeout=2,trust_env=False) as client:
     return client.get(ocr['worker_url']+'/health',headers={'X-SPV3-OCR-Key':ocr['worker_key']}).json().get('status')=='READY'
   try:reused_ocr=ocr_ready()
   except (httpx.HTTPError,ValueError):reused_ocr=False
   ocr_status='READY'
   if not reused_ocr:
    try:
     ensure_free_listener(target.port)
     ocr_log=(e/'ocr.log').open('x',encoding='utf8')
     ocr_process=subprocess.Popen([sys.executable,'-B',str(R/'backend/tools/start_anpr.py'),'--config',str(a.anpr_config.resolve())],cwd=R,stdout=ocr_log,stderr=ocr_log)
     wait(ocr_ready,seconds=60)
    except (AssertionError,OSError,RuntimeError):
     # OCR is optional. Never replace its endpoint or reset the parking DB.
     ocr_status='OFFLINE_MANUAL_FALLBACK'
     print('OCR unavailable; continuing with operator plate confirmation.',flush=True)
   results.append({'OCR_worker':ocr_status,'reused_existing_worker':reused_ocr,'database_access':False})
  log=(e/'backend.log').open('w',encoding='utf-8')
  http=httpx.Client(base_url=f'http://127.0.0.1:{apiport}',timeout=3,trust_env=False)
  startup_delay=1
  while True:
   try:
    start_backend()
    break
   except (RuntimeError,AssertionError,OSError):
    stop_backend()
    if not a.keep_running:raise
    print('Startup unavailable. Retrying on the same database.',flush=True)
    time.sleep(startup_delay)
    startup_delay=min(startup_delay*2,30)
  for role,user in users.items():
   login=http.post('/api/v3/auth/login',json={'username':user['username'],'password':user['password']})
   if login.status_code!=200 or login.json().get('role')!=role:raise RuntimeError('Demo login smoke failed')
  if a.frontend:
   try:
    ensure_free_listener(5175);launch_ui=True
   except RuntimeError:launch_ui=False
   if launch_ui:
    ui_log=(e/'frontend.log').open('x',encoding='utf8')
    ui_process=subprocess.Popen(['node',str(R/'frontend/node_modules/vite/bin/vite.js'),'--config',str(R/'frontend/vite-public-demo.config.js'),'--strictPort'],
       cwd=R,env={**os.environ,'SPV3_API_PORT':str(apiport)},stdout=ui_log,stderr=ui_log)
   wait(lambda:httpx.get('http://127.0.0.1:5175/health',timeout=2,trust_env=False).status_code==200,seconds=20)
   results.append({'Dashboard':'http://127.0.0.1:5175/','started_frontend':launch_ui})
  results.append({'API_health':'PASS','ADMIN_login':'PASS','device_source':'WOKWI_ONLY','Python_producer':'NOT_STARTED','ESP32_MQTT':'WAITING_NOT_VERIFIED','database':dbname,'broker_host':endpoint.host,'mqtt_tls':endpoint.tls})
  save()
  print(f'Wokwi backend ready; API http://127.0.0.1:{apiport}. Private user/config directory:',private,flush=True)
  if a.keep_running:
   print('PUBLIC DEMO: anonymous broker, synthetic data only. Use matching public-demo sketch; no Gateway or Python producer.' if endpoint.public_demo else 'Configure Wokwi sketch with separate device credentials and provider CA. No Gateway or Python producer is used.',flush=True)
   missed=0;backoff=1
   while True:
    time.sleep(2)
    try:healthy=process.poll() is None and http.get('/health').status_code==200
    except httpx.HTTPError:healthy=False
    if healthy:
     missed=0;backoff=1
     continue
    missed+=1
    if process.poll() is None and missed<3:continue
    print('Backend unavailable. Restarting with a new PostgreSQL writer on the same database.',flush=True)
    stop_backend()
    while process is None:
     time.sleep(backoff)
     try:start_backend()
     except (RuntimeError,AssertionError,OSError):
      stop_backend()
      backoff=min(backoff*2,30)
    missed=0

 except Exception:
  (e/'failure.txt').write_text('Launcher failed; inspect local runtime logs. Error detail omitted to avoid credential disclosure.',encoding='utf-8');raise RuntimeError('Wokwi remote launcher failed; configuration and service preflight required') from None
 finally:
  stop_backend()
  for child,stream in [(ocr_process,ocr_log),(ui_process,ui_log)]:
   if child is not None and child.poll() is None:
    if os.name=='nt':subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    else:child.terminate()
    child.wait(timeout=10)
   if stream:stream.close()
  if http:http.close()
  if log:log.close()
  if owner:owner.dispose()
  save()
if __name__=='__main__':main()
