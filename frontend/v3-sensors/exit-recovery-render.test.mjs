import test from 'node:test';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import React from 'react';
import {renderToString} from 'react-dom/server';
import {createServer} from 'vite';

test('EXIT recovery requires an explicit vehicle location and remains disabled before server capabilities arrive',async()=>{
 const server=await createServer({configFile:false,root:fileURLToPath(new URL('.',import.meta.url)),server:{middlewareMode:true},appType:'custom'});
 try{
  const {ExitRecoveryPanel}=await server.ssrLoadModule('/gate-recovery.jsx');
  const html=renderToString(React.createElement(ExitRecoveryPanel,{
   session:{session_id:'held',slot_id:'P01',plate:'56A12345'},online:true,busy:false,
   confirmedPlate:'56A12345',reason:'Verified vehicle location',api:async()=>{throw Error('No fetch during render')}
  })).replace(/<!--.*?-->/g,'');
  assert.match(html,/aria-label="Phục hồi cổng ra"/);
  assert.match(html,/<option value="" selected="">/);
  assert.match(html,/value="RETRY_EXIT"/);assert.match(html,/value="COMPLETE_EXIT"/);
  assert.match(html,/Đã đối chiếu đúng thẻ và xe 56A12345/);
  assert.match(html,/<button[^>]*disabled=""/);
  assert.doesNotMatch(html,/<input[^>]*checked=""/);
 }finally{await server.close()}
});
