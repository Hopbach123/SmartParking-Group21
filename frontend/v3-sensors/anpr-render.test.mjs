import test from 'node:test';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import React from 'react';
import {renderToString} from 'react-dom/server';
import {createServer} from 'vite';

test('ANPR has labelled image sources, independent gate controls and stays disabled before worker/image',async()=>{
 const server=await createServer({configFile:false,root:fileURLToPath(new URL('.',import.meta.url)),server:{middlewareMode:true},appType:'custom'});
 try{
  const {ANPRPanel}=await server.ssrLoadModule('/anpr.jsx');
  const html=renderToString(React.createElement(ANPRPanel,{api:async()=>{},gate:'EXIT',arrival:null,online:false,onResult:()=>{}}));
  assert.match(html,/data-testid="anpr-EXIT"/);
  assert.match(html,/Ảnh mô phỏng\/tải lên kiểm thử OCR/);
  assert.match(html,/Biển số tạo ảnh/);assert.match(html,/Tải ảnh PNG\/JPEG/);
  assert.match(html,/<button[^>]*disabled=""[^>]*>Thử OCR ảnh/);
  assert.doesNotMatch(html,/Camera trực tiếp.*READY|OCR sẵn sàng/);
 }finally{await server.close()}
});
