"""Owner-approved recovery extension. RC2 messages and sequencing stay unchanged."""
import json
from typing import Literal
from pydantic import Field
from .wire import Strict, Id
from .mqtt_wire import object_pairs

PREFIX = 'smartparking/group21/v3/ext/gate-recovery/v1'
EXIT_PREFIX = 'smartparking/group21/v3/ext/gate-recovery/v2'

def prefix_for(schema):
    return EXIT_PREFIX if schema=='gate-recovery/2' else PREFIX


class RecoveryEvent(Strict):
    schema_version: Literal['gate-recovery/1', 'gate-recovery/2']
    event_id: Id
    device_id: Literal['esp32-01']
    boot_id: Id
    connection_id: Id
    run_id: Id
    mode_epoch: int = Field(ge=1)
    recovery_id: Id
    challenge_id: Id
    session_id: Id
    gate_id: Literal['ENTRY', 'EXIT']
    kind: Literal['OBSERVATION', 'ACK']
    command_id: Id
    presence: Literal['CLEAR', 'ACTIVE', 'UNKNOWN']
    safety: Literal['CLEAR', 'BLOCKED', 'UNKNOWN']
    status: Literal['READY', 'REJECTED', 'CLOSED', 'ERROR']


def decode_event(topic, payload, retained=False, qos=1):
    if retained or qos != 1 or len(payload) > 4096:
        raise ValueError('Invalid recovery envelope')
    value = RecoveryEvent.model_validate(json.loads(
        payload.decode('utf8'), object_pairs_hook=object_pairs,
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite')))).model_dump()
    suffix = 'observation' if value['kind'] == 'OBSERVATION' else 'ack'
    if value['schema_version']=='gate-recovery/2' and value['gate_id']!='EXIT':
        raise ValueError('EXIT recovery gate mismatch')
    if topic != prefix_for(value['schema_version'])+'/gates/'+value['gate_id']+'/'+suffix:
        raise ValueError('Recovery topic mismatch')
    if value['status'] not in (('READY', 'REJECTED') if suffix == 'observation' else ('CLOSED', 'ERROR')):
        raise ValueError('Recovery action mismatch')
    return value
