"""Offline validation of P01 draft artifacts; no application, socket or DB imports."""
import unittest,json,copy,inspect,re,hashlib
from pathlib import Path
from pydantic import BaseModel,ValidationError
import contract_models_draft as m
W=Path(__file__).parent;O=W
U='11111111-1111-4111-8111-111111111111';V='22222222-2222-4222-8222-222222222222';T='2026-11-06T00:00:00Z'
def idn(n):return f'{n:08x}-1111-4111-8111-111111111111'
wire=dict(schema_version='3.0',event_id=U,device_id='esp32-01',boot_id=V,connection_id=idn(3),seq=1)
scope=dict(wire,run_id=idn(4),mode_epoch=1)
slots=[dict(slot_id=s,occupancy='EMPTY',trusted=True,reserved_by=None,received_at=T) for s in ('P01','P02','P03','P04')]
gates=[dict(gate_id=g,state='CLOSED',trusted=True,confirmed=True,pending_command_id=None,owner_session_id=None) for g in ('ENTRY','EXIT')]
snapshot=dict(schema_version='3.0',source='LIVE',stream_id=U,revision=1,generated_at=T,slots=slots,gates=gates,connection=dict(mqtt='CONNECTED',device='ONLINE',synchronized=True,run_id=idn(4),mode_epoch=1),sessions=[],alerts=[],occupied=0,empty=4,unknown=0,available=4,full=False,capacity_exhausted=False,open_alert_count=0)
examples={
 'CardCreate':dict(request_id=U,label='CARD-A mock',card_token='A'*43),
 'CardIssued':dict(request_id=U,card_id=V,label='CARD-A mock',status='ACTIVE'),
 'ScanRequest':dict(request_id=U,plate='51A-123.45',card_token='A'*43),
 'ScanAccepted':dict(schema_version='3.0',request_id=U,decision='ACCEPTED',session_id=V,assigned_slot='P01',gate_id='ENTRY',command_id=idn(8),session_state='ENTRY_PENDING',command_state='PENDING',stream_id=idn(4),revision=1),
 'ErrorResult':dict(schema_version='3.0',error=dict(code='CARD_DENIED',message='Credential denied',correlation_id=U,request_id=V,retryable=False)),
 'Heartbeat':dict(wire,status='online',uptime_ms=1000),
 'SlotEvent':dict(scope,slot_id='P01',occupied=True,session_id=V,command_id=idn(8)),
 'GateAck':dict(scope,gate_id='ENTRY',session_id=V,command_id=idn(8),status='OPENED',error_code=None),
 'Passage':dict(scope,gate_id='ENTRY',session_id=V,command_id=idn(8),status='ENTERED'),
 'DeviceSnapshot':dict(scope,resync_id=idn(6),slots=[dict(slot_id=s,occupied=False) for s in ('P01','P02','P03','P04')],gates=[dict(gate_id=g,status='CLOSED',passage='CLEAR',active_command_id=None) for g in ('ENTRY','EXIT')]),
 'Offline':{k:v for k,v in dict(wire,status='offline').items() if k!='seq'},
 'ResyncRequest':dict(schema_version='3.0',resync_id=idn(6),device_id='esp32-01',target_boot_id=V,target_connection_id=idn(3),run_id=idn(4),mode_epoch=1,issued_at=T),
 'CommandPayload':dict(schema_version='3.0',event_id=U,command_id=idn(8),gate_id='ENTRY',action='OPEN',session_id=V,slot_id='P01',device_id='esp32-01',target_boot_id=V,target_connection_id=idn(3),run_id=idn(4),mode_epoch=1,issued_at=T,expires_at='2026-11-06T00:00:05Z',clear_event_id=None),
 'Snapshot':snapshot,
 'WSMessage':dict(type='parking.snapshot',schema_version='3.0',stream_id=U,revision=1,data=snapshot)
}
all_models={n:c for n,c in vars(m).items() if inspect.isclass(c) and issubclass(c,BaseModel) and c.__module__==m.__name__ and n not in ('Strict','Wire','ScopedWire')}
schemas={}
for name,cls in all_models.items():
 s=cls.model_json_schema(ref_template='#/components/schemas/{model}')
 schemas.update(s.pop('$defs',{}));schemas[name]=s
paths={}
route_specs=[
 ('post','/api/v3/auth/login','LoginRequest','LoginResult',200),('post','/api/v3/auth/logout',None,None,204),
 ('post','/api/v3/auth/ws-ticket',None,'Ticket',200),('get','/api/v3/auth/me',None,'AuthMe',200),
 ('post','/api/v3/entry/scan','ScanRequest','ScanAccepted',202),('post','/api/v3/exit/scan','ScanRequest','ScanAccepted',202),
 ('get','/api/v3/parking/snapshot',None,'Snapshot',200),('get','/api/v3/sessions',None,'SessionPage',200),
 ('get','/api/v3/sessions/{session_id}',None,'SessionView',200),
 ('get','/api/v3/gates/{gate_id}/commands/{command_id}',None,'CommandView',200),
 ('get','/api/v3/alerts',None,'AlertPage',200),('post','/api/v3/alerts/{alert_id}/acknowledge','AlertAction','AlertView',200),
 ('post','/api/v3/alerts/{alert_id}/resolve','AlertAction','AlertView',200),
 ('post','/api/v3/admin/cards','CardCreate','CardIssued',201),('get','/api/v3/admin/cards/{card_id}',None,'CardState',200),('patch','/api/v3/admin/cards/{card_id}','CardUpdate','CardState',200),
 ('get','/api/v3/audit',None,'AuditPage',200),('post','/api/v3/simulator/events','SimulatorRequest','SimulatorAccepted',202),
 ('get','/health',None,'Liveness',200),('get','/api/v3/ready',None,'Readiness',200)
]
for method,path,request,response,status in route_specs:
 item={'operationId':method+'_'+re.sub('[^a-zA-Z0-9]','_',path),'security':[] if path in ('/health','/api/v3/auth/login') else [{'bearerAuth':[]}],
 'responses':{str(status):{'description':'Design-only success; endpoint not implemented'}},'x-status':'P01 REVIEW DRAFT'}
 if response:item['responses'][str(status)]['content']={'application/json':{'schema':{'$ref':'#/components/schemas/'+response}}}
 if request:item['requestBody']={'required':True,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/'+request}}}}
 params=[]
 for name in re.findall(r'{(\w+)}',path):params.append({'in':'path','name':name,'required':True,'schema':{'type':'string','enum':['ENTRY','EXIT']} if name=='gate_id' else {'type':'string','format':'uuid'}})
 if path in ('/api/v3/sessions','/api/v3/alerts','/api/v3/audit'):
  params += [{'in':'query','name':'limit','schema':{'type':'integer','minimum':1,'maximum':100,'default':50}},{'in':'query','name':'cursor','schema':{'type':'string'}}]
 if path=='/api/v3/sessions':params.append({'in':'query','name':'state','schema':{'type':'string','enum':['CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY','COMPLETED','CANCELLED']}})
 if path=='/api/v3/alerts':params.append({'in':'query','name':'status','schema':{'type':'string','enum':['OPEN','ACKNOWLEDGED','RESOLVED']}})
 if path=='/api/v3/audit':params.append({'in':'query','name':'correlation_id','schema':{'type':'string','format':'uuid'}})
 if params:item['parameters']=params
 for code in (401,403,404,409,422,429,503):item['responses'][str(code)]={'description':'See API_MQTT_WS_SPEC.md for applicability','content':{'application/json':{'schema':{'$ref':'#/components/schemas/ErrorResult'}}}}
 paths.setdefault(path,{})[method]=item
openapi={'openapi':'3.1.0','info':{'title':'SmartParking v3 P01 design draft','version':'3.0-RC2','description':'Generated from offline draft Pydantic models. Not application OpenAPI or runtime evidence. Generic endpoint responses remain defined in API_MQTT_WS_SPEC.md.'},'paths':paths,'components':{'schemas':schemas,'securitySchemes':{'bearerAuth':{'type':'http','scheme':'bearer'}}}}
for policy in json.loads((O/'rbac-rules.json').read_text(encoding='utf-8')):
    operation=paths[policy['path']][policy['method'].lower()]
    operation['x-roles']=policy['roles']
    operation['x-runtime-mode']=policy['mode']
    operation['x-simulation-role-live-forbidden']=True
(O/'openapi-v3-draft.json').write_text(json.dumps(openapi,ensure_ascii=False,indent=2),encoding='utf-8')
(O/'mqtt-schemas.json').write_text(json.dumps({name:all_models[name].model_json_schema() for name in ['Heartbeat','SlotEvent','GateAck','Passage','DeviceSnapshot','Offline','ResyncRequest','CommandPayload']},indent=2),encoding='utf-8')
(O/'examples.json').write_text(json.dumps({'evidence':'SYNTHETIC DESIGN FIXTURES ONLY, NOT RUNTIME','examples':examples},indent=2),encoding='utf-8')
def topic_matches(topic,p):
 prefix='smartparking/group21/v3/'
 if not topic.startswith(prefix):return False
 t=topic[len(prefix):].split('/')
 if t[:1]==['gates']:return len(t)==3 and p.get('gate_id')==t[1] and t[1] in ('ENTRY','EXIT') and t[2] in ('ack','passage','command')
 if len(t)==5 and t[0]=='devices' and t[2]=='slots':return p.get('device_id')==t[1] and p.get('slot_id')==t[3] and t[4]=='state'
 return False

class ContractTests(unittest.TestCase):
 def invalid(self,name,body):
  with self.assertRaises(ValidationError):getattr(m,name).model_validate(body)
 def test_all_fixture_schemas(self):
  for n,b in examples.items():
   with self.subTest(n=n):getattr(m,n).model_validate(b)
 def test_slot_occupied_is_strict_boolean(self):
  for v in ('true',1,None):self.invalid('SlotEvent',dict(examples['SlotEvent'],occupied=v))
 def test_unknown_extra_field_rejected(self):self.invalid('ScanRequest',dict(examples['ScanRequest'],admin_override=True))
 def test_invalid_plate_normalization(self):
  for v in ('AAAA----------------','51Á12345','!51A12'):
   self.invalid('ScanRequest',dict(examples['ScanRequest'],plate=v))
 def test_opaque_token_shape(self):self.invalid('ScanRequest',dict(examples['ScanRequest'],card_token='CARD-A'))
 def test_timestamp_calendar_and_zone(self):
  for v in ('2026-11-06T01:00:00','2026-02-30T01:00:00Z'):
   self.invalid('ResyncRequest',dict(examples['ResyncRequest'],issued_at=v))
 def test_invalid_sequence(self):
  for v in (0,-1,'1',2**53):self.invalid('Heartbeat',dict(examples['Heartbeat'],seq=v))
 def test_offline_lwt_does_not_accept_seq(self):self.invalid('Offline',dict(examples['Offline'],seq=1))
 def test_snapshot4_exact_ids(self):
  b=copy.deepcopy(examples['DeviceSnapshot']);b['slots'][3]['slot_id']='P01';self.invalid('DeviceSnapshot',b)
 def test_snapshot_requires_two_gates(self):
  b=copy.deepcopy(examples['DeviceSnapshot']);b['gates'].pop();self.invalid('DeviceSnapshot',b)
 def test_partial_sensor_context_rejected(self):self.invalid('SlotEvent',dict(examples['SlotEvent'],command_id=None))
 def test_gate_ack_error_consistency(self):self.invalid('GateAck',dict(examples['GateAck'],status='ERROR',error_code=None))
 def test_topic_payload_mismatch(self):
  self.assertTrue(topic_matches('smartparking/group21/v3/gates/ENTRY/ack',examples['GateAck']))
  self.assertFalse(topic_matches('smartparking/group21/v3/gates/EXIT/ack',examples['GateAck']))
  self.assertFalse(topic_matches('smartparking/group21/v3/devices/esp32-01/slots/P02/state',examples['SlotEvent']))
 def test_close_requires_clear_evidence(self):self.invalid('CommandPayload',dict(examples['CommandPayload'],action='CLOSE'))
 def test_command_expiry(self):self.invalid('CommandPayload',dict(examples['CommandPayload'],expires_at=T))
 def test_fractional_expiry_is_chronological(self):
  m.CommandPayload.model_validate(dict(examples['CommandPayload'],issued_at='2026-11-06T00:00:05Z',expires_at='2026-11-06T00:00:05.100Z'))
 def test_ws_revision_and_stream(self):self.invalid('WSMessage',dict(examples['WSMessage'],revision=2))
 def test_snapshot_unknown_not_free(self):
  b=copy.deepcopy(snapshot);b['slots'][0].update(occupancy='UNKNOWN',trusted=False);self.invalid('Snapshot',b)
  b.update(empty=3,unknown=1,available=3);m.Snapshot.model_validate(b)
 def test_snapshot_reserved_not_available(self):
  b=copy.deepcopy(snapshot);b['slots'][0]['reserved_by']=V;self.invalid('Snapshot',b)
  b['available']=3;m.Snapshot.model_validate(b)
 def test_openapi_refs_resolve(self):
  def walk(v):
   if isinstance(v,dict):
    if '$ref'in v:self.assertIn(v['$ref'].split('/')[-1],schemas)
    for i in v.values():walk(i)
   elif isinstance(v,list):
    for i in v:walk(i)
  walk(openapi)
 def test_no_v1_path_mutation(self):self.assertNotIn('/ws/parking',paths);self.assertNotIn('/api/parking/gate',paths)
 def test_source_unchanged(self):
  root=Path(r'F:\HocTap\Nam4\IOT\Project_IOT\SmartParking-Group21')
  for p,h in json.loads((O/'source-hashes.json').read_text()).items():self.assertEqual(hashlib.sha256((root/p).read_bytes()).hexdigest(),h,p)

if __name__=='__main__':unittest.main(verbosity=2)
