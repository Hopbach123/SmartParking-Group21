import {test} from 'node:test';
import assert from 'node:assert/strict';
import {sensorStatus,sensorWarnings} from './sensor-status.js';
test('freshness is based on telemetry, not UI socket connectivity',()=>{
 const slot={slot_id:'P01',trusted:true,occupancy:'EMPTY',received_at:'2026-11-12T00:00:00Z'};
 const now=Date.parse(slot.received_at);
 assert.equal(sensorStatus(slot,{device:'ONLINE'},now+29999),'ONLINE');
 assert.equal(sensorStatus(slot,{device:'ONLINE'},now+30000),'STALE');
 assert.equal(slot.occupancy,'EMPTY'); // read model cannot mutate authority
 assert.equal(sensorStatus(slot,{device:'OFFLINE'},now),'OFFLINE');
 assert.equal(sensorStatus(slot,{},now,true),'DEMO');
});
test('warnings are keyed per sensor and DEMO produces no backend warning',()=>{
 const snapshot={slots:[{slot_id:'P01',trusted:true,occupancy:'OCCUPIED',received_at:'2026-11-12T00:00:00Z'}],connection:{device:'ONLINE'},sessions:[]};
 assert.deepEqual(sensorWarnings(snapshot,Date.parse('2026-11-12T00:00:31Z')).map(x=>x.id),['P01-freshness','P01-unassigned']);
 assert.deepEqual(sensorWarnings(snapshot,Date.now(),true),[]);
});
