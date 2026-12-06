import test from 'node:test';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import React from 'react';
import {renderToString} from 'react-dom/server';
import {createServer} from 'vite';

test('renders safely before first snapshot and reports a held recovery session',async()=>{
 const server=await createServer({configFile:false,root:fileURLToPath(new URL('.',import.meta.url)),server:{middlewareMode:true},appType:'custom'});
 try{
  const {GatePassageGuide}=await server.ssrLoadModule('/passage-guide.jsx');
  assert.equal(renderToString(React.createElement(GatePassageGuide,{api:async()=>{throw Error('No fetch during render')}})),'');
  const html=renderToString(React.createElement(GatePassageGuide,{
   session:{session_id:'s1',state:'RECOVERY'},gate:{gate_id:'ENTRY',owner_session_id:'s1',state:'OPEN'},
   api:async()=>{},generatedAt:'2026-12-05T16:17:45Z'
  }));
  assert.match(html,/RECOVERY/);assert.match(html,/role="status"/);
  const besideServo=renderToString(React.createElement(GatePassageGuide,{
   session:{session_id:'s1',slot_id:'P01',state:'RECOVERY',recovery_reason:'SESSION_EVIDENCE_TIMEOUT'},
   gate:{gate_id:'ENTRY',owner_session_id:'s1',state:'OPEN'},api:async()=>{},
   testIdPrefix:'gate-passage-guide'
  }));
  assert.match(besideServo,/data-testid="gate-passage-guide-ENTRY"/);
  assert.match(besideServo,/Đã quá hạn nhận bằng chứng qua cổng/);
  assert.match(besideServo.replace(/<!--.*?-->/g,''),/P01 có xe không xác nhận vùng thanh chắn đã trống/);
  assert.doesNotMatch(besideServo,/<button/);
 }finally{await server.close()}
});
