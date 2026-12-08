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
  assert.match(html,/<option value="UPLOAD" selected="">Tải ảnh lên/);
  assert.match(html,/<option value="MANUAL">Nhập thủ công/);assert.match(html,/<option value="SAMPLE">Sinh ảnh mẫu/);
  assert.match(html,/Ảnh biển số \(PNG hoặc JPEG\)/);
  assert.match(html,/<button[^>]*disabled=""[^>]*><svg[^]*?Đọc biển số/);
  assert.match(html,/Quét biển số/);assert.match(html,/Camera chưa được cấu hình/);
  assert.match(html,/<details class="anpr-settings"><summary aria-label="Thiết lập nhận diện"/);
  assert.match(html,/Chọn ảnh biển số/);assert.match(html,/<details class="anpr-camera-options">/);
  assert.doesNotMatch(html,/Biển số tạo ảnh|anpr-test-tools|anpr-tools|Chụp camera cổng/);
 }finally{await server.close()}
});
