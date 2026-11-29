import test from 'node:test';
import assert from 'node:assert/strict';
import {gateWorkflow,selectEnrollment} from './rfid-workflow.mjs';
const snapshot={gates:[{gate_id:'ENTRY',state:'CLOSED',trusted:true,owner_session_id:null},{gate_id:'EXIT',state:'CLOSED',trusted:true,owner_session_id:null}]};
const view={device_state:'ONLINE',sessions:[],arrivals:[],enrollments:[{state:'CLAIMED'}]};
test('claim or bind does not invent a vehicle arrival',()=>{
 const r=gateWorkflow(view,snapshot,'ENTRY');assert.equal(r.arrival,undefined);assert.match(r.hint,/ARRIVAL/);
});
test('expired present arrival explains switch cycle instead of claiming no vehicle',()=>{
 const r=gateWorkflow({...view,arrivals:[{gate_id:'ENTRY',state:'EXPIRED',present:true}]},snapshot,'ENTRY');assert.equal(r.arrival,undefined);assert.match(r.hint,/60/);
});
test('current arrival waits for a bound RFID and needs review',()=>{
 for(const state of ['WAITING_CREDENTIAL','READY_FOR_REVIEW']){
  const a={gate_id:'ENTRY',state,present:true};
  assert.equal(gateWorkflow({...view,arrivals:[a]},snapshot,'ENTRY').arrival,a);
 }
});
test('recovery owner stays blocked and visible even when arrival is hidden',()=>{
 const session={session_id:'owner-id-1234',state:'RECOVERY'};
 const s={gates:[{gate_id:'ENTRY',state:'UNKNOWN',trusted:false,owner_session_id:session.session_id}]};
 const r=gateWorkflow({...view,sessions:[session],arrivals:[{gate_id:'ENTRY',state:'BOUND_TO_SESSION',session_id:session.session_id,present:true}]},s,'ENTRY');
 assert.equal(r.blocked,true);assert.equal(r.owner,session);assert.match(r.hint,/RECOVERY/);
});
test('ENTRY owner does not block independent EXIT',()=>{
 const s={gates:snapshot.gates.map(g=>g.gate_id==='ENTRY'?{...g,owner_session_id:'owner'}:g)};
 assert.equal(gateWorkflow(view,s,'ENTRY').blocked,true);assert.equal(gateWorkflow(view,s,'EXIT').blocked,false);
});
test('offline device never enables authorization',()=>{
 assert.equal(gateWorkflow({...view,device_state:'OFFLINE'},snapshot,'ENTRY').blocked,true);
});

test('reload restores a claimed enrollment without storing its token',()=>{
 const rows={enrollments:[{enrollment_id:'expired',state:'EXPIRED'},{enrollment_id:'claim',state:'CLAIMED'}]};
 assert.equal(selectEnrollment(rows,null,null).enrollment_id,'claim');
});
test('explicit enrollment selection wins over automatic resume',()=>{
 const rows={enrollments:[{enrollment_id:'a',state:'CLAIMED'},{enrollment_id:'b',state:'BOUND'}]};
 assert.equal(selectEnrollment(rows,'b',null).enrollment_id,'b');
 assert.equal(selectEnrollment(rows,'missing',null),undefined);
});
test('created pending QR stays selected while unrelated claims update',()=>{
 const rows={enrollments:[{enrollment_id:'a',state:'CLAIMED'},{enrollment_id:'b',state:'PENDING'}]};
 assert.equal(selectEnrollment(rows,null,'b').enrollment_id,'b');
});
