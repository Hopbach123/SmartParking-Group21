"""SQLAlchemy mappings. Alembic SQL/guards are authoritative for constraints."""
from datetime import datetime
from uuid import UUID
from sqlalchemy import MetaData, String, Text, BigInteger, SmallInteger, Integer, Boolean, DateTime, ForeignKey, UniqueConstraint, CheckConstraint, Index, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA='sp_v3'
NON_TERMINAL=('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY')
class Base(DeclarativeBase):metadata=MetaData(schema=SCHEMA)
def uid(pk=False,nullable=False,fk=None):return mapped_column(PGUUID(as_uuid=True),*([ForeignKey(fk,ondelete='RESTRICT')] if fk else []),primary_key=pk,nullable=nullable)
def ts(nullable=False):return mapped_column(DateTime(timezone=True),nullable=nullable)
class RuntimeState(Base):
 __tablename__='runtime_state'
 singleton:Mapped[int]=mapped_column(SmallInteger,primary_key=True)
 writer_pid:Mapped[int|None]=mapped_column(Integer,nullable=True,deferred=True)
 writer_started:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True,deferred=True)
 writer_generation:Mapped[int]=mapped_column(BigInteger,deferred=True)
 writer_delegates:Mapped[dict]=mapped_column(JSONB,deferred=True)
 run_id:Mapped[UUID]=uid();stream_id:Mapped[UUID]=uid();revision:Mapped[int]=mapped_column(BigInteger);updated_at:Mapped[datetime]=ts()
class OperatorUser(Base):
 __tablename__='operator_users'
 user_id:Mapped[UUID]=uid(True);username:Mapped[str]=mapped_column(Text,unique=True);password_hash:Mapped[str]=mapped_column(Text)
 role:Mapped[str]=mapped_column(Text);active:Mapped[bool]=mapped_column(Boolean);created_at:Mapped[datetime]=ts()
class AuthSession(Base):
 __tablename__='auth_sessions'
 auth_id:Mapped[UUID]=uid(True);user_id:Mapped[UUID]=uid(fk='sp_v3.operator_users.user_id');token_hash:Mapped[str]=mapped_column(String(64),unique=True)
 expires_at:Mapped[datetime]=ts();revoked_at:Mapped[datetime|None]=ts(True);created_at:Mapped[datetime]=ts()
class WSTicket(Base):
 __tablename__='ws_tickets'
 ticket_id:Mapped[UUID]=uid(True);auth_id:Mapped[UUID]=uid(fk='sp_v3.auth_sessions.auth_id');ticket_hash:Mapped[str]=mapped_column(String(64),unique=True)
 origin:Mapped[str]=mapped_column(Text);expires_at:Mapped[datetime]=ts();used_at:Mapped[datetime|None]=ts(True)
class Device(Base):
 __tablename__='devices'
 device_id:Mapped[str]=mapped_column(Text,primary_key=True);boot_id:Mapped[UUID|None]=uid(nullable=True);connection_id:Mapped[UUID|None]=uid(nullable=True)
 mode_epoch:Mapped[int]=mapped_column(BigInteger);resync_id:Mapped[UUID|None]=uid(nullable=True);state:Mapped[str]=mapped_column(Text)
 last_seq:Mapped[int]=mapped_column(BigInteger);max_observed_seq:Mapped[int]=mapped_column(BigInteger)
 last_seen:Mapped[datetime|None]=ts(True);baseline_at:Mapped[datetime|None]=ts(True)
class DeviceBoot(Base):
 __tablename__='device_boots'
 device_id:Mapped[str]=mapped_column(ForeignKey('sp_v3.devices.device_id'),primary_key=True);boot_id:Mapped[UUID]=uid(True)
 first_seen_at:Mapped[datetime]=ts();retired_at:Mapped[datetime|None]=ts(True)
class ParkingSlot(Base):
 __tablename__='parking_slots'
 slot_id:Mapped[str]=mapped_column(Text,primary_key=True);device_id:Mapped[str]=mapped_column(ForeignKey('sp_v3.devices.device_id'))
 occupancy:Mapped[str]=mapped_column(Text);trusted:Mapped[bool]=mapped_column(Boolean);received_at:Mapped[datetime|None]=ts(True);revision:Mapped[int]=mapped_column(BigInteger)
class Card(Base):
 __tablename__='cards'
 __table_args__=(UniqueConstraint('registration_actor_id','registration_request_id'),)
 card_id:Mapped[UUID]=uid(True);token_hash:Mapped[str]=mapped_column(String(64),unique=True)
 registration_actor_id:Mapped[UUID]=uid(fk='sp_v3.operator_users.user_id');registration_request_id:Mapped[UUID]=uid()
 label:Mapped[str]=mapped_column(Text);status:Mapped[str]=mapped_column(Text);created_at:Mapped[datetime]=ts();revision:Mapped[int]=mapped_column(BigInteger)
class ParkingSession(Base):
 __tablename__='parking_sessions'
 session_id:Mapped[UUID]=uid(True);card_id:Mapped[UUID]=uid(fk='sp_v3.cards.card_id');slot_id:Mapped[str]=mapped_column(ForeignKey('sp_v3.parking_slots.slot_id'))
 plate_raw:Mapped[str]=mapped_column(Text);plate_normalized:Mapped[str]=mapped_column(Text);state:Mapped[str]=mapped_column(Text)
 recovery_from_state:Mapped[str|None]=mapped_column(Text,nullable=True);recovery_reason:Mapped[str|None]=mapped_column(Text,nullable=True)
 created_by:Mapped[UUID]=uid(fk='sp_v3.operator_users.user_id');created_at:Mapped[datetime]=ts();updated_at:Mapped[datetime]=ts()
 entry_at:Mapped[datetime|None]=ts(True);exit_at:Mapped[datetime|None]=ts(True);revision:Mapped[int]=mapped_column(BigInteger)
for name,column in [('one_held_slot','slot_id'),('one_active_card','card_id'),('one_active_plate','plate_normalized')]:
 Index(name,getattr(ParkingSession,column),unique=True,postgresql_where=ParkingSession.state.in_(NON_TERMINAL))
class GateDevice(Base):
 __tablename__='gate_devices'
 gate_id:Mapped[str]=mapped_column(Text,primary_key=True);device_id:Mapped[str]=mapped_column(ForeignKey('sp_v3.devices.device_id'))
 current_open_command_id:Mapped[UUID|None]=uid(nullable=True)
 state:Mapped[str]=mapped_column(Text);trusted:Mapped[bool]=mapped_column(Boolean);confirmed:Mapped[bool]=mapped_column(Boolean)
 owner_session_id:Mapped[UUID|None]=uid(nullable=True,fk='sp_v3.parking_sessions.session_id');confirmed_at:Mapped[datetime|None]=ts(True);revision:Mapped[int]=mapped_column(BigInteger)
class GateCommand(Base):
 __tablename__='gate_commands'
 command_id:Mapped[UUID]=uid(True);gate_id:Mapped[str]=mapped_column(ForeignKey('sp_v3.gate_devices.gate_id'));session_id:Mapped[UUID]=uid(fk='sp_v3.parking_sessions.session_id')
 action:Mapped[str]=mapped_column(Text);state:Mapped[str]=mapped_column(Text);dispatch_state:Mapped[str]=mapped_column(Text);terminal_at:Mapped[datetime|None]=ts(True)
 run_id:Mapped[UUID]=uid();mode_epoch:Mapped[int]=mapped_column(BigInteger);boot_id:Mapped[UUID]=uid();connection_id:Mapped[UUID]=uid()
 request_hash:Mapped[str]=mapped_column(String(64));clear_event_id:Mapped[UUID|None]=uid(nullable=True)
 parent_open_command_id:Mapped[UUID|None]=uid(nullable=True,fk='sp_v3.gate_commands.command_id')
 created_at:Mapped[datetime]=ts();deadline_at:Mapped[datetime]=ts();ack_at:Mapped[datetime|None]=ts(True);error_code:Mapped[str|None]=mapped_column(Text,nullable=True)
Index('one_pending_per_gate',GateCommand.gate_id,unique=True,postgresql_where=GateCommand.state=='PENDING')
class DeviceEvent(Base):
 __tablename__='device_events'
 __table_args__=(UniqueConstraint('device_id','boot_id','seq'),)
 event_id:Mapped[UUID]=uid(True);device_id:Mapped[str]=mapped_column(ForeignKey('sp_v3.devices.device_id'));boot_id:Mapped[UUID]=uid();connection_id:Mapped[UUID]=uid()
 seq:Mapped[int|None]=mapped_column(BigInteger,nullable=True);topic:Mapped[str]=mapped_column(Text);payload_hash:Mapped[str]=mapped_column(String(64));received_at:Mapped[datetime]=ts();outcome:Mapped[str]=mapped_column(Text)
class SessionEvidence(Base):
 __tablename__='session_evidence'
 event_id:Mapped[UUID]=uid(True,fk='sp_v3.device_events.event_id');session_id:Mapped[UUID]=uid(fk='sp_v3.parking_sessions.session_id');command_id:Mapped[UUID]=uid(fk='sp_v3.gate_commands.command_id')
 gate_id:Mapped[str]=mapped_column(Text);kind:Mapped[str]=mapped_column(Text);run_id:Mapped[UUID]=uid();mode_epoch:Mapped[int]=mapped_column(BigInteger);received_at:Mapped[datetime]=ts()
class Alert(Base):
 __tablename__='alerts'
 alert_id:Mapped[UUID]=uid(True);code:Mapped[str]=mapped_column(Text);entity_id:Mapped[str]=mapped_column(Text);severity:Mapped[str]=mapped_column(Text);status:Mapped[str]=mapped_column(Text)
 occurrences:Mapped[int]=mapped_column(BigInteger);created_at:Mapped[datetime]=ts();last_seen_at:Mapped[datetime]=ts();resolved_at:Mapped[datetime|None]=ts(True);revision:Mapped[int]=mapped_column(BigInteger)
class AuditLog(Base):
 __tablename__='audit_logs'
 id:Mapped[int]=mapped_column(BigInteger,primary_key=True,autoincrement=True);actor_id:Mapped[UUID|None]=uid(nullable=True,fk='sp_v3.operator_users.user_id')
 action:Mapped[str]=mapped_column(Text);resource:Mapped[str]=mapped_column(Text);outcome:Mapped[str]=mapped_column(Text);correlation_id:Mapped[UUID]=uid();received_at:Mapped[datetime]=ts();details:Mapped[dict]=mapped_column(JSONB)
class IdempotencyRecord(Base):
 __tablename__='idempotency_records'
 actor_id:Mapped[UUID]=uid(True,fk='sp_v3.operator_users.user_id');operation:Mapped[str]=mapped_column(Text,primary_key=True);request_id:Mapped[UUID]=uid(True)
 request_hash:Mapped[str]=mapped_column(String(64));http_status:Mapped[int]=mapped_column(SmallInteger);response_json:Mapped[dict]=mapped_column(JSONB);created_at:Mapped[datetime]=ts()
class Outbox(Base):
 __tablename__='outbox'
 authorized_generation:Mapped[int|None]=mapped_column(BigInteger,nullable=True)
 publish_entered_at:Mapped[datetime|None]=ts(True)
 outbox_id:Mapped[UUID]=uid(True);command_id:Mapped[UUID]=uid(fk='sp_v3.gate_commands.command_id');payload:Mapped[dict]=mapped_column(JSONB)
 state:Mapped[str]=mapped_column(Text);run_id:Mapped[UUID]=uid();created_at:Mapped[datetime]=ts();attempted_at:Mapped[datetime|None]=ts(True)
class LegacyEvent(Base):
 __tablename__='legacy_events'
 source_sha256:Mapped[str]=mapped_column(String(64),primary_key=True);source_table:Mapped[str]=mapped_column(Text,primary_key=True);source_id:Mapped[str]=mapped_column(Text,primary_key=True)
 data:Mapped[dict]=mapped_column(JSONB);imported_at:Mapped[datetime]=ts()
class RateLimitBucket(Base):
 __tablename__='rate_limit_buckets'
 bucket_hash:Mapped[str]=mapped_column(String(64),primary_key=True);operation:Mapped[str]=mapped_column(Text,primary_key=True);window_start:Mapped[datetime]=mapped_column(DateTime(timezone=True),primary_key=True);attempts:Mapped[int]=mapped_column(Integer)
