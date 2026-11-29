"""Strict RC2 JSON/topic validation. No device packet can select runtime mode."""
import json
from .wire import Heartbeat,Offline,SlotEvent,GateAck,Passage,DeviceSnapshot,CommandPayload,ResyncRequest

PREFIX='smartparking/group21/v3'
DEVICE='esp32-01'
SLOTS=('P01','P02','P03','P04')
GATES=('ENTRY','EXIT')

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)

def object_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('DUPLICATE_JSON_KEY')
        result[key]=value
    return result

def decode(topic,payload,*,retained=False,qos=1,outbound=False):
    if retained or qos!=1 or not isinstance(payload,bytes) or len(payload)>16384:
        raise ValueError('INVALID_MQTT_ENVELOPE')
    value=json.loads(payload.decode('utf-8',errors='strict'),object_pairs_hook=object_pairs,
                     parse_constant=lambda _:(_ for _ in ()).throw(ValueError('NONFINITE_JSON')))
    base=PREFIX+'/devices/'+DEVICE
    models={base+'/heartbeat':Heartbeat,base+'/status':Offline,base+'/snapshot':DeviceSnapshot}
    models.update({base+'/slots/'+slot+'/state':SlotEvent for slot in SLOTS})
    models.update({PREFIX+'/gates/'+gate+'/'+kind:model for gate in GATES for kind,model in [('ack',GateAck),('passage',Passage)]})
    if outbound:
        models={base+'/resync_request':ResyncRequest,**{PREFIX+'/gates/'+gate+'/command':CommandPayload for gate in GATES}}
    if topic not in models:raise ValueError('TOPIC_PAYLOAD_MISMATCH')
    parsed=models[topic].model_validate(value).model_dump()
    if not outbound and 'slot_id' in parsed and '/slots/'+parsed['slot_id']+'/state' not in topic:
        raise ValueError('TOPIC_PAYLOAD_MISMATCH')
    if 'gate_id' in parsed and '/gates/'+parsed['gate_id']+'/' not in topic:
        raise ValueError('TOPIC_PAYLOAD_MISMATCH')
    return parsed
