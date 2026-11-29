import {test} from 'node:test';
import assert from 'node:assert/strict';
import {demoSnapshot,demoEntry,demoExit} from './demo-state.js';

test('local demo entry/exit accepts equivalent plates and restores capacity',()=>{
 const initial=demoSnapshot();
 const entry=demoEntry(initial,'51A-123.45');
 assert.equal(initial.available,4);
 assert.equal(entry.snapshot.available,3);
 assert.throws(()=>demoEntry(entry.snapshot,'51A12345'),/đang có phiên/);
 const exit=demoExit(entry.snapshot,'51a12345');
 assert.equal(exit.session.state,'COMPLETED');
 assert.equal(exit.snapshot.available,4);
 assert.equal(exit.snapshot.sessions.length,0);
 assert.equal(exit.snapshot.gates.every(g=>g.state==='CLOSED'),true);
});
test('local demo fills exactly four slots and releases full status after exit',()=>{
 let state=demoSnapshot();
 for(let i=0;i<4;i++)state=demoEntry(state,`51A1234${i}`).snapshot;
 assert.equal(state.full,true);
 assert.equal(state.capacity_exhausted,true);
 assert.throws(()=>demoEntry(state,'51A99999'),/chỗ trống/);
 state=demoExit(state,'51A12340').snapshot;
 assert.equal(state.full,false);
 assert.equal(state.available,1);
});
