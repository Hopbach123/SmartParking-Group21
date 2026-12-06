/* Actual browser + actual pixel OCR. Never creates MQTT/device events. */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),crypto=require('node:crypto'),{execFileSync}=require('node:child_process');
const option=k=>process.argv[process.argv.indexOf('--'+k)+1];
const out=path.resolve(option('out')),run=option('run');fs.mkdirSync(out,{recursive:false});
const users=JSON.parse(fs.readFileSync(path.join(process.env.TEMP,'spv3-demo-'+run,'demo-users.secret.json')));
const {chromium}=require(process.env.SPV3_PLAYWRIGHT_MODULE||path.join(process.env.TEMP,'spv3-browser-tools/node_modules/playwright-core'));
const results=[],requests=[],errors=[];let browser,page,context;
const sql=()=>JSON.parse(execFileSync('backend/.venv-v3/Scripts/python.exe',['-B','tests/e2e/anpr_state.py',run],{encoding:'utf8'}));
const before=sql();fs.writeFileSync(path.join(out,'before.json'),JSON.stringify(before,null,2));
const escape=s=>String(s).replace(/[<>&"']/g,c=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&apos;'}[c]));
async function test(name,fn){const row={name,status:'RUNNING',started_at:new Date().toISOString()};results.push(row);try{await fn();row.status='PASS'}catch(e){row.status='FAIL';row.error=e.message;throw e}finally{row.finished_at=new Date().toISOString();if(page)await page.screenshot({path:path.join(out,name+'.png'),fullPage:true,mask:[page.locator('.claim-qr')]}).catch(()=>{})}}
async function login(role){
 await page.goto('http://127.0.0.1:5175/');await page.locator('input[autocomplete=username]').fill(users[role].username);await page.locator('input[autocomplete=current-password]').fill(users[role].password);
 const response=page.waitForResponse(r=>r.url().endsWith('/api/v3/auth/login'));await page.locator('form.login-card button.primary').click();assert.equal((await response).status(),200);
 await page.getByTestId('anpr-ENTRY').waitFor();
}
async function recognize(panel,expected){
 const response=page.waitForResponse(r=>r.url().endsWith('/api/v3-ext/anpr/v1/preview'));
 await panel.getByRole('button',{name:'Thử OCR ảnh',exact:true}).click();
 const r=await response;assert.equal(r.status(),200);const data=await r.json();
 assert.equal(data.plate_normalized,expected);assert.equal(data.workflow_eligible,false);
 assert.equal(data.recognition_status,expected?'READY':'REJECTED');
 await panel.locator('.anpr-result').getByText(expected||'Chưa nhận diện được biển số',{exact:true}).waitFor();
 return data;
}
(async()=>{try{
 browser=await chromium.launch({channel:'msedge',headless:true});context=await browser.newContext({viewport:{width:1440,height:1000}});page=await context.newPage();page.setDefaultTimeout(20000);
 page.on('pageerror',e=>errors.push(e.message));
 page.on('request',r=>{if(!r.url().includes('/anpr/v1/preview'))return;const d=r.postDataJSON();requests.push({keys:Object.keys(d),source:d.image_source,image_sha256:crypto.createHash('sha256').update(Buffer.from(d.image_base64,'base64')).digest('hex')});assert(!('plate' in d)&&!('ground_truth' in d))});
 await login('ADMIN');const panel=page.getByTestId('anpr-ENTRY');await panel.locator('summary').click();
 await panel.getByText('OCR sẵn sàng',{exact:true}).waitFor();
 await test('ADMIN-REAL-OCR-CAR',async()=>{
  await panel.getByLabel('Biển số tạo ảnh',{exact:true}).fill('30F67890');await panel.getByRole('button',{name:'Tạo ảnh biển số',exact:true}).click();const data=await recognize(panel,'30F67890');assert(data.ocr_confidence>=.8&&data.processing_time_ms>0);
 });
 await test('ADMIN-REAL-OCR-TWO-LINE',async()=>{
  await panel.getByLabel('Biển số tạo ảnh',{exact:true}).fill('60B223456');await panel.getByLabel('Bố cục',{exact:true}).selectOption('MOTORCYCLE');await panel.getByRole('button',{name:'Tạo ảnh biển số',exact:true}).click();await recognize(panel,'60B223456');
 });
 await test('ADMIN-UPLOAD-REJECT-BLANK',async()=>{
  await panel.locator('input[type=file]').setInputFiles('C:/SmartParking-ANPR/benchmarks/20261207-smoke-r01/no-plate.png');const data=await recognize(panel,null);assert.equal(data.image_source,'IMAGE_UPLOAD');
 });
 await test('ANPR-RESPONSIVE-KEYBOARD',async()=>{
  for(const width of [1440,1024,768,390,320]){await page.setViewportSize({width,height:1000});await page.waitForTimeout(150);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Horizontal overflow at '+width);await page.screenshot({path:path.join(out,'width-'+width+'.png'),fullPage:true,mask:[page.locator('.claim-qr')]})}
  await panel.getByLabel('Biển số tạo ảnh',{exact:true}).focus();await page.keyboard.press('Tab');assert(await panel.getByLabel('Bố cục',{exact:true}).evaluate(e=>e===document.activeElement));
 });
 await test('OPERATOR-REAL-OCR',async()=>{
  await context.close();context=await browser.newContext({viewport:{width:1440,height:1000}});page=await context.newPage();await login('OPERATOR');const p=page.getByTestId('anpr-EXIT');await p.locator('summary').click();await p.getByText('OCR sẵn sàng',{exact:true}).waitFor();await p.getByLabel('Biển số tạo ảnh',{exact:true}).fill('43C24680');await p.getByRole('button',{name:'Tạo ảnh biển số',exact:true}).click();await recognize(p,'43C24680');
 });
 assert.deepEqual(sql(),before,'Image-only UI tests must preserve parking/card/gate/command business state');assert.deepEqual(errors,[]);
 }catch(e){process.exitCode=1;errors.push(e.message)}finally{
  fs.writeFileSync(path.join(out,'results.json'),JSON.stringify({evidence:'UI_E2E_EVIDENCE + OCR_INFERENCE_EVIDENCE; no Wokwi actuation',results,requests,errors},null,2));
  fs.writeFileSync(path.join(out,'junit.xml'),`<?xml version="1.0"?><testsuite tests="${results.length}" failures="${results.filter(r=>r.status==='FAIL').length}">${results.map(r=>`<testcase name="${escape(r.name)}">${r.status==='FAIL'?`<failure>${escape(r.error)}</failure>`:''}</testcase>`).join('')}</testsuite>`);
  await browser?.close();console.log(JSON.stringify({results,errors}));
 }
})();
