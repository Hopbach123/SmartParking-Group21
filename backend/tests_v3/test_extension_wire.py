import json
from uuid import uuid4
import pytest
from app.v3.extension_wire import decode_event,PREFIX
from app.v3.extension import ExtensionPolicy

def fixture():
 return dict(schema_version='qr-rfid-arrival/1',event_id=str(uuid4()),device_id='esp32-01',boot_id=str(uuid4()),connection_id=str(uuid4()),run_id=str(uuid4()),mode_epoch=1,seq=1,kind='ARRIVAL_ON',reader_id='rfid-entry',arrival_id=str(uuid4()),generation=1,uid_digest=None,challenge_id=None)
def test_strict_reader_topic_and_qos():
 value=fixture();topic=PREFIX+'/readers/rfid-entry/events';raw=json.dumps(value).encode()
 assert decode_event(topic,raw)['kind']=='ARRIVAL_ON'
 for target,qos,retain in [(topic,0,False),(topic,1,True),(topic.replace('entry','exit'),1,False)]:
  with pytest.raises(ValueError):decode_event(target,raw,retain,qos)
def test_read_requires_one_current_arrival_or_enrollment_challenge():
 value=fixture();value.update(kind='RFID_READ',uid_digest='a'*64)
 assert decode_event(PREFIX+'/readers/rfid-entry/events',json.dumps(value).encode())
 value['challenge_id']=str(uuid4())
 with pytest.raises(ValueError):decode_event(PREFIX+'/readers/rfid-entry/events',json.dumps(value).encode())
 value['arrival_id']=None
 assert decode_event(PREFIX+'/readers/rfid-entry/events',json.dumps(value).encode())
def test_policy_rejects_invalid_thresholds():
 with pytest.raises(ValueError):ExtensionPolicy(claim_ttl=0)
 with pytest.raises(ValueError):ExtensionPolicy(departure_warning=600,departure_review=120)

def test_enrollment_armed_requires_challenge_without_card_or_arrival():
 value=fixture()
 value.update(kind='ENROLLMENT_ARMED',arrival_id=None,challenge_id=str(uuid4()))
 topic=PREFIX+'/readers/rfid-entry/events'
 assert decode_event(topic,json.dumps(value).encode())['kind']=='ENROLLMENT_ARMED'
 for invalid in ({'challenge_id':None},{'arrival_id':str(uuid4())},{'uid_digest':'a'*64}):
  with pytest.raises(ValueError):decode_event(topic,json.dumps(value|invalid).encode())
