"""Explicit isolated PostgreSQL test database. Never reads the v1 .env."""
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.exc import DBAPIError
from psycopg.errors import InsufficientPrivilege
from alembic import command
from alembic.config import Config
import os
import threading

ROOT=Path(__file__).resolve().parents[2]
def validate_test_url(value):
 try:url=make_url(value)
 except Exception:raise ValueError('Invalid PostgreSQL test URL') from None
 if url.drivername!='postgresql+psycopg' or url.host not in ('127.0.0.1','localhost','::1') or not (url.database or '').startswith('spv3_test_'):
  raise ValueError('P02 accepts explicit loopback spv3_test_* PostgreSQL databases only')
 return url
class Database:
 def __init__(self,url,*,app_role=True):
  self.app_role=app_role
  self.ownership_state='NEW';self.ownership_connection=None;self.ownership_pid=None
  self.ownership_generation=None;self.ownership_lock=threading.RLock();self.on_ownership_lost=None
  self._transaction_thread=threading.local()
  self.url=validate_test_url(url)
  self.engine=create_engine(self.url,pool_pre_ping=True,pool_size=8,max_overflow=8,echo=False,hide_parameters=True,connect_args={'connect_timeout':5,'options':'-c timezone=UTC -c application_name=smartparking_p02'})
  if app_role:
   @event.listens_for(self.engine,'connect')
   def role(connection,record):
    connection.autocommit=True
    with connection.cursor() as cursor:
     cursor.execute("""SELECT current_user,session_user,rolsuper,rolcreaterole,
       rolcreatedb,rolreplication,rolbypassrls,rolcanlogin,
       EXISTS(SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)
       FROM pg_roles WHERE rolname=current_user""")
     identity=cursor.fetchone()
     if not identity or identity[0:2]!=('sp_v3_app','sp_v3_app') or any(identity[2:7]) or not identity[7] or identity[8]:
      raise DBAPIError(None,None,InsufficientPrivilege('Runtime requires direct least-privilege sp_v3_app LOGIN'))
    connection.autocommit=False
 @contextmanager
 def transaction(self):
  # Test harness may opt into initial acquisition; LOST never reacquires.
  if self.app_role and self.ownership_state=='NEW' and os.getenv('SPV3_TEST_INITIAL_OWNER')=='1':self.acquire_ownership()
  # Runtime writes execute on exactly the lease-owning backend. The read pool
  # never receives delegated DML authority. Threads serialize this one writer.
  lock=self.ownership_lock if self.app_role and self.ownership_state=='ACTIVE' else threading.RLock()
  with lock:
   try:
    if self.app_role and self.ownership_state=='LOST':raise PermissionError('WRITER_LOST')
    if self.app_role and self.ownership_state=='ACTIVE':
     if getattr(self._transaction_thread,'active',False):raise RuntimeError('Nested authoritative transaction is not supported')
     self.verify_ownership()
     self._transaction_thread.active=True
     try:
      with self.ownership_connection.begin():
       with Session(self.ownership_connection,expire_on_commit=False) as session:
        with session.begin():yield session
     finally:self._transaction_thread.active=False
    else:
     with Session(self.engine,expire_on_commit=False) as session:
      with session.begin():yield session
   except (DBAPIError,PermissionError):
    if self.app_role and self.ownership_state=='ACTIVE':
     # A business rejection does not invalidate authority; connection/fencing does.
     import sys
     exc=sys.exc_info()[1];code=getattr(getattr(exc,'orig',None),'sqlstate',None)
     if code is None or code.startswith('08') or code in ('57P01','57P02','57P03') or code=='42501' and 'WRITER_FENCED' in str(exc):self.lose_ownership()
    raise
 def lose_ownership(self):
  if self.ownership_state in ('ACTIVE','NEW'):
   self.ownership_state='LOST'
   if self.on_ownership_lost:self.on_ownership_lost()
 def acquire_ownership(self):
  with self.ownership_lock:
   if self.ownership_state=='ACTIVE':return self.ownership_connection
   if self.ownership_state!='NEW':raise PermissionError('WRITER_CANNOT_REACQUIRE')
   conn=self.engine.connect()
   try:
    generation=conn.scalar(text('select sp_v3.claim_writer()'))
    pid=conn.scalar(text('select pg_backend_pid()'));conn.commit()
   except Exception:
    conn.close();self.ownership_state='LOST';raise
   self.ownership_connection=conn;self.ownership_pid=pid;self.ownership_generation=generation;self.ownership_state='ACTIVE'
   return conn
 def verify_ownership(self):
  with self.ownership_lock:
   if self.ownership_state!='ACTIVE':raise PermissionError('WRITER_LOST')
   try:
    self.ownership_connection.execute(text('select sp_v3.require_writer()'));self.ownership_connection.commit()
   except Exception:
    self.lose_ownership();raise
 def authorize_connection(self,pid):
  if pid!=self.ownership_pid:raise PermissionError('POOL_WRITE_AUTHORITY_REMOVED')
  self.verify_ownership()
 def rebind_existing_lease(self):
  if self.ownership_state=='ACTIVE':
   with self.ownership_lock:
    try:
     if self.ownership_connection.scalar(text("select to_regprocedure('sp_v3.claim_writer()')")):
      self.ownership_generation=self.ownership_connection.scalar(text('select sp_v3.claim_writer()'))
     self.ownership_connection.commit()
    except Exception:self.lose_ownership();raise
 def release_ownership(self):
  with self.ownership_lock:
   conn=self.ownership_connection;self.ownership_connection=None
   if self.ownership_state!='LOST':self.ownership_state='CLOSED'
   if conn is not None:
    try:
     conn.rollback();conn.execute(text('select pg_advisory_unlock(21021,300)'));conn.commit()
    except DBAPIError:
     # The server already released a terminated session's lock. Never mask the
     # original failure with an unlock exception or reconnect/reacquire here.
     try:conn.invalidate()
     except Exception:pass
    finally:conn.close()
 def migrate(self,target='head',*,downgrade=False):
  if self.app_role:raise PermissionError('Migration requires explicit owner connection')
  with self.engine.begin() as connection:
   config=Config(str(ROOT/'alembic-v3.ini'));config.attributes['connection']=connection
   if target=='base' or downgrade:command.downgrade(config,target)
   else:command.upgrade(config,target)
  if getattr(self,'after_migrate',None):self.after_migrate()
 def dispose(self):self.release_ownership();self.engine.dispose()
