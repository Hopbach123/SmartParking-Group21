"""Versioned extension; intentionally separate from the frozen RC2 parser."""
from typing import Literal
from pydantic import Field,model_validator
from .wire import Strict,Id
from .mqtt_wire import canonical,object_pairs
import json

PREFIX='smartparking/group21/v3/ext/qr-rfid/v1'
class ExtEvent(Strict):
 schema_version:Literal['qr-rfid-arrival/1']
 event_id:Id
 device_id:Literal['esp32-01']
 boot_id:Id
 connection_id:Id
 run_id:Id
 mode_epoch:int=Field(ge=1)
 seq:int=Field(ge=1,le=9007199254740991)
 kind:Literal['ARRIVAL_ON','ARRIVAL_REFRESH','ARRIVAL_OFF','RFID_READ','ENROLLMENT_ARMED']
 reader_id:Literal['rfid-entry','rfid-exit']
 arrival_id:Id|None
 generation:int=Field(ge=0)
 uid_digest:str|None=Field(default=None,pattern='^[0-9a-f]{64}$')
 challenge_id:Id|None=None
 @model_validator(mode='after')
 def shape(self):
  if self.kind=='RFID_READ':
   if self.uid_digest is None or ((self.arrival_id is None)==(self.challenge_id is None)):raise ValueError('read requires exactly one arrival or enrollment challenge')
  elif self.kind=='ENROLLMENT_ARMED':
   if self.challenge_id is None or self.arrival_id is not None or self.uid_digest is not None:raise ValueError('invalid enrollment acknowledgement')
  elif self.arrival_id is None or self.challenge_id or self.uid_digest:raise ValueError('invalid arrival shape')
  return self

def decode_event(topic,payload,retained=False,qos=1):
 if qos!=1 or retained or len(payload)>16384:raise ValueError('invalid extension envelope')
 value=ExtEvent.model_validate(json.loads(payload.decode('utf-8'),object_pairs_hook=object_pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('nonfinite'))))
 if topic!=PREFIX+'/readers/'+value.reader_id+'/events':raise ValueError('extension topic/reader mismatch')
 return value.model_dump()
