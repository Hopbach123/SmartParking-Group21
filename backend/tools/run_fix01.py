"""Isolated FIX01 evidence runner; never prints credentials."""
from pathlib import Path
import json, os, subprocess, sys
import psycopg
from sqlalchemy import URL

R = Path(__file__).resolve().parents[2]
E = R / 'docs/v3/p02-fix01/evidence/current'
E.mkdir(parents=True, exist_ok=True)
W = Path(r'C:\Users\Admin\Documents\Codex\2026-10-18\files-mentioned-by-the-user-codex\work')
c = json.loads((W/'p02/host-pg.secret.json').read_text(encoding='utf-8-sig'))
assert c['host'] == '127.0.0.1' and c['port'] == 55432
with psycopg.connect(**{**c, 'dbname':'postgres'}, autocommit=True) as db:
    identity = db.execute("select version(),current_setting('data_directory'),current_setting('port'),current_user").fetchone()
    assert Path(identity[1]).resolve() == (W/'p02/host-pgdata').resolve()
    assert identity[2] == '55432'
    if not db.execute("select 1 from pg_database where datname='spv3_test_fix01'").fetchone():
        db.execute('CREATE DATABASE spv3_test_fix01')
(E/'environment.json').write_text(json.dumps({'postgres':identity,'python':sys.version,'database':'spv3_test_fix01'},indent=2))
env=os.environ.copy()
env.update(SPV3_TEST_URL=URL.create('postgresql+psycopg',username=c['user'],password=c['password'],host=c['host'],port=c['port'],database='spv3_test_fix01').render_as_string(hide_password=False),PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1',SMART_PARKING_MQTT_ENABLED='false')
stage=sys.argv[1]
cwd=R/'backend'
cmd=[sys.executable,'-B','-m','pytest','-c',str(R/'backend/pytest-v3.ini'),'-v','-p','no:cacheprovider','--basetemp',str(E/(stage+'-temp')),'--junitxml',str(E/(stage+'.xml'))]
if stage in ('reproduce','independent'):
    cmd += [str(R/'docs/v3/p02-review/test_gate_owner.py')]
elif stage=='full':
    cmd += ['tests_v3']
elif stage=='v1':
    cmd=[str(R/'backend/.venv/Scripts/python.exe'),'-B',str(R/'backend/tools/run_fix01_v1.py')]
elif stage=='frontend':
    cwd=R/'frontend'
    cmd=['C:/Program Files/nodejs/node.exe','--test','--test-reporter=junit',*[str(p) for p in (R/'frontend/tests').glob('*.test.js')]]
elif stage=='integrity':
    cmd=[sys.executable,'-B',str(R/'backend/tools/verify_fix01_integrity.py')]
else:
    raise ValueError(stage)
record={'command':cmd,'cwd':str(cwd),'exit_code':None,'status':'RUNNING'}
def save(): (E/(stage+'-command.json')).write_text(json.dumps(record,indent=2))
save()
with (E/(stage+'.stdout.log')).open('w',encoding='utf-8') as out,(E/(stage+'.stderr.log')).open('w',encoding='utf-8') as err:
    try:
        run=subprocess.run(cmd,cwd=cwd,env=env,stdout=out,stderr=err,timeout=300)
        record.update(exit_code=run.returncode,status='FINISHED')
    except subprocess.TimeoutExpired:
        record.update(status='TIMEOUT')
save()
print(stage,record)
sys.exit(record['exit_code'] if record['exit_code'] is not None else 124)
