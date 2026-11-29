"""Wokwi-only test environment. Never instantiates a Python device producer."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,secrets,subprocess,sys,tempfile,time,traceback
from uuid import uuid4
import httpx,psycopg
from sqlalchemy import URL,text
from argon2 import PasswordHasher
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'backend'))
from app.v3.database import Database
from app.v3.mqtt_config import load_mqtt,load_env_file
def main():
 p=argparse.ArgumentParser();p.add_argument('--run',required=True);p.add_argument('--owner-file',type=Path,required=True);p.add_argument('--runtime-file',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);p.add_argument('--keep-running',action='store_true');p.add_argument('--mqtt-env',type=Path,required=True);p.add_argument('--api-port',type=int,default=58003);a=p.parse_args()
 assert a.run.replace('_','').isalnum()
 if not a.mqtt_env.is_file():raise ValueError('Private MQTT env file missing; no fallback')
 load_env_file(a.mqtt_env)
 endpoint=load_mqtt({'mode':'SIMULATION','environment':'test'},require_remote=True)
 if endpoint.tls:endpoint.ssl_context()
 e=a.evidence;e.mkdir(parents=True,exist_ok=False);private=Path(tempfile.gettempdir())/('spv3-demo-'+a.run);private.mkdir(exist_ok=False)
 dbname='spv3_test_wokwi_'+a.run;apiport=a.api_port
 if not 1024<=apiport<=65535:raise ValueError('Invalid API port')
 commands=[];results=[];process=None;log=None;owner=None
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
   for role in ['ADMIN','OPERATOR']:
    uid=uuid4();username='demo-'+role.lower();users[role]={'id':str(uid),'username':username,'password':password}
    ctl.execute(text('INSERT INTO sp_v3.operator_users VALUES(:id,:username,:hash,:role,true,clock_timestamp())'),{'id':uid,'username':username,'hash':PasswordHasher().hash(password),'role':role})
  settings=dict(database_url=url('sp_v3_app',secret['password']),**endpoint.settings(),mode='SIMULATION',environment='test',origins=['http://127.0.0.1:5174','http://localhost:5174','http://127.0.0.1:5175','http://localhost:5175'])
  configpath=private/'backend.secret.json';configpath.write_text(json.dumps(settings));(private/'demo-users.secret.json').write_text(json.dumps(users,indent=2))
  env=os.environ.copy();env.update(SPV3_CONFIG=str(configpath),PYTHONDONTWRITEBYTECODE='1')
  cmd=[sys.executable,'-B','-m','uvicorn','app.v3.server:factory','--factory','--host','127.0.0.1','--port',str(apiport),'--no-access-log']
  log=(e/'backend.log').open('w',encoding='utf-8');process=subprocess.Popen(cmd,cwd=R/'backend',env=env,stdout=log,stderr=log)
  commands.append({'command':cmd,'pid':process.pid,'status':'STARTED','config':'external private JSON; credentials not packaged'})
  http=httpx.Client(base_url=f'http://127.0.0.1:{apiport}',timeout=5)
  # Remote broker startup can exceed the short local-fixture timeout.
  # Success still requires a real health response and authenticated login.
  wait(lambda:http.get('/health').status_code==200,seconds=45)
  login=http.post('/api/v3/auth/login',json={'username':users['ADMIN']['username'],'password':password});assert login.status_code==200,login.text
  headers={'Authorization':'Bearer '+login.json()['access_token']}
  results.append({'API_health':'PASS','ADMIN_login':'PASS','device_source':'WOKWI_ONLY','Python_producer':'NOT_STARTED','ESP32_MQTT':'WAITING_NOT_VERIFIED','database':dbname,'broker_host':endpoint.host,'mqtt_tls':endpoint.tls})
  save()
  print(f'Wokwi backend ready; API http://127.0.0.1:{apiport}. Private user/config directory:',private,flush=True)
  if a.keep_running:
   print('PUBLIC DEMO: anonymous broker, synthetic data only. Use matching public-demo sketch; no Gateway or Python producer.' if endpoint.public_demo else 'Configure Wokwi sketch with separate device credentials and provider CA. No Gateway or Python producer is used.',flush=True)
   while True:time.sleep(1)

 except Exception:
  (e/'failure.txt').write_text('Launcher failed; inspect local runtime logs. Error detail omitted to avoid credential disclosure.',encoding='utf-8');raise RuntimeError('Wokwi remote launcher failed; configuration and service preflight required') from None
 finally:
  if process:
   process.terminate()
   try:process.wait(timeout=10)
   except subprocess.TimeoutExpired:process.kill();process.wait()
   commands.append({'backend_exit_code':process.returncode})
  if log:log.close()
  if owner:owner.dispose()
  save()
if __name__=='__main__':main()
