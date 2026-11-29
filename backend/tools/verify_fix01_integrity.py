"""Verify frozen artifacts, unchanged v1 and preserved SQLite archive."""
from pathlib import Path
import hashlib,json,os,sys,platform,subprocess,importlib.metadata
from sqlalchemy import text
R=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(R/'backend'))
from app.v3.database import Database
from app.v3.archive import inspect_backup,import_backup,sha
E=R/'docs/v3/p02-fix01/evidence/current'
old=Path(r'C:\Users\Admin\Documents\Codex\2026-10-18\files-mentioned-by-the-user-codex\outputs/p02-database/evidence')
freeze=R/'docs/v3/contract-3.0-rc2'
frozen=json.loads((freeze/'artifact-manifest.json').read_text())
for name,digest in frozen.items():assert sha(freeze/name)==digest,name
v1=json.loads((old/'v1-source-before.json').read_text())
for name,digest in v1.items():assert sha(R/name)==digest,name
before=json.loads((E/'source-before.json').read_text())
unchanged=['backend/alembic_v3/versions/0001_rc2.py','backend/alembic_v3/schema_rc2.sql','backend/alembic_v3/guards.sql','backend/app/v3/models.py']
for name in unchanged:assert sha(R/name).upper()==before[name],name
backup=old/'private/v1-before-v3.sqlite3'
expected=json.loads((R/'docs/v3/p02/evidence/sqlite-archive-manifest.json').read_text())
assert sha(backup)==expected['backup_sha256']
data=inspect_backup(backup)
for name,info in data.items():
    assert {k:v for k,v in info.items() if k!='records'}==expected['tables'][name]
db=Database(os.environ['SPV3_TEST_URL'],app_role=False)
db.migrate('head');app=Database(os.environ['SPV3_TEST_URL'])
first=import_backup(app,backup);second=import_backup(app,backup)
assert first==second
with app.transaction() as s:
    assert s.scalar(text('select count(*) from sp_v3.legacy_events'))==64
    assert s.scalar(text('select count(*) from sp_v3.parking_sessions'))==0
    rows=s.execute(text('select source_table,source_id,data from sp_v3.legacy_events')).all()
    for table,key,value in rows:assert dict(data[table]['records'])[key]==value
app.dispose()
db.migrate('0001_rc2',downgrade=True)
with db.engine.connect() as c:assert c.scalar(text('select count(*) from sp_v3.legacy_events'))==64
db.migrate('head')
with db.engine.connect() as c:
    assert c.scalar(text('select count(*) from sp_v3.legacy_events'))==64
    assert c.scalar(text("select count(*) from information_schema.tables where table_schema='sp_v3'"))==19
    for table,key,value in c.execute(text('select source_table,source_id,data from sp_v3.legacy_events')):
        assert dict(data[table]['records'])[key]==value
db.dispose()
assert sha(backup)==expected['backup_sha256']
result={'status':'PASS','frozen_artifacts':len(frozen),'v1_files_unchanged':len(v1),'unchanged_migration_and_models':unchanged,'sqlite_backup_sha256':sha(backup),'archive_rows':64,'repeat_import_idempotent':True,'archive_preserved_across_downgrade_upgrade':True,'parking_sessions_created':0,'schema_tables':19,'test_database':'spv3_test_fix01'}
result['environment']={'platform':platform.platform(),'node':subprocess.check_output(['C:/Program Files/nodejs/node.exe','--version'],text=True).strip(),'packages':{n:importlib.metadata.version(n) for n in ['SQLAlchemy','alembic','psycopg','pytest']}}
(E/'integrity.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
