/* UI interaction fixtures only; no backend, broker, DB or camera is controlled. */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{pathToFileURL}=require('node:url');
const out=path.resolve(process.argv[process.argv.indexOf('--out')+1]);fs.mkdirSync(out,{recursive:false});
const source=String.raw`
import React from 'react';import{createRoot}from'react-dom/client';import{EnrollmentPanel}from'/v3-sensors/enrollment.jsx';import{RFIDInventory}from'/v3-sensors/rfid-operations.jsx';import'/v3-sensors/style.css';import'/v3-sensors/operations.css';
const state=window.fixture={plate:'51A12345',delay:10,stale:false,requests:[],messages:[],arrival:null};
const cid=crypto.randomUUID();let job;
const view={schema_version:'qr-rfid-arrival/1',enrollments:[],arrivals:[],events:[],bindings:[],departures:[],sessions:[],pool_intakes:[],readers:[],device_state:'ONLINE',pool_cards:[{card_id:cid,label:'Fixture Blue',fingerprint:'FIXTURE_ONLY',state:'AVAILABLE'}]};
const snapshot={connection:{synchronized:true},sessions:[],gates:['ENTRY','EXIT'].map(gate_id=>({gate_id,state:'CLOSED',trusted:true,confirmed:true}))};
class Socket{static OPEN=1;readyState=1;constructor(){state.messages.push(this);setTimeout(()=>this.onopen?.(),0);this.timer=setInterval(()=>this.onmessage?.({data:JSON.stringify(view)}),150)}close(){clearInterval(this.timer);this.readyState=3}}
window.WebSocket=Socket;
state.newArrival=()=>{const id=crypto.randomUUID(),event=crypto.randomUUID();state.arrival=id;state.stale=false;job=null;view.sessions=[];view.pool_cards[0].state='AVAILABLE';view.arrivals=[{arrival_id:id,gate_id:'ENTRY',generation:1,state:'READY_FOR_REVIEW',present:true,revision:2,selected_read_event_id:event,expires_at:new Date(Date.now()+90000).toISOString()}];view.events=[{event_id:event,arrival_id:id,card_id:cid,uid_fingerprint:'FIXTURE_ONLY'}];return id};
state.newExit=(hasSession=true,waiting=false)=>{state.newArrival();view.arrivals[0].gate_id='EXIT';view.pool_cards[0].state=hasSession?'IN_USE':'AVAILABLE';if(hasSession)view.sessions=[{session_id:crypto.randomUUID(),card_id:cid,plate:'51A12345',state:'ACTIVE',stage:'WAITING_EXIT',slot_id:'P01'}];if(waiting){view.arrivals[0].state='WAITING_CREDENTIAL';view.arrivals[0].selected_read_event_id=null}};
state.tapExit=()=>{view.arrivals[0].state='READY_FOR_REVIEW';view.arrivals[0].selected_read_event_id=view.events[0].event_id};
state.newArrival();
async function api(url,options={}){
 if(url==='/auth/ws-ticket')return{ticket:'FIXTURE_NOT_A_REAL_TICKET'};
 if(url==='/anpr/health')return{status:'READY',camera_sources:{},allow_demo_images:true};
 if(url.endsWith('/recognitions')){const body=JSON.parse(options.body),aid=url.split('/')[3],plate=state.plate,delay=state.delay;state.requests.push({url,body});await new Promise(r=>setTimeout(r,delay));job={recognition_id:crypto.randomUUID(),arrival_id:aid,recognition_status:'READY',usable:true,image_source:'SIMULATED_IMAGE',plate_normalized:plate,expires_at:new Date(Date.now()+30000).toISOString()};return job}
 if(url.startsWith('/anpr/recognitions/'))return{...job,recognition_status:state.stale?'STALE':'READY',usable:!state.stale};
 if(url.endsWith('/authorize')){state.requests.push({url,body:JSON.parse(options.body)});return{command_id:crypto.randomUUID(),session_id:crypto.randomUUID(),assigned_slot:'P01'}}
 throw Error('Unexpected fixture API path '+url);
}
function InventoryProbe(){const[compact,setCompact]=React.useState(false);state.inventoryCompact=setCompact;return <div data-testid="inventory-probe"><RFIDInventory compact={compact} view={{pool_cards:[{card_id:'fixture-available',label:'Test Available',state:'AVAILABLE'},{card_id:'fixture-return',label:'Test Return',state:'RETURN_PENDING'}]}} role="OPERATOR" online={true} busy={false} now={Date.now()} api={async()=>({})} post={async()=>({})} action={async fn=>fn()} requestId={()=>'FIXTURE_ONLY'} onMessage={()=>{}}/></div>}
createRoot(document.getElementById('root')).render(<main style={{padding:20}}><p>LABELLED UI FIXTURE — NO DEVICE OR DB EVIDENCE</p><EnrollmentPanel api={api} role="OPERATOR" active={true} parkingSnapshot={snapshot} parkingSync={true}/><InventoryProbe/></main>);
`;
(async()=>{let server,browser,page;const results=[],errors=[];
const test=async(name,fn)=>{try{await fn();results.push({name,status:'PASS'})}catch(e){results.push({name,status:'FAIL',error:e.message});throw e}};
try{
 const {createServer}=await import(pathToFileURL(path.resolve('frontend/node_modules/vite/dist/node/index.js')).href);
 server=await createServer({configFile:false,root:path.resolve('frontend'),server:{host:'127.0.0.1',port:5189,strictPort:true},appType:'custom',plugins:[{name:'labelled-anpr-ui-fixture',resolveId(id){if(id==='/__anpr_fixture.jsx')return id},load(id){if(id==='/__anpr_fixture.jsx')return source},configureServer(s){s.middlewares.use((req,res,next)=>{if(req.url!=='/fixture')return next();res.setHeader('Content-Type','text/html');res.end('<!doctype html><html><body><div id="root"></div><script type="module" src="/__anpr_fixture.jsx"></script></body></html>')})}}]});await server.listen();
 const {chromium}=require(process.env.SPV3_PLAYWRIGHT_MODULE||path.join(process.env.TEMP,'spv3-browser-tools/node_modules/playwright-core'));
 browser=await chromium.launch({channel:'msedge',headless:true});page=await browser.newPage({viewport:{width:1440,height:1000}});page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(10000);
 await page.goto('http://127.0.0.1:5189/fixture');const gate=page.locator('#arrival-ENTRY'),panel=page.getByTestId('anpr-ENTRY');
 await page.waitForFunction(()=>document.querySelector('[data-testid="anpr-ENTRY"]')?.open===true);
 await test('UPLOAD-PRIMARY-WITHOUT-CAMERA',async()=>{
  await panel.getByText('Nhận diện sẵn sàng',{exact:true}).waitFor();
  assert(await panel.getByRole('button',{name:'Đọc biển số',exact:true}).isDisabled());
  assert(await panel.getByLabel('Ảnh biển số (PNG hoặc JPEG)',{exact:true}).isEnabled());
  assert(!(await panel.getByRole('button',{name:'Quét biển số',exact:true}).isVisible()));
  assert.equal(await panel.getByLabel('Cách nhập biển số').inputValue(),'UPLOAD');
  assert(!(await panel.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).isVisible()));
  assert(!(await panel.getByLabel('Bố cục',{exact:true}).isVisible()));
  await page.screenshot({path:path.join(out,'upload-primary.png'),fullPage:true});
 });
 await test('SETTINGS-CORNER-KEYBOARD-AND-OUTSIDE-CLOSE',async()=>{
  const settings=panel.locator('.anpr-settings'),toggle=settings.locator(':scope > summary');
  assert(!(await settings.evaluate(e=>e.open)));
  await toggle.focus();await page.keyboard.press('Enter');await settings.getByText('Thiết lập nhận diện',{exact:true}).waitFor();
  assert(await settings.getByLabel('Tự hiệu chỉnh xoay / lật').isVisible());
  await page.keyboard.press('Escape');assert(!(await settings.evaluate(e=>e.open)));assert(await toggle.evaluate(e=>e===document.activeElement));
  await toggle.click();await gate.locator('.ops-gate-heading h3').click();assert(!(await settings.evaluate(e=>e.open)));
 });
 const field=gate.getByLabel('Biển số xe',{exact:true}),confirm=gate.getByRole('button',{name:'Cấp thẻ & cho vào',exact:true});
 async function sample(){if(await panel.getByLabel('Cách nhập biển số').inputValue()!=='SAMPLE')await panel.getByLabel('Cách nhập biển số').selectOption('SAMPLE')}
 async function recognize(plate){await sample();await page.evaluate(v=>fixture.plate=v,plate);await panel.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).click();await panel.getByRole('button',{name:'Đọc biển số',exact:true}).click();await panel.locator('.anpr-result strong').getByText(plate,{exact:true}).waitFor()}
 await test('AUTOFILL-AND-CORRECTION-AUTHORIZATION',async()=>{
  await recognize('51A12345');assert.equal(await field.inputValue(),'51A12345');await field.fill('51A12346');assert(await confirm.isDisabled());await gate.getByLabel('Lý do sửa biển số OCR').fill('Operator visually checked plate');await confirm.click();
  const request=await page.evaluate(()=>fixture.requests.at(-1));assert(request.url.startsWith('/anpr/'));assert(request.body.recognition_id&&request.body.selected_read_event_id);assert.equal(request.body.confirmed_plate,'51A12346');assert(request.body.correction_reason.length>3);
 });
 await test('RETRY-UPDATES-AUTOFILL-PRESERVES-MANUAL-EDIT',async()=>{
  await page.evaluate(()=>fixture.newArrival());await page.waitForTimeout(300);await recognize('52A12345');assert.equal(await field.inputValue(),'52A12345');await recognize('53A12345');assert.equal(await field.inputValue(),'53A12345');await field.fill('54A12345');await recognize('55A12345');assert.equal(await field.inputValue(),'54A12345');
 });
 await test('NEW-IMAGE-INVALIDATES-PREVIOUS-RECOGNITION',async()=>{
  await page.evaluate(()=>fixture.newArrival());await page.waitForTimeout(300);await recognize('57A12345');assert(await confirm.isEnabled());
  await panel.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).click();assert(await confirm.isDisabled());assert.equal(await panel.locator('.anpr-result').count(),0);
  await recognize('57A12345');assert(await confirm.isEnabled());
 });
 await test('STALE-BLOCKS-CONFIRM-MANUAL-FALLBACK',async()=>{
  await page.evaluate(()=>fixture.stale=true);await panel.getByText(/Kết quả hết hiệu lực/).waitFor();assert(await confirm.isDisabled());await panel.getByLabel('Cách nhập biển số').selectOption('MANUAL');assert(await field.isEditable());await field.fill('56A12345');await confirm.click();const request=await page.evaluate(()=>fixture.requests.at(-1));assert(request.url.startsWith('/ext/'));assert(!('recognition_id'in request.body));
 });
 await test('METHOD-CHANGE-CLEARS-STALE-AUTHORITY',async()=>{
  await page.evaluate(()=>fixture.newArrival());await page.waitForTimeout(300);await recognize('58A12345');assert(await confirm.isEnabled());
  await panel.getByLabel('Cách nhập biển số').selectOption('UPLOAD');assert.equal(await field.inputValue(),'');assert(!(await field.isEditable()));assert(await confirm.isDisabled());assert.equal(await panel.locator('.anpr-result').count(),0);
  await panel.getByLabel('Cách nhập biển số').selectOption('MANUAL');await field.fill('58A12345');assert(await confirm.isEnabled());
  await panel.getByLabel('Cách nhập biển số').selectOption('SAMPLE');assert.equal(await field.inputValue(),'');assert(await confirm.isDisabled());await recognize('59A12345');assert.equal(await field.inputValue(),'59A12345');assert(await confirm.isEnabled());
 });
 await test('LATE-OLD-ARRIVAL-RESULT-NOT-REUSED',async()=>{
  await page.evaluate(()=>{fixture.newArrival();fixture.delay=800});await page.waitForTimeout(300);await sample();await panel.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).click();await panel.getByRole('button',{name:'Đọc biển số',exact:true}).click();await page.evaluate(()=>fixture.newArrival());await page.waitForTimeout(1600);assert.equal(await field.inputValue(),'');assert.equal(await panel.getByLabel('Cách nhập biển số').inputValue(),'UPLOAD');assert.equal(await panel.locator('.anpr-result').count(),0);assert(await confirm.isDisabled());
 });
 await test('INVENTORY-SEARCH-CANNOT-HIDE-RETURN-TRAY',async()=>{
  const inventory=page.getByTestId('inventory-probe');await inventory.getByLabel('Tìm thẻ',{exact:true}).fill('no matching card');assert.equal(await inventory.locator('.rfid-card-list>li').count(),0);
  await page.evaluate(()=>fixture.inventoryCompact(true));await inventory.getByText('Test Return',{exact:true}).waitFor();assert(await inventory.getByRole('button',{name:'Xác nhận đã nhận thẻ',exact:true}).isVisible());assert.equal(await inventory.locator('.rfid-card-list>li').count(),1);
 });
 await test('EXIT-OCR-MISMATCH-POPUP-BLOCKS-AUTHORIZATION',async()=>{
  await page.evaluate(()=>{fixture.newExit();fixture.delay=10;fixture.plate='99A99999'});await page.waitForTimeout(300);
  const exit=page.locator('#arrival-EXIT'),ocr=page.getByTestId('anpr-EXIT');await ocr.getByLabel('Cách nhập biển số').selectOption('SAMPLE');await ocr.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).click();await ocr.getByRole('button',{name:'Đọc biển số',exact:true}).click();
  const dialog=page.getByRole('alertdialog',{name:'Biển số không khớp'});await dialog.waitFor();assert(await dialog.getByRole('button',{name:'Kiểm tra lại',exact:true}).evaluate(e=>e===document.activeElement),'Initial popup focus');assert(await dialog.getByText('51A12345',{exact:true}).isVisible());assert(await dialog.getByText('99A99999',{exact:true}).isVisible());
  const before=await page.evaluate(()=>fixture.requests.filter(r=>r.url.endsWith('/authorize')).length);
  for(const width of [1440,1024,768,390,320]){await page.setViewportSize({width,height:1000});const box=await dialog.boundingBox();assert(box.x>=0&&box.x+box.width<=width+1);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));await dialog.screenshot({path:path.join(out,'mismatch-'+width+'.png')})}
  await dialog.getByRole('button',{name:'Kiểm tra lại',exact:true}).focus();await page.keyboard.press('Tab');assert(await dialog.getByRole('button',{name:'Đóng cảnh báo xác minh'}).evaluate(e=>e===document.activeElement));await page.keyboard.press('Escape');assert(!(await dialog.isVisible()));await page.waitForFunction(()=>document.activeElement?.matches('#arrival-EXIT .anpr-read-action button'));
  await page.waitForTimeout(1600);assert(!(await dialog.isVisible()),'Polling must not reopen a dismissed warning');
  await exit.getByRole('button',{name:'Xác nhận xe ra',exact:true}).click();await dialog.waitFor();assert.equal(await page.evaluate(()=>fixture.requests.filter(r=>r.url.endsWith('/authorize')).length),before);await dialog.getByRole('button',{name:'Kiểm tra lại',exact:true}).click();
  await ocr.getByLabel('Cách nhập biển số').selectOption('MANUAL');await exit.getByLabel('Biển số đã đối chiếu').fill('99A99999');await exit.getByRole('button',{name:'Xác nhận xe ra',exact:true}).click();await dialog.waitFor();assert.equal(await page.evaluate(()=>fixture.requests.filter(r=>r.url.endsWith('/authorize')).length),before);await page.keyboard.press('Escape');
  await exit.getByLabel('Biển số đã đối chiếu').fill('51A-123.45');await exit.getByRole('button',{name:'Xác nhận xe ra',exact:true}).click();assert.equal(await page.evaluate(()=>fixture.requests.filter(r=>r.url.endsWith('/authorize')).length),before+1);
  await page.setViewportSize({width:1440,height:1000});
 });
 await test('EXIT-OCR-BEFORE-RFID-COMPARES-AFTER-TAP',async()=>{
  await page.evaluate(()=>{fixture.newExit(true,true);fixture.plate='99A99999'});await page.waitForTimeout(300);const ocr=page.getByTestId('anpr-EXIT');
  await ocr.getByLabel('Cách nhập biển số').selectOption('SAMPLE');await ocr.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).click();await ocr.getByRole('button',{name:'Đọc biển số',exact:true}).click();await ocr.locator('.anpr-result strong').getByText('99A99999').waitFor();assert(!(await page.getByRole('alertdialog').isVisible()));
  await page.evaluate(()=>fixture.tapExit());await page.getByRole('alertdialog',{name:'Biển số không khớp'}).waitFor();await page.keyboard.press('Escape');
 });
 await test('EXIT-WRONG-CARD-NO-SESSION-WARNING',async()=>{
  await page.evaluate(()=>fixture.newExit(false));await page.getByRole('alertdialog',{name:'Thẻ không có xe đang gửi'}).waitFor();await page.keyboard.press('Escape');assert(await page.locator('#arrival-EXIT').getByRole('button',{name:'Xác nhận xe ra',exact:true}).isDisabled());
 });
 assert.deepEqual(errors,[]);await page.screenshot({path:path.join(out,'bound-ui.png'),fullPage:true});
}catch(e){process.exitCode=1;errors.push(e.message)}finally{
 fs.writeFileSync(path.join(out,'results.json'),JSON.stringify({evidence:'UI_COMPONENT_FIXTURE_ONLY',results,errors},null,2));
 const esc=v=>String(v).replace(/[<>&"']/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&apos;'}[c]));fs.writeFileSync(path.join(out,'junit.xml'),`<testsuite tests="${results.length}" failures="${results.filter(v=>v.status==='FAIL').length}">${results.map(v=>`<testcase name="${esc(v.name)}">${v.status==='FAIL'?`<failure>${esc(v.error)}</failure>`:''}</testcase>`).join('')}</testsuite>`);
 await browser?.close();await server?.close();console.log(JSON.stringify({results,errors}));
}})();
