"""Small real PostgreSQL regression for IR-02; fresh explicit test DB only."""
from pathlib import Path
import argparse,json,sys,datetime
import psycopg
from sqlalchemy.engine import make_url
from sqlalchemy import text
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R/'backend'))
from app.v3.database import Database
def main():
 p=argparse.ArgumentParser();p.add_argument('--owner-file',type=Path,required=True);p.add_argument('--runtime-file',type=Path,required=True);p.add_argument('--database',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 assert a.database.startswith('spv3_test_')
 c=json.loads(a.owner_file.read_text(encoding='utf-8-sig'));secret=json.loads(a.runtime_file.read_text())
 assert c['host']=='127.0.0.1' and c['port']==55432
 with psycopg.connect(**{**c,'dbname':'postgres'},autocommit=True) as db:
  directory=db.execute("select current_setting('data_directory')").fetchone()[0]
  assert Path(directory).resolve()==(a.owner_file.parent/'host-pgdata').resolve()
  assert not db.execute('select 1 from pg_database where datname=%s',(a.database,)).fetchone();db.execute('CREATE DATABASE '+a.database)
 from sqlalchemy import URL
 def url(user,password):return URL.create('postgresql+psycopg',username=user,password=password,host=c['host'],port=c['port'],database=a.database)
 owner=Database(url(c['user'],c['password']),app_role=False);owner.migrate('head')
 app=Database(url('sp_v3_app',secret['password']));app.acquire_ownership();record={'database':a.database,'checks':[]}
 try:
  with app.transaction() as s:
   identity=s.execute(text('select current_user,session_user,pg_backend_pid()')).one()
   assert identity[2]==app.ownership_pid
   s.execute(text('update sp_v3.runtime_state set revision=1'))
  record['checks'].append({'valid_commit':'PASS','identity':list(identity)})
  try:
   with app.engine.begin() as raw:
    raw.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
    raw.execute(text('update sp_v3.runtime_state set revision=424242'))
   raise AssertionError('Pool mutation unexpectedly accepted')
  except Exception as exc:
   assert getattr(getattr(exc,'orig',None),'sqlstate',None)=='42501';record['checks'].append({'raw_pool_update':'REJECTED_42501'})
  conn=app.ownership_connection
  conn.execute(text('SET CONSTRAINTS ALL IMMEDIATE'));conn.execute(text('update sp_v3.runtime_state set revision=424242'))
  pid=app.ownership_pid
  with owner.engine.begin() as ctl:
   target=ctl.execute(text('select datname,usename from pg_stat_activity where pid=:pid'),{'pid':pid}).one()
   assert target.datname==a.database and target.usename=='sp_v3_app'
   assert ctl.scalar(text('select pg_terminate_backend(:pid)'),{'pid':pid})
  try:conn.commit();raise AssertionError('Dead leased transaction committed')
  except Exception as exc:
   assert type(exc).__name__!='AssertionError';record['checks'].append({'commit_after_lease_termination':'REJECTED','error':type(exc).__name__})
  with owner.engine.connect() as ctl:assert ctl.scalar(text('select revision from sp_v3.runtime_state'))==1
  record['checks'].append({'independent_persisted_state':1,'stale_424242_not_persisted':True})
  app.lose_ownership();app.dispose()
  replacement=Database(url('sp_v3_app',secret['password']));replacement.acquire_ownership()
  with replacement.transaction() as s:s.execute(text('update sp_v3.runtime_state set revision=2'))
  replacement.dispose();record['status']='PASS'
 finally:app.dispose();owner.dispose()
 a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(record,indent=2));print(json.dumps(record,indent=2))
if __name__=='__main__':main()
