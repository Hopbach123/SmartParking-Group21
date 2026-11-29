"""Consistent read-only v1 SQLite backup and idempotent PG legacy archive."""
from pathlib import Path
from datetime import datetime,timezone
from uuid import uuid4
import sqlite3,json,hashlib
from sqlalchemy import select,func
from sqlalchemy.dialects.postgresql import insert
from .models import LegacyEvent,RuntimeState,AuditLog

TABLES={'parking_slots','parking_events','gate_commands','gate_state','gate_ack_audit'}
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def inspect_backup(path):
 with sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro',uri=True) as db:
  db.row_factory=sqlite3.Row
  if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('SQLite integrity check failed')
  if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('SQLite foreign key violations')
  names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
  if not names<=TABLES:raise ValueError('Unreviewed SQLite table set; do not infer v2 migration')
  result={}
  for table in sorted(names):
   columns=db.execute(f'PRAGMA table_info("{table}")').fetchall()
   keys=[r['name'] for r in sorted(columns,key=lambda r:r['pk']) if r['pk']]
   if not keys:raise ValueError('Archive requires stable table primary keys')
   rows=[dict(r) for r in db.execute(f'SELECT * FROM "{table}"')]
   records=sorted([(json.dumps([r[k] for k in keys],sort_keys=True,separators=(',',':')),r) for r in rows],key=lambda x:x[0])
   canonical=json.dumps(records,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
   result[table]={'row_count':len(records),'rows_sha256':hashlib.sha256(canonical).hexdigest(),'records':records}
  return result
def backup_v1(source,destination):
 source,destination=Path(source).resolve(),Path(destination).resolve()
 if not source.is_file() or source==destination or destination.exists():raise ValueError('Existing source and new distinct backup file required')
 destination.parent.mkdir(parents=True,exist_ok=True)
 with sqlite3.connect(f'{source.as_uri()}?mode=ro',uri=True) as old,sqlite3.connect(destination) as new:old.backup(new)
 data=inspect_backup(destination)
 with sqlite3.connect(f'{destination.as_uri()}?mode=ro',uri=True) as check:
  version=check.execute('PRAGMA user_version').fetchone()[0]
 return {'backup_sha256':sha(destination),'schema_version':version,
  'tables':{k:{x:v for x,v in value.items() if x!='records'} for k,value in data.items()},'source_open_mode':'ro','parking_sessions_created':0}
def import_backup(database,backup):
 backup=Path(backup).resolve();digest=sha(backup);data=inspect_backup(backup)
 with database.transaction() as s:
  control=s.scalar(select(RuntimeState).where(RuntimeState.singleton==1).with_for_update())
  for table,info in data.items():
   for source_id,row in info['records']:
    s.execute(insert(LegacyEvent).values(source_sha256=digest,source_table=table,source_id=source_id,data=row,imported_at=datetime.now(timezone.utc)).on_conflict_do_nothing())
  counts={table:s.scalar(select(func.count()).select_from(LegacyEvent).where(LegacyEvent.source_sha256==digest,LegacyEvent.source_table==table)) for table in data}
  if counts!={t:v['row_count'] for t,v in data.items()}:raise RuntimeError('Legacy archive row counts differ')
  s.add(AuditLog(actor_id=None,action='legacy.archive',resource=digest,outcome='200',correlation_id=uuid4(),received_at=datetime.now(timezone.utc),details={'backup_sha256':digest,'sessions_created':'0'}))
  control.revision+=1;control.updated_at=datetime.now(timezone.utc)
 return {'backup_sha256':digest,'row_counts':counts,'parking_sessions_created':0}
