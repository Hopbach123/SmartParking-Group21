from pathlib import Path
import json, os, subprocess, sys
import argparse
p=argparse.ArgumentParser();p.add_argument('--credentials',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);args=p.parse_args()
R=Path(__file__).resolve().parents[2]
W=Path(__file__).resolve().parent
E=args.evidence.resolve();E.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(R/'backend'))
import psycopg
from psycopg import sql
from sqlalchemy import URL
c=json.loads((args.credentials.resolve()).read_text(encoding='utf-8-sig'))
assert c['host']=='127.0.0.1' and c['dbname'].startswith('spv3_test_')
with psycopg.connect(**{**c,'dbname':'postgres'},autocommit=True) as db:
    identity=db.execute('select version(), current_setting(\'data_directory\')').fetchone()
    assert Path(identity[1]).resolve()==(args.credentials.resolve().parent/'host-pgdata').resolve(), 'Unexpected PostgreSQL cluster; refusing migration'
    (E/'postgres-identity.json').write_text(json.dumps(identity,indent=2))
    if not db.execute('select 1 from pg_database where datname=%s',(c['dbname'],)).fetchone():
        db.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(c['dbname'])))
env=os.environ.copy()
env['SPV3_TEST_URL']=URL.create('postgresql+psycopg',username=c['user'],password=c['password'],host=c['host'],port=c['port'],database=c['dbname']).render_as_string(hide_password=False)
env['PYTEST_DISABLE_PLUGIN_AUTOLOAD']='1'
cmd=[sys.executable,'-B','-m','pytest','-c','pytest-v3.ini','-v','-p','no:cacheprovider','--basetemp',str(E/'pytest-temp'),'--junitxml',str(E/'postgres-tests.xml')]
p=subprocess.run(cmd,cwd=R/'backend',env=env,capture_output=True,text=True)
(E/'postgres-tests.log').write_text(p.stdout+p.stderr,encoding='utf-8')
(E/'postgres-test-command.json').write_text(json.dumps({'command':cmd,'exit_code':p.returncode},indent=2))
print((p.stdout+p.stderr)[-10000:]);sys.exit(p.returncode)
