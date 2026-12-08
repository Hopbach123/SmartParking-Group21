/* Browser business operations + actual Wokwi UI action queue; no MQTT publishes. */
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {randomUUID} = require('node:crypto');
const {readSnapshot}=require('./sql-reader.cjs');
const option = key => process.argv[process.argv.indexOf('--'+key)+1];
if (!process.argv.includes('--run') || !process.argv.includes('--out') || !process.argv.includes('--observer')) {
 console.error('node tests/e2e/runner.cjs --run RUN --out NEW_DIRECTORY --observer RECORDER_DIRECTORY --suite smoke|main [--rounds 3]');
 process.exit(2);
}
const out = path.resolve(option('out'));
fs.mkdirSync(out,{recursive:false});
const recorder = path.resolve(option('observer'));
const suite = process.argv.includes('--suite') ? option('suite') : 'smoke';
const rounds = process.argv.includes('--rounds') ? Number(option('rounds')) : 3;
const anprMode=process.argv.includes('--anpr');
const users = JSON.parse(fs.readFileSync(path.join(process.env.TEMP,'spv3-demo-'+option('run'),'demo-users.secret.json')));
// Prefer the declared local dependency. An explicit module path also supports
// a preinstalled tool cache without depending on one Windows user's TEMP path.
function browserModule() {
 if(process.env.SPV3_PLAYWRIGHT_MODULE)return require(process.env.SPV3_PLAYWRIGHT_MODULE);
 try{return require('playwright-core');}
 catch(error){
  if(error.code!=='MODULE_NOT_FOUND')throw error;
  const existing=path.join(process.env.TEMP||'', 'spv3-browser-tools/node_modules/playwright-core');
  if(fs.existsSync(existing))return require(existing);
  throw Error('Install tests/e2e dependencies or set SPV3_PLAYWRIGHT_MODULE to an installed playwright-core module.');
 }
}
const {chromium} = browserModule();
const results = [], errors = [], network = [];
let page, browser, context, activeCase = null, accessToken = null;
const now = () => new Date().toISOString();
const log = (phase,details={}) => {
 const row={at:now(),phase,...details};
 fs.appendFileSync(path.join(out,'steps.ndjson'),JSON.stringify(row)+'\n');
 console.log(JSON.stringify(row));
};
const sql = () => readSnapshot(path.join(recorder,'current.json'));
const rows = table => sql()[table] || [];
const wait = async (check, label, timeout=45000) => {
 const until=performance.now()+timeout;
 while(performance.now()<until){if(await check())return;await new Promise(r=>setTimeout(r,100));}
 throw Error('Timed out: '+label);
};
async function test(id,body,layer='WOKWI+BROWSER E2E') {
 const monotonicStart=performance.now();
 activeCase={id,layer,started_at:now(),status:'RUNNING'};log('CASE_START',{id});
 try {await body();activeCase.status='PASS';}
 catch(error){activeCase.status='FAIL';activeCase.error=error.message;process.exitCode=1;throw error;}
 finally {
  activeCase.finished_at=now();activeCase.duration_seconds=(performance.now()-monotonicStart)/1000;results.push(activeCase);
  if(page&&!page.isClosed())await page.screenshot({path:path.join(out,id+'.png'),fullPage:true,mask:[page.locator('.claim-qr')]}).catch(()=>{});
  fs.writeFileSync(path.join(out,'checkpoint.json'),JSON.stringify({run:option('run'),suite,results},null,2));
  log('CASE_END',activeCase);activeCase=null;
 }
}
async function physical(control,value) {
 const id=randomUUID();
 const request={id,at:now(),test:activeCase?.id,control,value,adapter:'ACTUAL_WOKWI_UI_REQUIRED'};
 fs.writeFileSync(path.join(out,'pending-action.json'),JSON.stringify(request,null,2));
 log('WOKWI_ACTION_REQUEST',request);
 await wait(()=>fs.existsSync(path.join(out,'acks',id+'.json')),'actual UI action '+control,600000);
 // Windows PowerShell may emit a UTF-8 BOM in a local driver acknowledgement.
 const ack=JSON.parse(fs.readFileSync(path.join(out,'acks',id+'.json'),'utf8').replace(/^\uFEFF/,''));
 assert.equal(ack.id,id);assert.equal(ack.status,'DELIVERED');
 fs.appendFileSync(path.join(out,'wokwi-actions.ndjson'),JSON.stringify({...request,ack})+'\n');
 fs.unlinkSync(path.join(out,'pending-action.json'));
}
async function parking() {return page.evaluate(()=>window.__qaParking);}
async function extension() {return page.evaluate(()=>window.__qaExtension);}
async function ready() {
 await wait(async()=>{
  const p=await parking();return p?.connection?.synchronized && p.connection.device==='ONLINE';
 },'actual synchronized parking snapshot',60000);
 await wait(async()=>!!(await extension())?.pool_cards,'extension websocket snapshot');
}
async function login(role) {
 page=await context.newPage();page.setDefaultTimeout(15000);
 page.on('pageerror',e=>errors.push({at:now(),message:e.message}));
 page.on('response',r=>{
  const u=new URL(r.url());if(!u.pathname.startsWith('/api/'))return;
  const record={at:now(),method:r.request().method(),path:u.pathname,status:r.status()};
  network.push(record);fs.appendFileSync(path.join(out,'network.ndjson'),JSON.stringify(record)+'\n');
 });
 await page.addInitScript(()=>{
  const Native=window.WebSocket;
  window.__qaParking=null;window.__qaExtension=null;window.__qaSockets=[];
  window.WebSocket=class extends Native {
   constructor(...args){super(...args);window.__qaSockets.push({path:new URL(args[0],location.href).pathname});
    window.__qaCloseAppSockets=()=>{for(const ws of [...(window.__qaLiveSockets||[])])if(ws.protocol.startsWith('smartparking.'))ws.close()};
    (window.__qaLiveSockets||=[]).push(this);
    this.addEventListener('message',event=>{try{const d=JSON.parse(event.data);
     if(d.type==='parking.snapshot')window.__qaParking=d.data;
     else if(d.schema_version==='qr-rfid-arrival/1')window.__qaExtension=d;
    }catch{}});
   }
  };
 });
 await page.goto('http://127.0.0.1:5175/');
 await page.locator('input[autocomplete=username]').fill(users[role].username);
 await page.locator('input[autocomplete=current-password]').fill(users[role].password);
 const response=page.waitForResponse(r=>r.url().endsWith('/api/v3/auth/login'));
 await page.locator('form.login-card button.primary').click();
 const loggedIn=await response;assert.equal(loggedIn.status(),200);
 accessToken=(await loggedIn.json()).access_token;
 await ready();
}
async function gate(gate,state) {
 await wait(()=>rows('sp_v3.gate_devices').some(g=>g.gate_id===gate&&g.state===state),gate+' '+state);
}
async function card(label,state) {
 await wait(async()=>(await extension()).pool_cards.some(c=>c.label===label&&c.state===state),label+' '+state);
}
const latestSession = plate => rows('sp_v3.parking_sessions').find(s=>s.plate_normalized===plate);
const authorizedCommands=new Map();
const latestOpen = (sid,gateName) => rows('sp_v3.gate_commands').filter(c=>c.session_id===sid&&c.gate_id===gateName&&c.action==='OPEN').sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at))[0];
async function verifyPassageGuide(gateName,session) {
 if(!process.argv.includes('--check-passage-guide'))return;
 const guide=page.getByTestId('passage-guide-'+gateName);
 await wait(async()=>/Qua cổng ngay/.test(await guide.innerText().catch(()=>'')),'OPEN ACK guidance visible',3000);
 const text=await guide.innerText();
 assert.match(text,/còn khoảng (?:[1-9]|[12][0-9]|30) giây/);
 const command=latestOpen(session.session_id,gateName);
 assert(command&&command.ack_at&&command.state==='CONFIRMED');
 log('REAL_ACK_PASSAGE_GUIDE',{session_id:session.session_id,gate:gateName,command_id:command.command_id,ack_at:command.ack_at,text});
 await page.screenshot({path:path.join(out,session.plate+'-'+gateName+'-open-guide.png'),fullPage:true,mask:[page.locator('.claim-qr')]});
}
async function crossing(gateName,session) {
 const commandId=authorizedCommands.get(session.session_id+'/'+gateName);assert(commandId,'Requires command ID returned by this authorization');
 await wait(()=>rows('sp_v3.gate_commands').some(c=>c.command_id===commandId),'current command visible in SQL',3000);
 const opened=rows('sp_v3.gate_commands').find(c=>c.command_id===commandId);assert(opened);
 await wait(()=>rows('sp_v3.session_evidence').some(e=>e.command_id===opened.command_id&&e.gate_id===gateName&&e.kind==='OPEN_ACK'),gateName+' OPEN_ACK',7000);
 log('REAL_OPEN_ACK',{gate:gateName,session_id:session.session_id});
 await verifyPassageGuide(gateName,session);
 await physical(gateName+'_PRESENCE','ON');
 await wait(()=>rows('sp_v3.session_evidence').some(e=>e.command_id===opened.command_id&&e.gate_id===gateName&&e.kind==='ENTERED'),gateName+' ENTERED',7000);
 await physical(gateName+'_PRESENCE','OFF');
 await gate(gateName,'CLOSED');
 await wait(()=>rows('sp_v3.gate_devices').some(g=>g.gate_id===gateName&&!g.owner_session_id),gateName+' owner released');
 await physical(gateName+'_ARRIVAL','OFF');
}
async function arrive(gateName,label) {
 const panel=page.locator('#arrival-'+gateName);
 // Select the actual built-in card before starting the real arrival TTL.
 // The desktop driver must close the reader popup without TAP for this action.
 await physical(gateName+'_SELECT_CARD',label);
 for(let attempt=0;attempt<2;attempt++){
  await physical(gateName+'_ARRIVAL','ON');
  await panel.getByText('Chờ quẹt thẻ',{exact:true}).waitFor();
  await physical(gateName+'_RFID',label);
  try{
   await panel.getByText('Chờ xác nhận',{exact:true}).waitFor();
   assert((await panel.innerText()).includes(label));return panel;
  }catch(error){
   const arrivals=(await extension()).arrivals.filter(a=>a.gate_id===gateName);
   // A slow external desktop driver can exceed the real 60-second arrival TTL.
   // Restart using actual OFF/ON + TAP; never reuse an expired read or extend TTL.
   if(attempt||!arrivals.some(a=>Date.parse(a.expires_at)<Date.now()))throw error;
   log('ARRIVAL_EXPIRED_DURING_DESKTOP_ACTION',{gate:gateName,attempt});
   await physical(gateName+'_ARRIVAL','OFF');
  }
 }
}
async function recognizePlate(panel,gateName,plate){
 const region=panel.getByTestId('anpr-'+gateName);
 if(!await region.evaluate(e=>e.open))await region.locator(':scope > summary').click();
 await region.getByLabel('Cách nhập biển số').selectOption('SAMPLE');
 await region.getByText('Nhận diện sẵn sàng',{exact:true}).waitFor();
 await region.getByLabel('Biển số tạo ảnh',{exact:true}).fill(plate);
 await region.locator('.anpr-settings > summary').click();
 await region.getByLabel('Bố cục',{exact:true}).selectOption(plate.length===9?'MOTORCYCLE':'CAR');await page.keyboard.press('Escape');
 await region.getByRole('button',{name:'Tạo ảnh mẫu',exact:true}).click();
 const response=page.waitForResponse(r=>/\/anpr\/v1\/arrivals\/[^/]+\/recognitions$/.test(r.url()));
 await region.getByRole('button',{name:'Đọc biển số',exact:true}).click();
 const r=await response;assert.equal(r.status(),202);const value=await r.json();
 assert.equal(value.plate_normalized,plate);assert.equal(value.usable,true);assert.equal(value.image_source,'SIMULATED_IMAGE');
 assert.equal(await panel.locator(':scope > form').getByLabel(gateName==='ENTRY'?'Biển số xe':'Biển số đã đối chiếu',{exact:true}).inputValue(),plate,'Plate must be filled from real OCR');
 log('ACTUAL_OCR_BOUND_TO_ARRIVAL',{recognition_id:value.recognition_id,arrival_id:value.arrival_id,image_sha256:value.image_sha256,gate:gateName,plate,confidence:value.confidence});
 return value;
}
async function selectManual(panel,gateName){
 const region=panel.getByTestId('anpr-'+gateName);
 if(!await region.evaluate(e=>e.open))await region.locator(':scope > summary').click();
 await region.getByLabel('Cách nhập biển số').selectOption('MANUAL');
}
async function authorize(panel,gateName,plate) {
 sql(); // Prove observer liveness before the irreversible OPEN workflow.
 const form=panel.locator(':scope > form');
 if(anprMode)await recognizePlate(panel,gateName,plate);
 else {await selectManual(panel,gateName);await form.getByLabel(gateName==='ENTRY'?'Biển số xe':'Biển số đã đối chiếu',{exact:true}).fill(plate)}
 const response=page.waitForResponse(r=>/\/arrivals\/[^/]+\/authorize$/.test(r.url())&&r.request().method()==='POST');
 await form.getByRole('button',{name:gateName==='ENTRY'?'Cấp thẻ & cho vào':'Xác nhận xe ra',exact:true}).click({clickCount:gateName==='ENTRY'&&process.argv.includes('--double-click-entry')?2:1});
 const r=await response;assert.equal(r.status(),202,JSON.stringify(await r.json()));
 const body=await r.json();authorizedCommands.set(body.session_id+'/'+gateName,body.command_id);return body;
}
async function enter(label,plate,park=true,cross=crossing) {
 const panel=await arrive('ENTRY',label);
 const response=await authorize(panel,'ENTRY',plate);
 const session={session_id:response.session_id,slot_id:response.assigned_slot,plate,label};
 log('SESSION_CREATED',session);
 await cross('ENTRY',session);
 if(park){await physical(session.slot_id,'ON');
  await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===session.session_id&&s.state==='ACTIVE'),'session ACTIVE');
 } else {
  await wait(async()=>(await extension()).sessions.some(s=>s.session_id===session.session_id&&s.stage==='INSIDE_WAITING_SLOT'),'inside waiting slot');
 }
 await card(label,'IN_USE');return session;
}
async function depart(session) {
 await physical(session.slot_id,'OFF');
 await wait(async()=>{
  const p=await parking();return p.slots.some(s=>s.slot_id===session.slot_id&&s.occupancy==='EMPTY'&&s.reserved_by===session.session_id);
 },'departure EMPTY keeps reservation');
 assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===session.session_id).state,'ACTIVE');
 await card(session.label,'IN_USE');
}
async function exit(session,{wrongPlate=false,cross=crossing}={}) {
 const panel=await arrive('EXIT',session.label);
 if(wrongPlate){
  let wrongJob;
  if(anprMode)wrongJob=await recognizePlate(panel,'EXIT','99A99999');
  else {await selectManual(panel,'EXIT');await panel.getByLabel('Biển số đã đối chiếu',{exact:true}).fill('WRONG999')}
  const before=rows('sp_v3.gate_commands').length;
  if(!anprMode)await panel.getByRole('button',{name:'Xác nhận xe ra',exact:true}).click();
  const warning=page.getByRole('alertdialog',{name:'Biển số không khớp'});await warning.waitFor();
  assert(await warning.getByText(session.plate,{exact:true}).isVisible());
  await warning.getByRole('button',{name:'Kiểm tra lại',exact:true}).click();
  assert.equal(rows('sp_v3.gate_commands').length,before);
  // Independently bypass the UI warning with a deliberately wrong plate to
  // verify server denial. This never publishes an MQTT command or device event.
  const a=(await extension()).arrivals.find(a=>a.gate_id==='EXIT'&&a.state==='READY_FOR_REVIEW'&&a.present);
  const badPlate=anprMode?'99A99999':'WRONG999';assert.notEqual(badPlate,session.plate);
  const data={request_id:randomUUID(),expected_revision:a.revision,selected_read_event_id:a.selected_read_event_id,confirmed_plate:badPlate,...(wrongJob?{recognition_id:wrongJob.recognition_id,correction_reason:''}:{})};
  const origin=new URL(page.url()).origin;
  const denial=await page.request.post(origin+(wrongJob?'/api/v3-ext/anpr/v1':'/api/v3-ext/qr-rfid/v1')+'/arrivals/'+a.arrival_id+'/authorize',{headers:{Authorization:'Bearer '+accessToken},data});
  // extension_api maps this documented domain conflict to 409 (not legacy API 403).
  assert.equal(denial.status(),409);
  assert.equal((await denial.json()).error.code,'CARD_OR_PLATE_MISMATCH');
  assert.equal(rows('sp_v3.gate_commands').length,before);
  log('WRONG_PLATE_DENIED_NO_COMMAND');
 }
 const result=await authorize(panel,'EXIT',session.plate);assert.equal(result.session_id,session.session_id);
 await cross('EXIT',session);
 await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===session.session_id&&s.state==='COMPLETED'),'COMPLETED');
 await card(session.label,'RETURN_PENDING');
 const commands=rows('sp_v3.gate_commands').filter(c=>c.session_id===session.session_id);
 assert.equal(commands.length,4);assert(commands.every(c=>c.state==='CONFIRMED'&&c.dispatch_state==='ACKED'));
 const box=rows('sp_v3.outbox').filter(o=>commands.some(c=>c.command_id===o.command_id));
 assert.equal(box.length,4);assert(box.every(o=>o.state==='ACKED'));
 log('COMPLETED_CONFIRMED',{session_id:session.session_id,commands:commands.map(c=>({gate:c.gate_id,action:c.action,state:c.state}))});
}
async function returnCard(session) {
 const li=page.locator('.rfid-card-list > li').filter({has:page.getByText(session.label,{exact:true})});
 const history=page.waitForResponse(r=>/\/cards\/[^/]+\/history$/.test(r.url()));
 await li.getByRole('button',{name:'Lịch sử',exact:true}).click();
 assert((await (await history).json()).sessions.some(s=>s.session_id===session.session_id&&s.state==='COMPLETED'));
 await li.getByRole('button',{name:'Xác nhận đã nhận thẻ',exact:true}).click();await card(session.label,'AVAILABLE');
}
async function mainRound(round) {
 const suffix=round===1?'':String(round);
 const plates=anprMode?[`51A${10000+round*10+1}`,`59B${100000+round*10+2}`,`30F${10000+round*10+3}`]:['DEMO101'+suffix,'DEMO202'+suffix,'DEMO303'+suffix];
 let a,b,c;
 await test('R'+round+'-TC-MAIN-01',async()=>{a=await enter('Blue',plates[0])});
 await test('R'+round+'-TC-MAIN-02',async()=>{b=await enter('Green',plates[1]);assert.notEqual(a.slot_id,b.slot_id)});
 await test('R'+round+'-TC-MAIN-03',async()=>{
  const p=await parking(),e=await extension();assert.equal(p.available,2);
  assert.equal(p.slots.filter(s=>s.occupancy==='OCCUPIED').length,2);
  assert.equal(p.slots.filter(s=>s.reserved_by).length,2);
  assert.equal(e.sessions.filter(s=>s.state==='ACTIVE').length,2);
  assert.equal(e.pool_cards.filter(c=>c.state==='IN_USE').length,2);
 });
 await test('R'+round+'-TC-MAIN-04',async()=>{await depart(a);assert.equal((await parking()).available,2)});
 await test('R'+round+'-TC-MAIN-05-06',()=>exit(a,{wrongPlate:true}));
 await test('R'+round+'-TC-MAIN-07',()=>returnCard(a));
 await test('R'+round+'-TC-MAIN-08',async()=>{c=await enter('Blue',plates[2]);assert.notEqual(c.session_id,a.session_id);await depart(c);await exit(c);await returnCard(c)});
 await test('R'+round+'-TC-MAIN-09',async()=>{await depart(b);await exit(b);await returnCard(b);
  await wait(async()=>(await parking()).available===4,'four available');
  assert.equal(rows('sp_v3.parking_sessions').filter(s=>!['COMPLETED','CANCELLED'].includes(s.state)).length,0);
 });
}
async function activeSessionExit() {
 assert(process.argv.includes('--session'),'Explicit existing session ID required');
 const held=rows('sp_v3.parking_sessions').find(s=>s.session_id===option('session')&&s.state==='ACTIVE');assert(held);
 const inventory=(await extension()).pool_cards.find(c=>c.card_id===held.card_id&&c.state==='IN_USE');assert(inventory&&['Blue','Green'].includes(inventory.label));
 const session={session_id:held.session_id,slot_id:held.slot_id,plate:held.plate_normalized,label:inventory.label};
 await test('EXISTING-ACTIVE-EXIT-AND-RETURN',async()=>{
  if((await parking()).slots.some(p=>p.slot_id===held.slot_id&&p.occupancy==='OCCUPIED'))await depart(session);
  else assert(rows('sp_v3_ext.slot_departures').some(d=>d.session_id===held.session_id&&!d.invalidated_at),'Requires real current departure evidence');
  await physical('EXIT_ARRIVAL','OFF');await exit(session);await returnCard(session);
 });
}
async function resumeFirstRound(checkpoint) {
 assert.equal(checkpoint.run,option('run'));
 const passed=new Set(checkpoint.results.filter(r=>r.status==='PASS').map(r=>r.id));
 const afterFirstOnly=process.argv.includes('--resume-first-entry');
 if(afterFirstOnly){
  assert(passed.has('R1-TC-MAIN-01'),'First ENTRY checkpoint was not verified');
  const old=latestSession('DEMO101');
  assert(old&&old.state==='ACTIVE','Recover the existing ACTIVE session through the normal UI first');
  assert.equal(rows('sp_v3.parking_sessions').filter(s=>!['COMPLETED','CANCELLED'].includes(s.state)).length,1);
  assert(rows('sp_v3.gate_devices').every(g=>g.state==='CLOSED'&&!g.owner_session_id));
  assert((await parking()).slots.some(s=>s.slot_id===old.slot_id&&s.occupancy==='OCCUPIED'&&s.trusted&&s.reserved_by===old.session_id));
  await card('Green','AVAILABLE');
  const a={session_id:old.session_id,slot_id:old.slot_id,plate:'DEMO101',label:'Blue'};
  log('CHECKPOINT_VALIDATED_AFTER_RECOVERY',{source:option('resume-first-entry'),session_id:a.session_id});
  let b;
  await test('R1-TC-MAIN-02',async()=>{b=await enter('Green','DEMO202');assert.notEqual(a.slot_id,b.slot_id)});
  await test('R1-TC-MAIN-03',async()=>{
   const p=await parking(),e=await extension();assert.equal(p.available,2);
   assert.equal(p.slots.filter(s=>s.occupancy==='OCCUPIED').length,2);
   assert.equal(p.slots.filter(s=>s.reserved_by).length,2);
   assert.equal(e.sessions.filter(s=>s.state==='ACTIVE').length,2);
   assert.equal(e.pool_cards.filter(c=>c.state==='IN_USE').length,2);
  });
  await test('R1-TC-MAIN-04',async()=>{await depart(a);assert.equal((await parking()).available,2)});
  await test('R1-TC-MAIN-05-06',()=>exit(a,{wrongPlate:true}));
  await test('R1-TC-MAIN-07',()=>returnCard(a));
  await test('R1-TC-MAIN-08',async()=>{const c=await enter('Blue','DEMO303');await depart(c);await exit(c);await returnCard(c)});
  await test('R1-TC-MAIN-09',async()=>{await depart(b);await exit(b);await returnCard(b);assert.equal((await parking()).available,4)});
  return;
 }
 for(const id of ['R1-TC-MAIN-01','R1-TC-MAIN-02','R1-TC-MAIN-03','R1-TC-MAIN-04'])assert(passed.has(id),'Unsupported checkpoint '+id);
 const a=latestSession('DEMO101'),b=latestSession('DEMO202');
 assert(a&&b&&a.state==='ACTIVE'&&b.state==='ACTIVE');
 const first={session_id:a.session_id,slot_id:a.slot_id,plate:'DEMO101',label:'Blue'};
 const second={session_id:b.session_id,slot_id:b.slot_id,plate:'DEMO202',label:'Green'};
 const p=await parking();assert(p.slots.some(s=>s.slot_id===a.slot_id&&s.occupancy==='EMPTY'&&s.reserved_by===a.session_id));
 assert(p.slots.some(s=>s.slot_id===b.slot_id&&s.occupancy==='OCCUPIED'&&s.reserved_by===b.session_id));
 log('CHECKPOINT_VALIDATED',{source:option('resume-checkpoint'),a:a.session_id,b:b.session_id});
 await physical('EXIT_ARRIVAL','OFF');
 await test('R1-TC-MAIN-05-06',()=>exit(first,{wrongPlate:true}));
 await test('R1-TC-MAIN-07',()=>returnCard(first));
 await test('R1-TC-MAIN-08',async()=>{const c=await enter('Blue','DEMO303');await depart(c);await exit(c);await returnCard(c)});
 await test('R1-TC-MAIN-09',async()=>{await depart(second);await exit(second);await returnCard(second);assert.equal((await parking()).available,4)});
}
async function smoke() {
 const count=rows('sp_v3.gate_commands').length;
 await test('TC-UI-01',async()=>{
  for(const name of ['Lượt gửi xe','Cảnh báo','Thông tin dự án','Tổng quan']){
   await page.getByRole('button',{name:new RegExp('^'+name)}).click();
   await page.waitForTimeout(300);
   await page.screenshot({path:path.join(out,'page-'+name+'.png'),fullPage:true});
  }
  assert.equal((await parking()).slots.length,4);assert.equal((await parking()).gates.length,2);
  assert.equal(await page.evaluate(()=>window.__qaSockets.filter(s=>s.path.startsWith('/ws/v3')).length),2);
  assert.equal(rows('sp_v3.gate_commands').length,count);assert.deepEqual(errors,[]);
 },'BROWSER E2E + READ_ONLY_SQL');
 await test('TC-UI-02',async()=>{
  for(const width of [1920,1440,1024,768,390,320]){
   await page.setViewportSize({width,height:1000});await page.waitForTimeout(350);
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),width+' horizontal overflow');
   await page.screenshot({path:path.join(out,'viewport-'+width+'.png'),fullPage:true});
  }
  await page.keyboard.press('Tab');assert(await page.evaluate(()=>document.activeElement!==document.body));
  await page.setViewportSize({width:1440,height:1000});
 },'BROWSER E2E');
}
async function securityAndStream() {
 await test('TC-UI-03',async()=>{
  const origin='http://127.0.0.1:5175';
  assert.equal((await page.request.get(origin+'/api/v3/admin/overview')).status(),401);
  assert.equal((await page.request.get(origin+'/api/v3/admin/overview',{headers:{Authorization:'Bearer '+accessToken}})).status(),200);
  assert.equal(await page.getByText('Đăng ký thẻ từ đầu đọc',{exact:true}).count(),1);
  await page.close();await login('OPERATOR');
  assert.equal(await page.getByText('Đăng ký thẻ từ đầu đọc',{exact:true}).count(),0);
  assert.equal(await page.getByText('Thẻ cá nhân và mã QR',{exact:true}).count(),0);
  assert.equal((await page.request.get(origin+'/api/v3/admin/overview',{headers:{Authorization:'Bearer '+accessToken}})).status(),403);
  const negative=await page.request.post(origin+'/api/v3-ext/qr-rfid/v1/cards/challenges',{
   headers:{Authorization:'Bearer '+accessToken},data:{reader_id:'rfid-exit',label:'FORBIDDEN'}});
  assert.equal(negative.status(),403);
  log('BACKEND_RBAC_NEGATIVE',{layer:'REST',anonymous:401,operatorAdminOverview:403,operatorCardRegistration:403});
 },'BROWSER + REST negative authorization');
 await test('TC-FAULT-06',async()=>{
  const commands=rows('sp_v3.gate_commands').length;
  await page.evaluate(()=>{window.__qaParking=null;window.__qaExtension=null;window.__qaCloseAppSockets()});
  log('APP_SOCKETS_CLOSED_WITHOUT_TOUCHING_VITE_HMR');
  await page.getByText('Chưa đồng bộ',{exact:true}).waitFor();
  const buttons=page.locator('#arrival-ENTRY button.primary,#arrival-EXIT button.primary');
  for(let i=0;i<await buttons.count();i++)assert(await buttons.nth(i).isDisabled());
  await ready();
  assert.equal(rows('sp_v3.gate_commands').length,commands);
  log('ACTUAL_WEBSOCKET_RECONNECT',{freshParkingSnapshot:true,freshExtensionSnapshot:true,noCommandsAdded:true});
 },'BROWSER E2E + read-only SQL');
}
async function register(label) {
 const current=(await extension()).pool_cards.find(c=>c.label===label);
 if(current){assert.equal(current.state,'AVAILABLE');log('REGISTRATION_PRECONDITION_ALREADY_SATISFIED',{label,card_id:current.card_id});return;}
 await page.locator('.sidebar nav').getByRole('button',{name:'Thẻ & QR',exact:true}).click();
 await physical(label==='Blue'?'ENTRY_SELECT_CARD':'EXIT_SELECT_CARD',label);
 const inventory=page.locator('#rfid-inventory');
 const details=inventory.locator(':scope > details').first();
 if(await details.getAttribute('open')===null)await details.locator(':scope > summary').click();
 const form=details.locator('form');
 await form.getByLabel('Nhãn thẻ',{exact:true}).fill(label);
 await form.getByRole('combobox').selectOption(label==='Blue'?'rfid-entry':'rfid-exit');
 await form.getByRole('button',{name:'Chờ quẹt thẻ',exact:true}).click();
 await details.getByRole('status').filter({hasText:'đã sẵn sàng'}).waitFor();
 await physical(label==='Blue'?'ENTRY_RFID':'EXIT_RFID',label);
 await details.getByRole('button',{name:/^Đăng ký thẻ /}).click();
 await card(label,'AVAILABLE');
 await page.locator('.sidebar nav').getByRole('button',{name:'Tổng quan',exact:true}).click();
}
async function qrRegression() {
 await page.locator('.sidebar nav').getByRole('button',{name:'Thẻ & QR',exact:true}).click();
 const details=page.locator('details.enrollment-form');
 const duplicate=process.argv.includes('--duplicate-card')?option('duplicate-card'):null;
 let eid;
 await test('TC-QR-01',async()=>{
  await details.locator('summary').click();
  if(process.argv.includes('--resume-enrollment')){
   eid=option('resume-enrollment');
   assert((await extension()).enrollments.some(e=>e.enrollment_id===eid&&e.state==='CLAIMED'&&Date.parse(e.expires_at)>Date.now()));
   await details.locator('select').filter({has:page.locator('option[value="'+eid+'"]')}).selectOption(eid);
   log('RESUMED_ACTUAL_CLAIMED_ENROLLMENT',{enrollment_id:eid});return;
  }
  await details.getByLabel('Nhãn thẻ',{exact:true}).fill(duplicate?'PERSONAL-DUPLICATE-E2E':'PERSONAL-YELLOW-E2E');
  await details.getByLabel('Biển số',{exact:true}).fill(duplicate?'DEMOPQR02':'DEMOPQR01');
  await details.getByLabel('Địa chỉ app điện thoại truy cập được',{exact:true}).fill('http://127.0.0.1:5175');
  const created=page.waitForResponse(r=>r.url().endsWith('/enrollments')&&r.request().method()==='POST');
  await details.getByRole('button',{name:'Tạo QR nhận thẻ',exact:true}).click();
  const response=await created;assert.equal(response.status(),200);
  const enrollment=await response.json();eid=enrollment.enrollment_id;
  // Read the QR target from the normal create response only in memory.
  // The separate context performs the same claim button as a phone browser.
  const guest=await browser.newContext();const phone=await guest.newPage();
  await phone.goto('http://127.0.0.1:5175/#claim='+new URLSearchParams({id:eid,token:enrollment.claim_token}));
  await phone.getByRole('button',{name:'Xác nhận nhận thẻ',exact:true}).click();
  await phone.getByRole('status').filter({hasText:'Đã nhận.'}).waitFor();
  await guest.close();enrollment.claim_token=null;
  await wait(async()=>(await extension()).enrollments.some(e=>e.enrollment_id===eid&&e.state==='CLAIMED'),'CLAIMED');
  log('QR_CLAIM_SEPARATE_BROWSER',{enrollment_id:eid,layer:'BROWSER; no physical phone assertion'});
 },'BROWSER');
 await test(duplicate?'TC-QR-03':'TC-QR-02',async()=>{
  await details.getByLabel('Reader liên kết',{exact:true}).selectOption('rfid-exit');
  await details.getByRole('button',{name:'Chờ quẹt thẻ',exact:true}).click();
  await details.getByRole('status').filter({hasText:'đã xác nhận. TAP thẻ ngay.'}).waitFor();
  const before=rows('sp_v3_ext.rfid_bindings').length;
  await physical('EXIT_RFID',duplicate||'Yellow');
  const response=page.waitForResponse(r=>/\/enrollments\/[^/]+\/bind$/.test(r.url()));
  await details.getByRole('button',{name:/^Xác nhận liên kết /}).click();
  const bound=await response;
  if(duplicate){
   assert.equal(bound.status(),409);assert.equal((await bound.json()).error.code,'RFID_ALREADY_BOUND');
   await page.getByRole('alert').filter({hasText:'UID này đã được đăng ký'}).waitFor();
   assert.equal(rows('sp_v3_ext.rfid_bindings').length,before);
  }else{
   assert.equal(bound.status(),200);
   await wait(async()=>(await extension()).enrollments.some(e=>e.enrollment_id===eid&&e.state==='BOUND'),'BOUND');
  }
  // The token is now consumed; final screenshots/video cannot expose a usable claim.
 },'WOKWI+BROWSER');
}
async function recoveryHold() {
 await test('TC-RECOVERY-HOLD',async()=>{
  const held=rows('sp_v3.parking_sessions').find(s=>s.state==='RECOVERY'&&s.recovery_from_state==='ENTRY_PENDING');
  assert(held,'This scenario requires a real incomplete ENTRY in the selected test DB');
  const gateBefore=rows('sp_v3.gate_devices').map(g=>({gate:g.gate_id,owner:g.owner_session_id}));
  const count=rows('sp_v3.gate_commands').length;
  const details=page.locator('details.rfid-exceptions').filter({has:page.getByText('Điều chỉnh ô và phục hồi phiên',{exact:true})});
  await details.locator('summary').click();
  await details.getByRole('combobox').selectOption(held.session_id);
  await details.getByLabel('Biển số đã đối chiếu',{exact:true}).fill(held.plate_raw);
  await details.getByLabel('Lý do xác minh',{exact:true}).fill('E2E: thiếu passage/CLOSE; giữ tài nguyên để đối chiếu, không suy diễn từ sensor CLEAR.');
  const response=page.waitForResponse(r=>/\/sessions\/[^/]+\/review$/.test(r.url()));
  await details.getByRole('button',{name:'Ghi nhận và giữ phiên',exact:true}).click();
  assert.equal((await response).status(),200);
  await wait(()=>rows('sp_v3_ext.recovery_reviews').some(r=>r.session_id===held.session_id),'recovery audit');
  assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id).state,'RECOVERY');
  assert.deepEqual(rows('sp_v3.gate_devices').map(g=>({gate:g.gate_id,owner:g.owner_session_id})),gateBefore);
  assert.equal(rows('sp_v3.gate_commands').length,count);
  log('RECOVERY_HOLD_PRESERVED',{session_id:held.session_id,unchangedGateOwners:true,noNewCommands:true});
 },'BROWSER + READ_ONLY_POSTGRESQL; actual incomplete Wokwi session');
}
async function recoveryResume() {
 const held=rows('sp_v3.parking_sessions').find(s=>s.state==='RECOVERY'&&s.recovery_from_state==='ACTIVE');
 assert(held,'A real ACTIVE session interrupted by the previous runtime is required');
 const commands=rows('sp_v3.gate_commands').length;
 const details=page.locator('details.rfid-exceptions').filter({has:page.getByText('Điều chỉnh ô và phục hồi phiên',{exact:true})});
 await details.locator('summary').click();
 await details.getByRole('combobox').selectOption(held.session_id);
 await details.getByLabel('Biển số đã đối chiếu',{exact:true}).fill(held.plate_raw);
 await details.getByLabel('Lý do xác minh',{exact:true}).fill('Đối chiếu xe sau gián đoạn runtime; chỉ phục hồi khi sensor xác nhận đang đỗ đúng ô.');
 const submit=async()=>{
  const response=page.waitForResponse(r=>/\/sessions\/[^/]+\/review$/.test(r.url()));
  await details.getByRole('button',{name:'Xác nhận xe vẫn đỗ',exact:true}).click();return response;
 };
 await test('TC-RECOVERY-RESUME-REQUIRES-EVIDENCE',async()=>{
  assert((await parking()).slots.some(s=>s.slot_id===held.slot_id&&s.occupancy==='EMPTY'&&s.trusted));
  const response=await submit();assert.equal(response.status(),409);
  assert.equal((await response.json()).error.code,'RECOVERY_EVIDENCE_REQUIRED');
  assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id).state,'RECOVERY');
  assert.equal(rows('sp_v3.gate_commands').length,commands);
 });
 await test('TC-RECOVERY-RESUME-ACTUAL-SLOT',async()=>{
  await physical(held.slot_id,'ON');
  await wait(async()=>(await parking()).slots.some(s=>s.slot_id===held.slot_id&&s.occupancy==='OCCUPIED'&&s.trusted),'actual occupied observation');
  const response=await submit();assert.equal(response.status(),200);
  await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===held.session_id&&s.state==='ACTIVE'),'resumed ACTIVE');
  assert(rows('sp_v3_ext.recovery_reviews').some(r=>r.session_id===held.session_id&&r.outcome==='RESUME_ACTIVE'));
  assert.equal(rows('sp_v3.gate_commands').length,commands);
  assert((await parking()).slots.some(s=>s.slot_id===held.slot_id&&s.reserved_by===held.session_id));
  log('RECOVERY_RESUMED_WITH_ACTUAL_SLOT',{session_id:held.session_id,noCommandsAdded:true});
 });
}
async function noParkAndSafety() {
 assert.equal((await parking()).available,4);await card('Blue','AVAILABLE');
 let session;
 await test('TC-SAFE-02',async()=>{
  session=await enter('Blue','DEMO401',false,async(gateName,current)=>{
   await wait(()=>rows('sp_v3.session_evidence').some(e=>e.session_id===current.session_id&&e.gate_id===gateName&&e.kind==='OPEN_ACK'),'OPEN_ACK for safety test',7000);
   log('REAL_OPEN_ACK_SAFETY_WINDOW',{session_id:current.session_id});
   await verifyPassageGuide(gateName,current);
   await physical(gateName+'_PRESENCE','ON');
   await wait(()=>rows('sp_v3.session_evidence').some(e=>e.session_id===current.session_id&&e.kind==='ENTERED'),'ENTERED before obstruction',7000);
   await physical(gateName+'_SAFETY','ON');
   await physical(gateName+'_PRESENCE','OFF');
   // The real GPIO remains BLOCKED; an ACK alone must not permit CLOSE.
   await page.waitForTimeout(300);
   assert(rows('sp_v3.gate_devices').some(g=>g.gate_id===gateName&&g.state==='OPEN'));
   assert(!rows('sp_v3.gate_commands').some(c=>c.session_id===current.session_id&&c.action==='CLOSE'));
   assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===current.session_id).state,'ENTRY_PENDING');
   log('BLOCKED_PREVENTED_CLOSE',{session_id:current.session_id});
   await physical(gateName+'_SAFETY','OFF');
   await gate(gateName,'CLOSED');
   await wait(()=>rows('sp_v3.gate_devices').some(g=>g.gate_id===gateName&&!g.owner_session_id),'owner released after CLEAR');
   await physical(gateName+'_ARRIVAL','OFF');
  });
 });
 await test('TC-EX-01',async()=>{
  assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===session.session_id).state,'ENTRY_PENDING');
  assert((await parking()).slots.every(s=>s.occupancy==='EMPTY'&&s.trusted));
  assert(!rows('sp_v3.session_evidence').some(e=>e.session_id===session.session_id&&e.kind==='SLOT_OCCUPIED'));
  await exit(session);await returnCard(session);
  assert(!rows('sp_v3.session_evidence').some(e=>e.session_id===session.session_id&&e.kind==='SLOT_OCCUPIED'));
  assert.equal((await parking()).available,4);
  log('NO_PARK_COMPLETED_WITHOUT_SLOT_OCCUPIED',{session_id:session.session_id});
 });
}
async function gateSensorsBothDirections() {
 assert.equal((await parking()).available,4);await card('Blue','AVAILABLE');
 let session;
 await test('TC-ENTRY-PRESENCE-CLEAR-AUTO-CLOSE',async()=>{
  session=await enter('Blue','DEMO701');
  assert(rows('sp_v3.session_evidence').some(e=>e.session_id===session.session_id&&e.gate_id==='ENTRY'&&e.kind==='CLEARED'));
 });
 await test('TC-EXIT-SAFETY-BLOCKED-CLEAR-AUTO-CLOSE',async()=>{
  await depart(session);
  await exit(session,{cross:async(gateName,current)=>{
   await wait(()=>rows('sp_v3.session_evidence').some(e=>e.session_id===current.session_id&&e.gate_id===gateName&&e.kind==='OPEN_ACK'),'EXIT OPEN_ACK',7000);
   await verifyPassageGuide(gateName,current);
   await physical('EXIT_PRESENCE','ON');
   await wait(()=>rows('sp_v3.session_evidence').some(e=>e.session_id===current.session_id&&e.gate_id==='EXIT'&&e.kind==='ENTERED'),'EXIT ENTERED',7000);
   await physical('EXIT_SAFETY','ON');await physical('EXIT_PRESENCE','OFF');
   await page.waitForTimeout(300);
   assert(rows('sp_v3.gate_devices').some(g=>g.gate_id==='EXIT'&&g.state==='OPEN'));
   assert(!rows('sp_v3.gate_commands').some(c=>c.session_id===current.session_id&&c.gate_id==='EXIT'&&c.action==='CLOSE'));
   log('EXIT_BLOCKED_HELD_OPEN',{session_id:current.session_id});
   await physical('EXIT_SAFETY','OFF');await gate('EXIT','CLOSED');
   await wait(()=>rows('sp_v3.gate_devices').some(g=>g.gate_id==='EXIT'&&!g.owner_session_id),'EXIT owner released');
   await physical('EXIT_ARRIVAL','OFF');
  }});
  await returnCard(session);assert.equal((await parking()).available,4);
 });
 // Reverse the exercised sensor roles: ENTRY with obstruction; EXIT CLEAR.
 await noParkAndSafety();
}
async function idlePauseReconnect() {
 await test('TC-FAULT-01',async()=>{
  assert(rows('sp_v3.gate_devices').every(g=>g.state==='CLOSED'&&!g.owner_session_id));
  assert.equal(rows('sp_v3.parking_sessions').filter(s=>!['COMPLETED','CANCELLED'].includes(s.state)).length,0);
  const commands=rows('sp_v3.gate_commands').length;
  await physical('SIMULATOR_PAUSE','ON');
  await wait(async()=>{
   const p=await parking();return p.connection.device==='OFFLINE'&&p.slots.every(s=>s.occupancy==='UNKNOWN'&&!s.trusted);
  },'OFFLINE and four UNKNOWN after actual simulator pause',60000);
  for(const button of await page.locator('#arrival-ENTRY button.primary,#arrival-EXIT button.primary').all())assert(await button.isDisabled());
  assert.equal(rows('sp_v3.gate_commands').length,commands);
  log('PAUSED_ACTUAL_WOKWI_OFFLINE_UNKNOWN');
  await physical('SIMULATOR_PAUSE','OFF');
  await wait(async()=>{
   const p=await parking();return p.connection.synchronized&&p.connection.device==='ONLINE'&&p.slots.every(s=>s.occupancy==='EMPTY'&&s.trusted);
  },'fresh actual resync after simulator resume',90000);
  await gate('ENTRY','CLOSED');await gate('EXIT','CLOSED');
  assert.equal(rows('sp_v3.gate_commands').length,commands);
  log('RESUMED_WITHOUT_OPEN_REPLAY',{commandsUnchanged:true});
 });
}
async function verifiedMove(session,target) {
 const details=page.locator('details.rfid-exceptions').filter({has:page.getByText('Điều chỉnh ô và phục hồi phiên',{exact:true})});
 if(await details.getAttribute('open')===null)await details.locator('summary').click();
 await details.getByLabel(/^Phiên gửi xe/).selectOption(session.session_id);
 await details.getByLabel('Biển số đã đối chiếu',{exact:true}).fill(session.plate);
 await details.getByLabel(/^Ô xe đang đỗ/).selectOption(target);
 await details.getByLabel('Lý do xác minh',{exact:true}).fill('Nhân viên đối chiếu xe thực trên sơ đồ: ô cũ EMPTY, ô đích OCCUPIED, giữ nguyên thẻ và phiên.');
 const response=page.waitForResponse(r=>/\/sessions\/[^/]+\/review$/.test(r.url()));
 await details.getByRole('button',{name:'Xác nhận vị trí mới',exact:true}).click();
 assert.equal((await response).status(),200);
 await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===session.session_id&&s.slot_id===target&&s.state==='ACTIVE'),'verified move ACTIVE at target');
 assert(rows('sp_v3_ext.slot_moves').some(m=>m.session_id===session.session_id&&m.from_slot===session.slot_id&&m.to_slot===target));
 await card(session.label,'IN_USE');session.slot_id=target;
}
async function wrongSlotAndMove() {
 let session;
 if(process.argv.includes('--resume-wrong-slot')){
  const checkpoint=JSON.parse(fs.readFileSync(option('resume-wrong-slot')));
  assert.equal(checkpoint.run,option('run'));
  assert(checkpoint.results.some(r=>r.id==='TC-EX-08'&&r.status==='PASS'));
  const prior=latestSession('DEMO402');assert(prior&&prior.state==='ENTRY_PENDING');
  assert(rows('sp_v3.gate_devices').every(g=>g.state==='CLOSED'&&!g.owner_session_id));
  session={session_id:prior.session_id,slot_id:prior.slot_id,plate:'DEMO402',label:'Blue'};
  log('RESUMED_WRONG_SLOT_AFTER_LOCATOR_FAILURE',{session_id:session.session_id,checkpoint:option('resume-wrong-slot')});
 }else{
  assert.equal((await parking()).available,4);
  await test('TC-EX-08',async()=>{
  assert(process.argv.includes('--double-click-entry'),'This case requires a real browser double click');
  session=await enter('Blue','DEMO402',false);
  assert.equal(rows('sp_v3.gate_commands').filter(c=>c.session_id===session.session_id&&c.action==='OPEN').length,1);
  assert.equal(rows('sp_v3_ext.pool_assignments').filter(a=>a.session_id===session.session_id).length,1);
  log('DOUBLE_CLICK_ONE_ENTRY_EFFECT',{session_id:session.session_id});
  });
 }
 await test('TC-EX-02',async()=>{
  const p=await parking();
  const existing=p.slots.find(s=>s.slot_id!==session.slot_id&&s.occupancy==='OCCUPIED'&&s.trusted&&!s.reserved_by);
  const target=(existing||p.slots.find(s=>s.slot_id!==session.slot_id&&s.occupancy==='EMPTY'&&!s.reserved_by)).slot_id;
  if(!existing)await physical(target,'ON');
  await wait(async()=>(await parking()).slots.some(s=>s.slot_id===target&&s.occupancy==='OCCUPIED'&&s.trusted),'wrong physical slot OCCUPIED');
  const original=rows('sp_v3.parking_sessions').find(s=>s.session_id===session.session_id);
  assert.equal(original.state,'ENTRY_PENDING');assert.equal(original.slot_id,session.slot_id);
  assert((await parking()).slots.some(s=>s.slot_id===session.slot_id&&s.occupancy==='EMPTY'&&s.reserved_by===session.session_id));
  await wait(()=>rows('sp_v3.alerts').some(a=>a.code==='SENSOR_MISMATCH'&&a.entity_id===target),'wrong-slot alert');
  log('WRONG_SLOT_DID_NOT_ACTIVATE_OR_MOVE',{session_id:session.session_id,assigned:session.slot_id,observed:target});
  await verifiedMove(session,target);
 });
 await test('TC-EX-03',async()=>{
  const target=(await parking()).slots.find(s=>s.slot_id!==session.slot_id&&s.occupancy==='EMPTY'&&!s.reserved_by).slot_id;
  const count=rows('sp_v3.parking_sessions').length;
  await physical(session.slot_id,'OFF');await physical(target,'ON');
  await wait(async()=>{
   const p=await parking();return p.slots.some(s=>s.slot_id===session.slot_id&&s.occupancy==='EMPTY'&&s.trusted)&&p.slots.some(s=>s.slot_id===target&&s.occupancy==='OCCUPIED'&&s.trusted);
  },'both move observations fresh');
  await verifiedMove(session,target);
  assert.equal(rows('sp_v3.parking_sessions').length,count);
  assert.equal(rows('sp_v3_ext.pool_assignments').filter(a=>a.session_id===session.session_id).length,1);
  await depart(session);await exit(session);await returnCard(session);
  assert.equal((await parking()).available,4);
 });
}
async function inspectHeldPassage() {
 await test('TC-PASSAGE-EXPIRED-UI',async()=>{
  const held=rows('sp_v3.parking_sessions').find(s=>s.state==='RECOVERY'&&s.recovery_reason==='SESSION_EVIDENCE_TIMEOUT');
  assert(held,'Requires the real timed-out manual session');
  const gateBefore=rows('sp_v3.gate_devices').find(g=>g.owner_session_id===held.session_id);
  assert(gateBefore);const count=rows('sp_v3.gate_commands').length;
  const notice=page.getByTestId('passage-guide-'+gateBefore.gate_id);
  await notice.waitFor();assert.match(await notice.innerText(),/Cần phục hồi phiên/);
  // The redesigned gate has one work surface, with detailed safety evidence
  // in an accessible disclosure instead of a second mirrored warning panel.
  await notice.locator('.passage-help > summary').click();
  assert.match(await notice.innerText(),/RECOVERY/);
  assert.match(await notice.innerText(),/Đã quá hạn nhận bằng chứng qua cổng/);
  assert.match(await notice.innerText(),/có xe không xác nhận vùng thanh chắn đã trống/);
  const gatePanel=page.locator('#arrival-'+gateBefore.gate_id);
  assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id).state,'RECOVERY');
  assert.equal(rows('sp_v3.gate_commands').length,count);
  for(const width of [1440,1024,768,320]){
   await page.setViewportSize({width,height:1000});
   assert(await notice.isVisible());
   assert(await gatePanel.isVisible());
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   await page.screenshot({path:path.join(out,'recovery-'+width+'.png'),fullPage:true,mask:[page.locator('.claim-qr')]});
  }
  log('REAL_RECOVERY_EXPLICIT_NO_RELEASE',{session_id:held.session_id,gate:gateBefore.gate_id});
 });
}
async function gateRecoveryActual() {
 const held=rows('sp_v3.parking_sessions').find(s=>s.state==='RECOVERY'&&s.recovery_from_state==='ENTRY_PENDING');
 assert(held,'Requires the preserved incomplete ENTRY');
 const initialCommands=rows('sp_v3.gate_commands').length,initialEvidence=rows('sp_v3.session_evidence').length;
 const session={session_id:held.session_id,slot_id:held.slot_id,plate:held.plate_normalized,label:'Blue'};
 await physical('SIMULATOR_RESTART','NEW_FIRMWARE');
 await physical(held.slot_id,'ON');await ready();
 const details=page.locator('details.rfid-exceptions').filter({has:page.getByText('Điều chỉnh ô và phục hồi phiên',{exact:true})});
 await details.locator('summary').click();
 await details.getByRole('combobox').selectOption(held.session_id);
 await details.getByLabel('Biển số đã đối chiếu',{exact:true}).fill(held.plate_raw);
 const submit=async(reason)=>{
  await details.getByLabel('Lý do xác minh',{exact:true}).fill(reason);
  const review=details.getByRole('region',{name:'Phục hồi cổng vào quá hạn',exact:true});
  for(const checkbox of await review.getByRole('checkbox').all())await checkbox.check();
  const response=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/api/v3-ext/gate-recovery/v1/requests'));
  await review.getByRole('button',{name:'Kiểm tra an toàn và đóng ENTRY',exact:true}).click();
  const r=await response;assert.equal(r.status(),202,JSON.stringify(await r.json()));
  return (await r.json()).recovery_id;
 };
 await test('TC-RECOVERY-WOKWI-BLOCKED',async()=>{
  await physical('ENTRY_SAFETY','ON');
  const id=await submit('E2E: xe đã đỗ đúng ô; kiểm tra safety BLOCKED phải từ chối đóng.');
  await wait(()=>rows('sp_v3_ext.gate_recoveries').some(r=>r.recovery_id===id&&r.state==='ERROR'),'actual Wokwi rejects BLOCKED',15000);
  const review=rows('sp_v3_ext.gate_recoveries').find(r=>r.recovery_id===id);
  assert.equal(review.command_payload,null);assert.equal(review.closed_event_id,null);
  assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id).state,'RECOVERY');
  assert.equal(rows('sp_v3.gate_devices').find(g=>g.gate_id==='ENTRY').owner_session_id,held.session_id);
 });
 await test('TC-RECOVERY-WOKWI-CLOSE-ACK-ACTIVE',async()=>{
  await physical('ENTRY_SAFETY','OFF');
  const id=await submit('E2E: đối chiếu đúng xe tại ô được giữ và vùng thanh chắn trống; yêu cầu thiết bị xác minh lại.');
  await wait(()=>rows('sp_v3_ext.gate_recoveries').some(r=>r.recovery_id===id&&r.state==='RESUMED'),'fresh device CLOSE ACK and ACTIVE',15000);
  assert.equal(rows('sp_v3.gate_commands').length,initialCommands);
  assert.equal(rows('sp_v3.session_evidence').length,initialEvidence);
  const after=rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id);
  assert.equal(after.state,'ACTIVE');assert.equal(after.card_id,held.card_id);assert.equal(after.slot_id,held.slot_id);
  assert(rows('sp_v3.gate_devices').some(g=>g.gate_id==='ENTRY'&&g.state==='CLOSED'&&!g.owner_session_id));
  await card('Blue','IN_USE');log('REAL_RECOVERY_NO_FABRICATED_PASSAGE',{session_id:held.session_id,recovery_id:id});
 });
 await test('TC-RECOVERED-VEHICLE-EXIT-RETURN',async()=>{
  await depart(session);
  const panel=await arrive('EXIT','Blue');const result=await authorize(panel,'EXIT',session.plate);
  assert.equal(result.session_id,held.session_id);await crossing('EXIT',session);
  await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===held.session_id&&s.state==='COMPLETED'),'recovered vehicle COMPLETED');
  await returnCard(session);assert.equal((await parking()).available,4);
 });
}
async function recoveredExitResume() {
 const proof=rows('sp_v3_ext.gate_recoveries').find(r=>r.state==='RESUMED');assert(proof);
 let current=rows('sp_v3.parking_sessions').find(s=>s.session_id===proof.session_id);assert(current);
 if(current.state==='RECOVERY'){
  await test('TC-RECOVERED-ACTIVE-AFTER-INTERRUPTION',async()=>{
   assert.equal(current.recovery_from_state,'ACTIVE');
   await physical(current.slot_id,'ON');
   await wait(async()=>(await parking()).slots.some(p=>p.slot_id===current.slot_id&&p.occupancy==='OCCUPIED'&&p.trusted),'fresh actual parked vehicle');
   const commands=rows('sp_v3.gate_commands').length;
   const details=page.locator('details.rfid-exceptions').filter({has:page.getByText('Điều chỉnh ô và phục hồi phiên',{exact:true})});
   await details.locator('summary').click();
   await details.getByRole('combobox').selectOption(current.session_id);
   await details.getByLabel('Biển số đã đối chiếu',{exact:true}).fill(current.plate_raw);
   await details.getByLabel('Lý do xác minh',{exact:true}).fill('E2E: tiếp tục sau gián đoạn, xác minh lại xe còn đỗ đúng ô; hai cổng không giữ owner.');
   const response=page.waitForResponse(r=>/\/sessions\/[^/]+\/review$/.test(r.url()));
   await details.getByRole('button',{name:'Xác nhận xe vẫn đỗ',exact:true}).click();
   assert.equal((await response).status(),200);
   await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===current.session_id&&s.state==='ACTIVE'),'resume previously ACTIVE session');
   assert.equal(rows('sp_v3.gate_commands').length,commands);
  });
 }
 await test('TC-RECOVERED-VEHICLE-EXIT-RETURN',async()=>{
  const held=rows('sp_v3.parking_sessions').find(s=>s.session_id===proof.session_id&&s.state==='ACTIVE');assert(held);
  const session={session_id:held.session_id,slot_id:held.slot_id,plate:held.plate_normalized,label:'Blue'};
  if((await parking()).slots.some(p=>p.slot_id===held.slot_id&&p.occupancy==='OCCUPIED'))await depart(session);
  assert((await parking()).slots.some(p=>p.slot_id===held.slot_id&&p.occupancy==='EMPTY'&&p.reserved_by===held.session_id));
  await physical('EXIT_ARRIVAL','OFF');
  const panel=await arrive('EXIT','Blue');const result=await authorize(panel,'EXIT',session.plate);
  assert.equal(result.session_id,held.session_id);await crossing('EXIT',session);
  await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===held.session_id&&s.state==='COMPLETED'),'recovered vehicle COMPLETED');
  await returnCard(session);assert.equal((await parking()).available,4);
 });
}
async function exitRecoveryActual() {
 const held=rows('sp_v3.parking_sessions').find(s=>s.state==='RECOVERY'&&s.recovery_from_state==='EXIT_PENDING');
 assert(held,'Requires the preserved held EXIT');
 const session={session_id:held.session_id,slot_id:held.slot_id,plate:held.plate_normalized,label:'Blue'};
 const initialCommands=rows('sp_v3.gate_commands').length,initialEvidence=rows('sp_v3.session_evidence').length;
 const original=latestOpen(held.session_id,'EXIT');assert(original&&original.state!=='PENDING');
 await physical('EXIT_ARRIVAL','OFF');await physical(held.slot_id,'ON');
 await wait(async()=>(await parking()).slots.some(p=>p.slot_id===held.slot_id&&p.trusted&&p.occupancy==='OCCUPIED'),'vehicle returned to assigned slot');
 const details=page.locator('#session-exceptions');
 await details.locator('summary').click();
 await details.locator('.rfid-inline-form select').first().selectOption(held.session_id);
 await details.getByLabel('Biển số đã đối chiếu',{exact:true}).fill(held.plate_raw);
 const submit=async(reason)=>{
  await details.getByLabel('Lý do xác minh',{exact:true}).fill(reason);
  const panel=details.getByRole('region',{name:'Phục hồi cổng ra',exact:true});
  await panel.getByLabel('Hướng xử lý EXIT',{exact:true}).selectOption('RETRY_EXIT');
  for(const c of await panel.getByRole('checkbox').all())await c.check();
  const response=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/api/v3-ext/gate-recovery/v2/requests'));
  await panel.getByRole('button',{name:'Kiểm tra an toàn và xử lý EXIT',exact:true}).click();
  const r=await response;assert.equal(r.status(),202,JSON.stringify(await r.json()));return (await r.json()).recovery_id;
 };
 await test('TC-EXIT-RECOVERY-BLOCKED',async()=>{
  await physical('EXIT_SAFETY','ON');
  const id=await submit('E2E: xe và thẻ được kiểm tra; safety EXIT BLOCKED phải từ chối CLOSE.');
  await wait(()=>rows('sp_v3_ext.gate_recoveries').some(r=>r.recovery_id===id&&r.state==='ERROR'),'EXIT recovery rejects obstruction',15000);
  assert.equal(rows('sp_v3_ext.gate_recoveries').find(r=>r.recovery_id===id).command_payload,null);
  assert.equal(rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id).state,'RECOVERY');
 });
 await test('TC-EXIT-RECOVERY-CLOSED-RETRY',async()=>{
  await physical('EXIT_SAFETY','OFF');
  const id=await submit('E2E: đúng xe Blue đã quay lại ô được giữ, ADMIN kiểm tra thẻ/biển số và vùng EXIT trống.');
  await wait(()=>rows('sp_v3_ext.gate_recoveries').some(r=>r.recovery_id===id&&r.state==='RESUMED'),'EXIT CLOSED ACK resumes ACTIVE',15000);
  const after=rows('sp_v3.parking_sessions').find(s=>s.session_id===held.session_id);
  assert.equal(after.state,'ACTIVE');assert.equal(after.card_id,held.card_id);assert.equal(after.slot_id,held.slot_id);assert.equal(after.entry_at,held.entry_at);
  assert.equal(rows('sp_v3.gate_commands').length,initialCommands);assert.equal(rows('sp_v3.session_evidence').length,initialEvidence);
  assert.equal(rows('sp_v3.gate_commands').find(c=>c.command_id===original.command_id).state,original.state);
  await card('Blue','IN_USE');await gate('EXIT','CLOSED');
 });
 await test('TC-EXIT-RECOVERY-FRESH-RFID-EXIT-COMPLETED',async()=>{
  await depart(session);const panel=await arrive('EXIT','Blue');const result=await authorize(panel,'EXIT',session.plate);
  assert.equal(result.session_id,held.session_id);assert.notEqual(result.command_id,original.command_id);
  await crossing('EXIT',session);
  await wait(()=>rows('sp_v3.parking_sessions').some(s=>s.session_id===held.session_id&&s.state==='COMPLETED'),'same vehicle COMPLETED after fresh EXIT');
  await returnCard(session);
  const remaining=rows('sp_v3.parking_sessions').filter(s=>!['COMPLETED','CANCELLED'].includes(s.state));
  assert.equal((await parking()).available,4-remaining.length);
  assert(remaining.every(s=>s.state==='ACTIVE'),'Other vehicles must remain ACTIVE, not be released by this recovery');
 });
}
async function run() {
 try {
  browser=await chromium.launch({channel:'msedge',headless:true});
  context=await browser.newContext({viewport:{width:1440,height:1000},...(suite==='qr'?{}:{recordVideo:{dir:path.join(out,'video'),size:{width:1440,height:1000}}})});
  await login(['smoke','pool','security','qr','recovery','recovery-resume','gate-recovery','gate-recovery-exit','exit-recovery'].includes(suite)?'ADMIN':'OPERATOR');
  if(suite==='smoke')await smoke();
  else if(suite==='security')await securityAndStream();
  else if(suite==='qr')await qrRegression();
  else if(suite==='recovery')await recoveryHold();
  else if(suite==='recovery-resume')await recoveryResume();
  else if(suite==='active-exit')await activeSessionExit();
  else if(suite==='nopark-safety')await noParkAndSafety();
  else if(suite==='pause-idle')await idlePauseReconnect();
  else if(suite==='wrong-slot')await wrongSlotAndMove();
  else if(suite==='held-inspect')await inspectHeldPassage();
  else if(suite==='gate-sensors')await gateSensorsBothDirections();
  else if(suite==='gate-recovery')await gateRecoveryActual();
  else if(suite==='gate-recovery-exit')await recoveredExitResume();
  else if(suite==='exit-recovery')await exitRecoveryActual();
  else if(suite==='pool'){
   const before=rows('sp_v3.gate_commands').length;
   await test('TC-RFID-01',()=>register('Blue'));
   await test('TC-RFID-02',()=>register('Green'));
   assert.equal(rows('sp_v3.gate_commands').length,before);
  }
  else if(suite==='main'){
   if(anprMode){
    assert(!process.argv.includes('--resume-first-entry')&&!process.argv.includes('--resume-checkpoint'),'ANPR main requires its own checkpoint, not a legacy manual-plate checkpoint');
    assert.equal((await parking()).available,4,'Finish existing held vehicle workflows before ANPR main; never reset DB');
    await card('Blue','AVAILABLE');await card('Green','AVAILABLE');
    assert.equal(rows('sp_v3.parking_sessions').filter(s=>!['COMPLETED','CANCELLED'].includes(s.state)).length,0);
   }
   if(process.argv.includes('--resume-checkpoint')||process.argv.includes('--resume-first-entry')){
    await resumeFirstRound(JSON.parse(fs.readFileSync(option(process.argv.includes('--resume-first-entry')?'resume-first-entry':'resume-checkpoint'))));
    for(let i=2;i<=rounds;i++)await mainRound(i);
   }else{
    assert.equal((await parking()).available,4);await card('Blue','AVAILABLE');await card('Green','AVAILABLE');
    for(let i=1;i<=rounds;i++)await mainRound(i);
   }
  }else throw Error('Unknown/unimplemented suite '+suite+'; no PASS recorded');
  assert.deepEqual(errors,[]);
 }catch(error){
  process.exitCode=1;log('RUN_FAILED',{error:error.message});
  // A failed login/preflight/browser launch must appear as a failed JUnit case,
  // never as an empty suite that downstream tooling could interpret as green.
  if(!results.some(result=>result.status==='FAIL'))results.push({
   id:results.length?'TC-RUN-ASSERTION':'TC-SETUP',layer:'HARNESS/PREFLIGHT',
   started_at:now(),finished_at:now(),duration_seconds:0,status:'FAIL',error:error.message
  });
 }
 finally {
  if(context)await context.close();if(browser)await browser.close();
  const report={run:option('run'),suite,finished_at:now(),exit_code:process.exitCode||0,results,errors,
    evidence_layer:'Real browser UI + actual Wokwi UI action queue + read-only SQL; no injected telemetry'};
  fs.writeFileSync(path.join(out,'results.json'),JSON.stringify(report,null,2));
  const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[c]));
  fs.writeFileSync(path.join(out,'junit.xml'),`<?xml version="1.0" encoding="UTF-8"?><testsuite name="${esc(suite)}" tests="${results.length}" failures="${results.filter(t=>t.status==='FAIL').length}">${results.map(t=>`<testcase name="${esc(t.id)}" classname="${esc(t.layer)}">${t.status==='FAIL'?`<failure message="${esc(t.error)}"/>`:''}</testcase>`).join('')}</testsuite>`);
 }
}
run().catch(error=>{console.error(error.message);process.exitCode=1});
