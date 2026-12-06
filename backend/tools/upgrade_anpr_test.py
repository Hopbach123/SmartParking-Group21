"""Backup verified existing test DB and add ANPR without business-row changes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from sqlalchemy import URL
import psycopg
from psycopg import sql
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.v3.database import Database

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--owner-file',type=Path,required=True)
    p.add_argument('--database',required=True)
    p.add_argument('--out',type=Path,required=True)
    args=p.parse_args()
    if not args.database.startswith('spv3_test_wokwi_'):p.error('Only an explicitly named Wokwi test DB is accepted')
    owner=json.loads(args.owner_file.read_text(encoding='utf-8-sig'))
    assert owner['host']=='127.0.0.1' and owner['port']==55432
    args.out.mkdir(parents=True,exist_ok=False)
    with psycopg.connect(**{**owner,'dbname':args.database},autocommit=True) as db:
        assert Path(db.execute("select current_setting('data_directory')").fetchone()[0]).resolve()==(args.owner_file.parent/'host-pgdata').resolve()
        assert db.execute('select version_num from public.alembic_version').fetchone()[0]=='0011_exit_recovery'
        assert not db.execute("select 1 from pg_locks l join pg_stat_activity a on a.pid=l.pid where a.datname=current_database() and a.usename='sp_v3_app' and l.locktype='advisory' and l.granted").fetchone(), 'Stop the verified project backend first'
        assert not db.execute("select 1 from sp_v3.parking_sessions where state not in ('COMPLETED','CANCELLED','RECOVERY')").fetchone(), 'An active vehicle workflow must finish before maintenance'
        tables=db.execute("select table_schema,table_name from information_schema.tables where table_schema in ('sp_v3','sp_v3_ext') and table_type='BASE TABLE' order by 1,2").fetchall()
        def snapshot():
            rows={}
            for schema,table in tables:
                values=sorted(r[0] for r in db.execute(sql.SQL('select row_to_json(t)::text from {}.{} t').format(sql.Identifier(schema),sql.Identifier(table))))
                rows[schema+'.'+table]=dict(rows=len(values),sha256=hashlib.sha256('\n'.join(values).encode()).hexdigest())
            return rows
        before=snapshot();backup=args.out/'before-0012.dump'
        env={**os.environ,'PGPASSWORD':owner['password']}
        command=['C:/Program Files/PostgreSQL/18/bin/pg_dump.exe','-h','127.0.0.1','-p','55432','-U',owner['user'],'-d',args.database,'-Fc','-f',str(backup)]
        result=subprocess.run(command,env=env,capture_output=True)
        if result.returncode:raise RuntimeError('Backup failed; no migration applied')
        url=URL.create('postgresql+psycopg',username=owner['user'],password=owner['password'],host='127.0.0.1',port=55432,database=args.database)
        target=Database(url.render_as_string(hide_password=False),app_role=False)
        try:target.migrate('0012_anpr')
        finally:target.dispose()
        after=snapshot();assert before==after
        assert db.execute('select version_num from public.alembic_version').fetchone()[0]=='0012_anpr'
        report=dict(database=args.database,migration='0012_anpr',original_tables_unchanged=True,before=before,after=after,
            backup=str(backup),backup_sha256=hashlib.sha256(backup.read_bytes()).hexdigest())
        (args.out/'result.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps(dict(database=args.database,migration='0012_anpr',original_tables_unchanged=True,backup_created=True)))

if __name__=='__main__':main()
