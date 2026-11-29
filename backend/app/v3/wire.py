"""P01 design artifacts only. Not imported or registered by the application."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, AfterValidator
from datetime import datetime
import re
import base64

Id=Annotated[str,Field(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')]
def valid_utc(value):
    datetime.fromisoformat(value.replace('Z','+00:00'))
    return value
UTC=Annotated[str,Field(pattern=r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$'),AfterValidator(valid_utc)]
Slot=Literal['P01','P02','P03','P04'];Gate=Literal['ENTRY','EXIT']
Occupancy=Literal['EMPTY','OCCUPIED','UNKNOWN']
Pose=Literal['CLOSED','OPENING','OPEN','CLOSING','UNKNOWN','ERROR']
Role=Literal['OPERATOR','ADMIN','SIMULATION']
def canonical_plate(value):
    if not isinstance(value,str) or not 5<=len(value)<=20 or not re.fullmatch(r'[A-Za-z0-9 .-]+',value):
        raise ValueError('invalid plate')
    result=re.sub('[ .-]','',value.upper())
    if not re.fullmatch('[A-Z0-9]{5,12}',result):raise ValueError('invalid normalized plate')
    return result
def canonical_card_token(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_-]{43}',value):raise ValueError('invalid card token')
    decoded=base64.urlsafe_b64decode(value+'=')
    if len(decoded)!=32 or base64.urlsafe_b64encode(decoded).decode().rstrip('=')!=value:raise ValueError('noncanonical card token')
    return value
CardToken=Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]{43}$'),AfterValidator(canonical_card_token)]
NON_TERMINAL=('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY')

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,hide_input_in_errors=True)
class ScanRequest(Strict):
    request_id:Id
    plate:Annotated[str,Field(min_length=5,max_length=20,pattern=r'^[A-Za-z0-9 .-]+$')]
    card_token:CardToken
    @model_validator(mode='after')
    def valid_plate(self):
        canonical_plate(self.plate)
        return self
class LoginRequest(Strict):
    username:Annotated[str,Field(min_length=3,max_length=64,pattern=r'^[A-Za-z0-9_.-]+$')]
    password:Annotated[str,Field(min_length=12,max_length=128)]
class LoginResult(Strict):
    access_token:str
    token_type:Literal['Bearer']
    expires_at:UTC
    role:Role
class ErrorDetail(Strict):
    code:str
    message:str
    correlation_id:Id
    request_id:Id|None
    retryable:bool
class ErrorResult(Strict):
    schema_version:Literal['3.0']
    error:ErrorDetail
class ScanAccepted(Strict):
    schema_version:Literal['3.0']
    request_id:Id
    decision:Literal['ACCEPTED']
    session_id:Id
    assigned_slot:Slot
    gate_id:Gate
    command_id:Id
    session_state:Literal['ENTRY_PENDING','EXIT_PENDING']
    command_state:Literal['PENDING']
    stream_id:Id
    revision:Annotated[int,Field(ge=0)]
class Ticket(Strict):
    ticket:str
    expires_at:UTC
class AuthMe(Strict):
    user_id:Id
    username:str
    role:Role
    expires_at:UTC
class CardCreate(Strict):
    request_id:Id
    label:Annotated[str,Field(min_length=1,max_length=80)]
    card_token:CardToken
    @model_validator(mode='after')
    def canonical_label(self):
        if any(ord(c)<32 or ord(c)==127 for c in self.label):raise ValueError('label contains control characters')
        self.label=self.label.strip(' ')
        if not self.label:raise ValueError('empty label')
        return self
class CardIssued(Strict):
    request_id:Id
    card_id:Id
    label:str
    status:Literal['ACTIVE']
class CardUpdate(Strict):
    request_id:Id
    expected_revision:Annotated[int,Field(ge=0)]
    status:Literal['ACTIVE','BLOCKED']
    reason:Annotated[str,Field(min_length=10,max_length=500)]
class CardState(Strict):
    card_id:Id
    status:Literal['ACTIVE','BLOCKED']
    revision:Annotated[int,Field(ge=0)]
class AlertAction(Strict):
    request_id:Id
    expected_revision:Annotated[int,Field(ge=0)]
    reason:Annotated[str,Field(min_length=10,max_length=500)]
class SlotView(Strict):
    slot_id:Slot
    occupancy:Occupancy
    trusted:bool
    reserved_by:Id|None
    received_at:UTC|None
class GateView(Strict):
    gate_id:Gate
    state:Pose
    trusted:bool
    confirmed:bool
    pending_command_id:Id|None
    owner_session_id:Id|None
class Connection(Strict):
    mqtt:Literal['CONNECTED','DISCONNECTED']
    device:Literal['UNKNOWN','SYNCING','ONLINE','OFFLINE','DESYNCED']
    synchronized:bool
    run_id:Id
    mode_epoch:Annotated[int,Field(ge=0)]
class SessionView(Strict):
    session_id:Id
    plate:str
    card_id:Id
    slot_id:Slot
    state:Literal['CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY','COMPLETED','CANCELLED']
    recovery_from_state:str|None
    created_at:UTC
    entry_at:UTC|None
    exit_at:UTC|None
    revision:Annotated[int,Field(ge=0)]
class AlertView(Strict):
    alert_id:Id
    code:str
    severity:Literal['INFO','WARNING','CRITICAL']
    status:Literal['OPEN','ACKNOWLEDGED','RESOLVED']
    entity_id:str
    occurrences:Annotated[int,Field(ge=1)]
    revision:Annotated[int,Field(ge=0)]
class AuditView(Strict):
    id:Annotated[int,Field(ge=1)]
    actor_id:Id|None
    action:str
    resource:str
    outcome:str
    correlation_id:Id
    received_at:UTC
    details:dict[str,str]
class SessionPage(Strict):
    items:list[SessionView]
    next_cursor:str|None
class AlertPage(Strict):
    items:list[AlertView]
    next_cursor:str|None
class AuditPage(Strict):
    items:list[AuditView]
    next_cursor:str|None
class Liveness(Strict):
    status:Literal['ok']
class Readiness(Strict):
    ready:bool
    checks:dict[str,bool]
class SimulatorRequest(Strict):
    request_id:Id
    topic:Annotated[str,Field(min_length=1,max_length=200)]
    payload:dict
class SimulatorAccepted(Strict):
    accepted:Literal[True]
class CommandView(Strict):
    command_id:Id
    session_id:Id
    gate_id:Gate
    action:Literal['OPEN','CLOSE']
    state:Literal['PENDING','CONFIRMED','ERROR','TIMEOUT']
    dispatch_state:Literal['READY','ATTEMPTED','ACKED','SUPPRESSED','AMBIGUOUS']
    deadline_at:UTC
    ack_at:UTC|None
    error_code:str|None
class Snapshot(Strict):
    schema_version:Literal['3.0']
    source:Literal['LIVE','SIMULATION']
    stream_id:Id
    revision:Annotated[int,Field(ge=0,le=9007199254740991)]
    generated_at:UTC
    slots:list[SlotView]
    gates:list[GateView]
    connection:Connection
    sessions:list[SessionView]
    alerts:list[AlertView]
    occupied:Annotated[int,Field(ge=0,le=4)]
    empty:Annotated[int,Field(ge=0,le=4)]
    unknown:Annotated[int,Field(ge=0,le=4)]
    available:Annotated[int,Field(ge=0,le=4)]
    full:bool
    capacity_exhausted:bool
    open_alert_count:Annotated[int,Field(ge=0)]
    @model_validator(mode='after')
    def invariant(self):
        if len(self.slots)!=4 or {s.slot_id for s in self.slots}!={'P01','P02','P03','P04'}:raise ValueError('exactly four distinct slots')
        if len(self.gates)!=2 or {g.gate_id for g in self.gates}!={'ENTRY','EXIT'}:raise ValueError('exactly two gates')
        if any(not s.trusted and s.occupancy!='UNKNOWN' for s in self.slots):raise ValueError('untrusted slot must be UNKNOWN')
        counts=[sum(s.occupancy==v for s in self.slots) for v in ('OCCUPIED','EMPTY','UNKNOWN')]
        available=sum(s.trusted and s.occupancy=='EMPTY' and s.reserved_by is None for s in self.slots)
        if counts!=[self.occupied,self.empty,self.unknown] or self.available!=available:raise ValueError('invalid KPI')
        if self.full!=(self.occupied==4) or self.capacity_exhausted!=(self.available==0):raise ValueError('invalid capacity flags')
        return self
class Wire(Strict):
    schema_version:Literal['3.0']
    event_id:Id
    device_id:Literal['esp32-01']
    boot_id:Id
    connection_id:Id
    seq:Annotated[int,Field(ge=1,le=9007199254740991)]
class ScopedWire(Wire):
    run_id:Id
    mode_epoch:Annotated[int,Field(ge=1)]
class Heartbeat(Wire):
    status:Literal['online']
    uptime_ms:Annotated[int,Field(ge=0,le=4294967295)]
class SlotEvent(ScopedWire):
    slot_id:Slot
    occupied:bool
    session_id:Id|None
    command_id:Id|None
    @model_validator(mode='after')
    def context_pair(self):
        if (self.session_id is None)!=(self.command_id is None):raise ValueError('partial session context')
        return self
class GateAck(ScopedWire):
    gate_id:Gate
    session_id:Id
    command_id:Id
    status:Literal['OPENED','CLOSED','ERROR']
    error_code:str|None
    @model_validator(mode='after')
    def error_consistent(self):
        if (self.status=='ERROR')!=(self.error_code is not None):raise ValueError('ACK error code mismatch')
        return self
class Passage(ScopedWire):
    gate_id:Gate
    session_id:Id
    command_id:Id
    status:Literal['ENTERED','CLEARED']
class SensorReading(Strict):
    slot_id:Slot
    occupied:bool
class GateReading(Strict):
    gate_id:Gate
    status:Literal['OPEN','CLOSED','UNKNOWN']
    passage:Literal['CLEAR','ENTERED','UNKNOWN']
    active_command_id:Id|None
class DeviceSnapshot(ScopedWire):
    resync_id:Id
    slots:list[SensorReading]
    gates:list[GateReading]
    @model_validator(mode='after')
    def complete(self):
        if len(self.slots)!=4 or {s.slot_id for s in self.slots}!={'P01','P02','P03','P04'}:raise ValueError('incomplete baseline')
        if len(self.gates)!=2 or {g.gate_id for g in self.gates}!={'ENTRY','EXIT'}:raise ValueError('incomplete gate observation')
        return self
class Offline(Strict):
    schema_version:Literal['3.0']
    event_id:Id
    device_id:Literal['esp32-01']
    boot_id:Id
    connection_id:Id
    status:Literal['offline']
class ResyncRequest(Strict):
    schema_version:Literal['3.0']
    resync_id:Id
    device_id:Literal['esp32-01']
    target_boot_id:Id
    target_connection_id:Id
    run_id:Id
    mode_epoch:Annotated[int,Field(ge=1)]
    issued_at:UTC
class CommandPayload(Strict):
    schema_version:Literal['3.0']
    event_id:Id
    command_id:Id
    gate_id:Gate
    action:Literal['OPEN','CLOSE']
    session_id:Id
    slot_id:Slot
    device_id:Literal['esp32-01']
    target_boot_id:Id
    target_connection_id:Id
    run_id:Id
    mode_epoch:Annotated[int,Field(ge=1)]
    issued_at:UTC
    expires_at:UTC
    clear_event_id:Id|None
    @model_validator(mode='after')
    def close_evidence(self):
        if (self.action=='CLOSE')!=(self.clear_event_id is not None):raise ValueError('CLOSE needs clear; OPEN has no clear')
        if datetime.fromisoformat(self.expires_at.replace('Z','+00:00'))<=datetime.fromisoformat(self.issued_at.replace('Z','+00:00')):raise ValueError('expired intent')
        return self
class WSMessage(Strict):
    type:Literal['parking.snapshot']
    schema_version:Literal['3.0']
    stream_id:Id
    revision:Annotated[int,Field(ge=0)]
    data:Snapshot
    @model_validator(mode='after')
    def match(self):
        if (self.stream_id,self.revision)!=(self.data.stream_id,self.data.revision):raise ValueError('envelope mismatch')
        return self


class RecoveryReview(Strict):
    """Read-only operator evidence view; not an action or API endpoint."""
    session_id:Id
    state:Literal['RECOVERY']
    held_slot:Slot
    missing_evidence:list[str]
    automated_resolution_available:Literal[False]
