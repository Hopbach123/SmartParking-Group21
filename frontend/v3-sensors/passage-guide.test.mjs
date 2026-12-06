import test from 'node:test';
import assert from 'node:assert/strict';
import {passageGuide} from './passage-guide.mjs';
const ack=Date.parse('2026-12-05T16:17:14.545850Z');
const value={session:{session_id:'s1',state:'ENTRY_PENDING'},gate:{gate_id:'ENTRY',owner_session_id:'s1',state:'OPEN'},intent:{command_id:'c1',session_id:'s1'},command:{command_id:'c1',session_id:'s1',gate_id:'ENTRY',action:'OPEN',state:'CONFIRMED',ack_at:'2026-12-05T16:17:14.545850Z'},serverNow:ack};
test('uses OPEN ACK, expires exactly at 30 seconds, including observed late CLEAR',()=>{
 assert.deepEqual(passageGuide(value),{state:'PASSAGE',seconds:30});
 assert.deepEqual(passageGuide({...value,serverNow:ack+29999}),{state:'PASSAGE',seconds:1});
 assert.equal(passageGuide({...value,serverNow:ack+30000}).state,'EXPIRED');
 assert.equal(passageGuide({...value,serverNow:Date.parse('2026-12-05T16:17:45.227440Z')}).state,'EXPIRED');
});
test('does not use another gate/session/command or a missing ACK',()=>{
 for(const change of [{session_id:'s2'},{gate_id:'EXIT'},{command_id:'c2'},{action:'CLOSE'},{ack_at:null},{state:'PENDING'}]){
  assert.equal(passageGuide({...value,command:{...value.command,...change}}).state,'WAIT_ACK');
 }
 assert.equal(passageGuide({...value,serverNow:NaN}).state,'UNAVAILABLE');
});
test('recovery stays explicit even with an old confirmed OPEN; released ownership hides guidance',()=>{
 assert.equal(passageGuide({...value,session:{...value.session,state:'RECOVERY',recovery_reason:'SESSION_EVIDENCE_TIMEOUT'}}).state,'RECOVERY');
 assert.equal(passageGuide({...value,gate:{...value.gate,owner_session_id:null}}),null);
 assert.equal(passageGuide({...value,gate:{...value.gate,state:'CLOSED'}}),null);
 assert.equal(passageGuide({...value,gate:{...value.gate,state:'CLOSING'}}).state,'CLOSING');
});
