import test from 'node:test';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import React from 'react';
import {renderToString} from 'react-dom/server';
import {createServer} from 'vite';

test('stale EMPTY observations remain unknown in the map and keep reservation visible',async()=>{
 const server=await createServer({configFile:false,root:fileURLToPath(new URL('.',import.meta.url)),server:{middlewareMode:true},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 try{
  const {ParkingMap}=await server.ssrLoadModule('/operations-overview.jsx');
  const now=Date.parse('2026-12-07T00:00:00Z');
  const snapshot={connection:{device:'ONLINE',synchronized:true},sessions:[],slots:[{slot_id:'P01',occupancy:'EMPTY',trusted:true,received_at:new Date(now-31000).toISOString(),reserved_by:'held-session'}]};
  const html=renderToString(React.createElement(ParkingMap,{snapshot,now,demo:false}));
  assert.match(html,/aria-label="Ô P01 · Chưa xác định"/);
  assert.match(html,/Vẫn giữ chỗ/);assert.doesNotMatch(html,/aria-label="Ô P01 · Sẵn sàng"/);
 }finally{await server.close()}
});

test('unverified gate cannot look closed and recovery never shows a completed flow',async()=>{
 const server=await createServer({configFile:false,root:fileURLToPath(new URL('.',import.meta.url)),server:{middlewareMode:true},optimizeDeps:{noDiscovery:true,entries:[]},appType:'custom'});
 try{
  const {GateHeading,GateSteps,GateIllustration}=await server.ssrLoadModule('/operations-overview.jsx');
  const html=renderToString(React.createElement(GateHeading,{gateId:'ENTRY',gate:{state:'CLOSED',trusted:true},synchronized:false}));
  assert.match(html,/Chưa xác định/);assert.doesNotMatch(html,/Đã đóng|mini-barrier/);
  const unknown=renderToString(React.createElement(GateIllustration,{gateId:'ENTRY',gate:{state:'OPEN',trusted:true},synchronized:false}));
  assert.match(unknown,/role="img"/);assert.match(unknown,/Minh họa cổng vào · Chưa xác định/);assert.match(unknown,/unverified-arm/);assert.doesNotMatch(unknown,/illustration-arm/);
  const opened=renderToString(React.createElement(GateIllustration,{gateId:'EXIT',gate:{state:'OPEN',trusted:true},synchronized:true}));
  assert.match(opened,/Minh họa cổng ra · Đã mở/);assert.match(opened,/rotate\(-72 80 120\)/);
  const held=renderToString(React.createElement(GateSteps,{session:{state:'RECOVERY'}}));
  assert.match(held,/Phiên đang giữ để xác minh/);assert.doesNotMatch(held,/class="complete"/);
 }finally{await server.close()}
});
