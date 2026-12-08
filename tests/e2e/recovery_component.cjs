/* Labelled UI fixture. Does not actuate devices or modify the demo database. */
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{pathToFileURL}=require('node:url');
const index=process.argv.indexOf('--out');
if(index<0)throw Error('--out is required');
const out=path.resolve(process.argv[index+1]);fs.mkdirSync(out,{recursive:false});
const source=String.raw`
import React from 'react';import{createRoot}from'react-dom/client';
import{SessionExceptions}from'/v3-sensors/rfid-operations.jsx';
import'/v3-sensors/style.css';import'/v3-sensors/operations.css';
const state=window.fixture={ack:false,failRead:false,requests:[],notice:''};
const session={session_id:'fixture-session',state:'RECOVERY',stage:'RECOVERY',revision:3,plate:'60A99999',slot_id:'P01',recovery_from_state:'ENTRY_PENDING',recovery_reason:'ACK_TIMEOUT'};
async function api(url,options={}){
 if(options.method==='POST'){state.requests.push({url,body:JSON.parse(options.body)});return{recovery_id:'fixture-recovery',state:'WAITING_SENSOR'}};
 if(state.failRead)throw Error('Fixture disconnected');
 return{enabled:true,items:[],entry_sessions:[{session_id:session.session_id,open_acknowledged:state.ack,original_open_state:state.ack?'CONFIRMED':'TIMEOUT'}]};
}
function Probe(){const[notice,setNotice]=React.useState('');return <main style={{padding:20,maxWidth:900}}>
 <p>UI FIXTURE — NO DEVICE OR DATABASE EVIDENCE</p><p role="status" data-testid="notice">{notice}</p>
 <SessionExceptions view={{sessions:[session]}} parkingSnapshot={{slots:[]}} role="ADMIN" online={true} busy={false}
 action={async fn=>fn()} api={api} post={async(url,body)=>{state.requests.push({url,body});return session}}
 requestId={()=>'fixture-request'} onMessage={value=>{state.notice=value;setNotice(value)}}/>
 </main>}
createRoot(document.getElementById('root')).render(<Probe/>);
`;
(async()=>{let server,browser,page;const results=[],errors=[];
const test=async(name,fn)=>{try{await fn();results.push({name,status:'PASS'})}catch(error){results.push({name,status:'FAIL',error:error.message});throw error}};
try{
 const{createServer}=await import(pathToFileURL(path.resolve('frontend/node_modules/vite/dist/node/index.js')).href);
 server=await createServer({configFile:false,root:path.resolve('frontend'),server:{host:'127.0.0.1',port:5190,strictPort:true},appType:'custom',plugins:[{name:'recovery-ui-fixture',resolveId(id){if(id==='/__recovery_fixture.jsx')return id},load(id){if(id==='/__recovery_fixture.jsx')return source},configureServer(s){s.middlewares.use((req,res,next)=>{if(req.url!=='/fixture')return next();res.setHeader('Content-Type','text/html');res.end('<!doctype html><html><body><div id="root"></div><script type="module" src="/__recovery_fixture.jsx"></script></body></html>')})}}]});await server.listen();
 const{chromium}=require(process.env.SPV3_PLAYWRIGHT_MODULE||path.join(process.env.TEMP,'spv3-browser-tools/node_modules/playwright-core'));
 browser=await chromium.launch({channel:'msedge',headless:true});page=await browser.newPage({viewport:{width:1280,height:1000}});page.on('pageerror',error=>errors.push(error.message));page.setDefaultTimeout(10000);
 await page.goto('http://127.0.0.1:5190/fixture');
 await page.getByText('Điều chỉnh ô và phục hồi phiên',{exact:true}).click();
 await page.getByLabel('Phiên gửi xe',{exact:true}).selectOption('fixture-session');
 await test('MISSING-OPEN-ACK-BLOCKS-UNSUPPORTED-RECOVERY',async()=>{
  await page.getByTestId('entry-recovery-blocked').getByText(/Chưa có ACK mở ENTRY/).waitFor();
  assert(await page.getByRole('button',{name:'Kiểm tra an toàn và đóng ENTRY',exact:true}).isDisabled());
  assert(await page.getByLabel('Đã kiểm tra đúng xe đang đỗ tại P01',{exact:true}).isDisabled());
  await page.getByLabel('Biển số đã đối chiếu',{exact:true}).fill('60A99999');
  await page.getByLabel('Lý do xác minh',{exact:true}).fill('Xe vẫn ở ngoài, thanh chắn chưa mở');
  await page.getByRole('button',{name:'Ghi nhận và giữ phiên',exact:true}).click();
  await page.getByTestId('notice').getByText(/Phiên vẫn cần phục hồi/).waitFor();
  const requests=await page.evaluate(()=>fixture.requests);assert.equal(requests.length,1);
  assert.equal(requests[0].body.action,'PRESERVE_HOLD');assert.equal(requests[0].url,'/sessions/fixture-session/review');
  assert.equal(requests[0].body.expected_revision,3);assert(!requests.some(r=>r.url==='/recovery/requests'));
  await page.screenshot({path:path.join(out,'missing-ack.png'),fullPage:true});
 });
 await test('KNOWN-OPEN-STILL-REQUIRES-EXPLICIT-MANUAL-REVIEW',async()=>{
  await page.evaluate(()=>fixture.ack=true);
  const parked=page.getByLabel('Đã kiểm tra đúng xe đang đỗ tại P01',{exact:true});await parked.waitFor();
  await page.waitForFunction(()=>!Array.from(document.querySelectorAll('input')).find(input=>input.parentElement.textContent.includes('Đã kiểm tra đúng xe đang đỗ'))?.disabled);
  const submit=page.getByRole('button',{name:'Kiểm tra an toàn và đóng ENTRY',exact:true});assert(await submit.isDisabled());
  await page.getByLabel('Lý do xác minh',{exact:true}).fill('Đã kiểm tra xe và vùng cổng');await parked.check();assert(await submit.isDisabled());
  await page.getByLabel('Đã kiểm tra thanh chắn ENTRY và vùng đóng không còn xe hoặc người',{exact:true}).check();assert(await submit.isEnabled());
 });
 await test('READ-FAILURE-REVOKES-RECOVERY-CONTROLS',async()=>{
  await page.evaluate(()=>fixture.failRead=true);
  await page.getByText('Chưa kết nối được chức năng phục hồi. Kiểm tra backend và migration mới.',{exact:true}).waitFor();
  assert(await page.getByRole('button',{name:'Kiểm tra an toàn và đóng ENTRY',exact:true}).isDisabled());
  assert.equal((await page.evaluate(()=>fixture.requests)).length,1);
 });
 assert.deepEqual(errors,[]);
}catch(error){if(!results.some(r=>r.status==='FAIL'))results.push({name:'HARNESS',status:'FAIL',error:error.message});process.exitCode=1}
finally{
 fs.writeFileSync(path.join(out,'results.json'),JSON.stringify({fixture:true,wokwi_verified:false,results,errors},null,2));
 const escape=value=>String(value).replace(/[<>&"']/g,char=>({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&apos;'}[char]));
 fs.writeFileSync(path.join(out,'junit.xml'),'<testsuite name="recovery-ui" tests="'+results.length+'" failures="'+results.filter(r=>r.status==='FAIL').length+'">'+results.map(r=>'<testcase name="'+escape(r.name)+'">'+(r.status==='FAIL'?'<failure message="'+escape(r.error)+'"/>':'')+'</testcase>').join('')+'</testsuite>');
 console.log(JSON.stringify(results));await browser?.close();await server?.close();
}
})();
