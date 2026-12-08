import test from 'node:test';
import assert from 'node:assert/strict';
import {identityWarning,normalizePlate} from './plate-identity.mjs';

function fixture(){
 const arrival={arrival_id:'exit',gate_id:'EXIT',present:true,state:'READY_FOR_REVIEW',selected_read_event_id:'scan',expires_at:new Date(Date.now()+60000).toISOString()};
 const view={arrivals:[arrival],events:[{event_id:'scan',card_id:'blue'}],pool_cards:[{card_id:'blue',label:'Blue',state:'IN_USE'}],sessions:[{session_id:'session',card_id:'blue',plate:'99H77060'}]};
 const jobs={exit:{recognition_id:'ocr',recognition_status:'READY',usable:true,plate_normalized:'99H77060',expires_at:new Date(Date.now()+30000).toISOString()}};
 return {view,jobs,arrival};
}
test('same card and plate with formatting differences do not warn',()=>{
 const {view,jobs}=fixture();jobs.exit.plate_normalized='99-H7 70.60';
 assert.equal(normalizePlate(jobs.exit.plate_normalized),'99H77060');assert.equal(identityWarning(view,{},jobs),null);
});
test('OCR is compared with the session of the selected RFID card',()=>{
 const {view,jobs}=fixture();jobs.exit.plate_normalized='51A12345';view.sessions.unshift({session_id:'other',card_id:'green',plate:'51A12345'});
 const warning=identityWarning(view,{},jobs);assert.equal(warning.kind,'PLATE_MISMATCH');assert.equal(warning.expected,'99H77060');assert.equal(warning.observed,'51A12345');assert.equal(warning.card,'Blue');
});
test('OCR alone cannot identify a vehicle before RFID',()=>{
 const {view,jobs,arrival}=fixture();arrival.state='WAITING_CREDENTIAL';arrival.selected_read_event_id=null;
 assert.equal(identityWarning(view,{},jobs),null);
});
test('wrong RFID card without a parking session has a dedicated warning',()=>{
 const {view}=fixture();view.sessions=[];assert.equal(identityWarning(view,{},{}).kind,'NO_SESSION');
});
test('stale OCR does not produce an identity accusation',()=>{
 const {view,jobs}=fixture();jobs.exit.plate_normalized='51A12345';jobs.exit.expires_at=new Date(Date.now()-1000).toISOString();assert.equal(identityWarning(view,{},jobs),null);
});
test('personal ENTRY binding remains tied to its enrolled plate',()=>{
 const {view,jobs,arrival}=fixture();arrival.gate_id='ENTRY';view.pool_cards=[];view.bindings=[{card_id:'blue',normalized_plate:'51A12345'}];
 assert.equal(identityWarning(view,{},jobs).expected,'51A12345');
});
