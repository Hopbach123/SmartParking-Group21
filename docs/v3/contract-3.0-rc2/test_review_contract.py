"""RC2 OFFLINE DESIGN MODELS ONLY. Not app/PG/MQTT/firmware evidence."""
import unittest,hashlib,json,threading,copy,re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from pydantic import ValidationError
import contract_models_draft as m
O=Path(__file__).parent
RULES=json.loads((O/'contract-rules.json').read_text())
RBAC=json.loads((O/'rbac-rules.json').read_text())

class RegistrationModel:
    def __init__(self):self.lock=threading.Lock();self.records={};self.cards={}
    def create(self,actor,payload):
        b=m.CardCreate.model_validate(payload)
        digest=hashlib.sha256(b.card_token.encode()).hexdigest()
        fingerprint=(b.label,digest);key=(actor,'cards.create',b.request_id)
        with self.lock:
            if key in self.records:
                old,result=self.records[key]
                return copy.deepcopy(result) if old==fingerprint else (409,{'code':'IDEMPOTENCY_CONFLICT'})
            if digest in self.cards:return 409,{'code':'CARD_TOKEN_REGISTERED'}
            card_id=f'{len(self.cards)+1:08x}-1111-4111-8111-111111111111'
            self.cards[digest]={'card_id':card_id,'status':'ACTIVE'}
            result=(201,dict(request_id=b.request_id,card_id=card_id,label=b.label,status='ACTIVE'))
            self.records[key]=(fingerprint,result)
            return copy.deepcopy(result)

class ReservationModel:
    def __init__(self):self.lock=threading.Lock();self.sessions=[]
    def reserve(self,card,plate,slot='P01'):
        normalized=m.canonical_plate(plate)
        with self.lock:
            active=[s for s in self.sessions if s['state'] in m.NON_TERMINAL]
            if any(s['slot']==slot or s['card']==card or s['plate']==normalized for s in active):return False
            self.sessions.append(dict(slot=slot,card=card,plate=normalized,state='ENTRY_PENDING'));return True

class SequenceModel:
    def __init__(self):self.last=10;self.maximum=10;self.state='ONLINE';self.seen={10:'h10'};self.epoch=1;self.transitions=[]
    def event(self,seq,digest):
        self.maximum=max(self.maximum,seq)
        if seq in self.seen:
            if self.seen[seq]==digest:return 'DUPLICATE'
            self.state='SYNCING';return 'CONFLICT'
        self.seen[seq]=digest
        if self.state!='ONLINE':return 'OBSERVED_ONLY'
        if seq>self.last+1:self.state='SYNCING';self.epoch+=1;return 'GAP'
        if seq<=self.last:return 'STALE'
        self.last=seq;self.transitions.append(seq);return 'APPLIED'
    def snapshot(self,seq,epoch,complete=True):
        previous=self.maximum;self.maximum=max(self.maximum,seq)
        if self.state!='SYNCING' or epoch!=self.epoch or not complete or seq<=previous:return False
        self.last=seq;self.state='ONLINE';return True

def aggregate(direction,evidence,recovery=False):
    required=set(RULES['entry_evidence' if direction=='ENTRY' else 'exit_evidence'])
    if recovery:return 'RECOVERY'
    return ('ACTIVE' if direction=='ENTRY' else 'COMPLETED') if required<=set(evidence) else direction+'_PENDING'

def restart_model(stage):
    if stage=='C0':return dict(command=None,dispatch=None,session=None,publish=0)
    if stage=='C6':return dict(command='CONFIRMED',dispatch='ACKED',session='COMPLETED',publish=0)
    if stage=='C5':return dict(command='CONFIRMED',dispatch='ACKED',session='RECOVERY',publish=0)
    return dict(command='TIMEOUT',dispatch='SUPPRESSED' if stage=='C1' else 'AMBIGUOUS',session='RECOVERY',publish=0)

def allowed(method,path,role,mode='SIMULATION',env='test'):
    policy=next((p for p in RBAC if (p['method'],p['path'])==(method,path)),None)
    if policy is None or role not in policy['roles']:return False
    if role=='SIMULATION' and mode!='SIMULATION' and path!='/health':return False
    if policy['mode']=='SIMULATION_TEST_ONLY' and (mode!='SIMULATION' or env!='test'):return False
    return True

class ReviewTests(unittest.TestCase):
    def payload(self):return dict(request_id='11111111-1111-4111-8111-111111111111',label=' CARD A ',card_token='A'*43)
    def test_R01_same_payload_receipt_replay(self):
        store=RegistrationModel();p=self.payload();response=store.create('admin',p)
        self.assertEqual(response,store.create('admin',p));self.assertEqual(len(store.cards),1)
        m.CardIssued.model_validate(response[1])
    def test_R01_changed_payload_conflict(self):
        store=RegistrationModel();p=self.payload();store.create('admin',p)
        self.assertEqual(store.create('admin',dict(p,label='CARD B'))[0],409)
        self.assertEqual(store.create('admin',dict(p,card_token='B'*42+'A'))[0],409)
    def test_R01_lost_response_retry_one_card(self):
        store=RegistrationModel();p=self.payload();lost=store.create('admin',p);received=store.create('admin',p)
        self.assertEqual(lost,received);self.assertEqual(received[0],201);self.assertEqual(len(store.cards),1)
    def test_R01_no_token_in_receipt_or_persistent_model(self):
        store=RegistrationModel();p=self.payload();result=store.create('admin',p)
        self.assertNotIn(p['card_token'],json.dumps([result,store.cards,repr(store.records)]))
        self.assertNotIn('card_token',m.CardIssued.model_fields)
    def test_R01_concurrent_retries_same_registration(self):
        store=RegistrationModel();p=self.payload()
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(lambda _:store.create('admin',p),range(20)))
        self.assertTrue(all(r==results[0] for r in results));self.assertEqual(len(store.cards),1)
    def test_R01_new_id_same_token_conflict(self):
        store=RegistrationModel();p=self.payload();store.create('admin',p)
        self.assertEqual(store.create('admin',dict(p,request_id='22222222-2222-4222-8222-222222222222')),(409,{'code':'CARD_TOKEN_REGISTERED'}))
    def test_R01_label_and_secret_validation(self):
        for label in ('   ','CARD\nA'):
            with self.assertRaises(ValidationError):m.CardCreate.model_validate(dict(self.payload(),label=label))
        with self.assertRaises(ValidationError) as error:m.CardCreate.model_validate(dict(self.payload(),card_token='secret-invalid'))
        self.assertNotIn('secret-invalid',str(error.exception))
    def test_R02_missing_each_entry_evidence_never_active(self):
        for e in RULES['entry_evidence']:self.assertEqual(aggregate('ENTRY',set(RULES['entry_evidence'])-{e}),'ENTRY_PENDING')
    def test_R02_missing_each_exit_evidence_never_release(self):
        for e in RULES['exit_evidence']:self.assertEqual(aggregate('EXIT',set(RULES['exit_evidence'])-{e}),'EXIT_PENDING')
    def test_R02_sensor_before_or_after_close_same_result(self):
        for direction in ('ENTRY','EXIT'):
            sensor='SLOT_OCCUPIED' if direction=='ENTRY' else 'SLOT_EMPTY'
            before=['OPEN_ACK','ENTERED','CLEARED',sensor,'CLOSE_ACK']
            after=['OPEN_ACK','ENTERED','CLEARED','CLOSE_ACK',sensor]
            self.assertEqual(aggregate(direction,before),aggregate(direction,after))
    def test_R02_passage_order_guard_requires_ack_and_entered(self):
        def legal(events):
            seen=set()
            for event in events:
                if event=='ENTERED' and 'OPEN_ACK' not in seen:return False
                if event=='CLEARED' and 'ENTERED' not in seen:return False
                if event=='CLOSE_ACK' and 'CLEARED' not in seen:return False
                seen.add(event)
            return True
        self.assertFalse(legal(['ENTERED','OPEN_ACK','CLEARED']))
        self.assertFalse(legal(['OPEN_ACK','CLEARED','ENTERED']))
        self.assertFalse(legal(['OPEN_ACK','ENTERED','CLOSE_ACK']))
        self.assertTrue(legal(['OPEN_ACK','ENTERED','CLEARED','CLOSE_ACK']))
    def test_R02_late_evidence_cannot_auto_leave_recovery(self):
        self.assertEqual(aggregate('EXIT',RULES['exit_evidence'],True),'RECOVERY')
        self.assertEqual(aggregate('ENTRY',RULES['entry_evidence'],True),'RECOVERY')
    def test_R03_cross_topic_gap_and_late_packet_not_replayed(self):
        s=SequenceModel();self.assertEqual(s.event(12,'slot12'),'GAP');epoch=s.epoch
        self.assertEqual(s.event(11,'heartbeat11'),'OBSERVED_ONLY');self.assertEqual(s.epoch,epoch)
        self.assertTrue(s.snapshot(15,epoch));self.assertEqual(s.transitions,[])
    def test_R03_duplicate_and_conflict(self):
        s=SequenceModel();self.assertEqual(s.event(10,'h10'),'DUPLICATE');self.assertEqual(s.event(10,'different'),'CONFLICT')
    def test_R03_stale_snapshot_and_wrong_epoch_rejected(self):
        s=SequenceModel();s.event(12,'slot12');s.event(16,'heartbeat16')
        self.assertFalse(s.snapshot(15,s.epoch));self.assertFalse(s.snapshot(17,s.epoch-1));self.assertTrue(s.snapshot(18,s.epoch))
    def test_R03_partial_snapshot_not_online(self):
        s=SequenceModel();s.event(12,'slot12');self.assertFalse(s.snapshot(15,s.epoch,False));self.assertEqual(s.state,'SYNCING')
    def test_R04_plate_canonicalization(self):
        self.assertEqual({m.canonical_plate(p) for p in ('51a-123.45',' 51A 12345 ','51A12345')},{'51A12345'})
        for p in ('51Ａ12345','51A\t12345','51A\n12345','51A/12345'):
            with self.assertRaises(ValueError):m.canonical_plate(p)
    def test_R04_exact_non_terminal_sql_indexes(self):
        sql=(O/'schema_v3.review.sql').read_text()
        expected="WHERE state IN ('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY')"
        self.assertEqual(sql.count(expected),3);self.assertEqual(set(m.NON_TERMINAL),set(RULES['non_terminal']))
    def test_R04_concurrent_last_slot(self):
        store=ReservationModel();barrier=threading.Barrier(2)
        def attempt(n):barrier.wait();return store.reserve('card'+str(n),'51A1234'+str(n))
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,[1,2]))
        self.assertEqual(sum(results),1)
    def test_R04_concurrent_same_card_different_slot(self):
        store=ReservationModel()
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda n:store.reserve('same','51A1234'+str(n),'P0'+str(n)),[1,2]))
        self.assertEqual(sum(results),1)
    def test_R04_concurrent_same_plate_different_card_slot(self):
        store=ReservationModel()
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda n:store.reserve(str(n),'51a-123.45','P0'+str(n)),[1,2]))
        self.assertEqual(sum(results),1)
    def test_R04_recovery_holds_unique_resources(self):
        for state in m.NON_TERMINAL:
            store=ReservationModel();store.sessions=[dict(card='same',plate='51A12345',slot='P01',state=state)]
            self.assertFalse(store.reserve('same','51A77777','P02'));self.assertFalse(store.reserve('other','51A12345','P02'));self.assertFalse(store.reserve('other','51A77777','P01'))
    def test_R05_no_recovery_action_endpoint(self):
        self.assertFalse(RULES['recovery_action_api']);self.assertFalse(any('recovery' in r['path'] for r in RBAC))
    def test_R06_legacy_paths_denied_every_role(self):
        for role in ('ANONYMOUS','OPERATOR','ADMIN','SIMULATION'):
            self.assertFalse(allowed('POST','/api/parking/gate',role));self.assertFalse(allowed('GET','/ws/parking',role))
    def test_R06_simulation_live_and_admin_injection_denied(self):
        self.assertFalse(allowed('GET','/api/v3/parking/snapshot','SIMULATION','LIVE'))
        self.assertFalse(allowed('POST','/api/v3/simulator/events','ADMIN'))
        self.assertFalse(allowed('POST','/api/v3/simulator/events','SIMULATION',env='dev'))
        self.assertTrue(allowed('POST','/api/v3/simulator/events','SIMULATION'))
    def test_R07_all_crash_points_no_auto_publish(self):
        for n in range(7):self.assertEqual(restart_model('C'+str(n))['publish'],0)
    def test_R07_committed_ack_preserved(self):
        self.assertEqual(restart_model('C5')['command'],'CONFIRMED');self.assertEqual(restart_model('C5')['dispatch'],'ACKED')
        self.assertEqual(restart_model('C4')['command'],'TIMEOUT');self.assertEqual(restart_model('C6')['session'],'COMPLETED')
    def test_R08_firmware_not_claimed_verified(self):
        self.assertEqual(RULES['primary_test_device'],'PYTHON_MQTT_SIMULATOR');self.assertFalse(RULES['firmware_v3_verified'])
    def test_R06_openapi_rbac_coverage(self):
        api=json.loads((O/'openapi-v3-draft.json').read_text())
        for r in RBAC:self.assertEqual(api['paths'][r['path']][r['method'].lower()]['x-roles'],r['roles'])
    def test_RC1_baseline_preserved(self):
        b=O.parent/'new-scope-p01'
        for n,h in json.loads((O/'rc1-baseline-hashes.json').read_text()).items():self.assertEqual(hashlib.sha256((b/n).read_bytes()).hexdigest(),h,n)

if __name__=='__main__':unittest.main(verbosity=2)
