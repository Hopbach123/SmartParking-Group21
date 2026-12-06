import React,{useEffect,useRef,useState} from 'react';
import QRCode from 'qrcode';
import {gateWorkflow,selectEnrollment} from './rfid-workflow.mjs';
import {LostCardExit,RFIDInventory,SessionExceptions,rfidError,stageLabels} from './rfid-operations.jsx';
import {GatePassageGuide} from './passage-guide.jsx';
import {ANPRPanel} from './anpr.jsx';

export function ClaimPage(){
 const [claim]=useState(()=>{const p=new URLSearchParams(location.hash.slice(7));history.replaceState(null,'',location.pathname);return {enrollment_id:p.get('id'),token:p.get('token')}});
 const [message,setMessage]=useState('Nhận thẻ không đồng nghĩa được mở cổng.'),[busy,setBusy]=useState(false),[done,setDone]=useState(false);
 return <main className="claim-page"><section className="panel"><h1>Nhận thẻ SmartParking</h1><p role="status">{message}</p><button className="primary" disabled={busy||done||!claim.token} onClick={async()=>{setBusy(true);try{
  const r=await fetch('/api/v3-ext/qr-rfid/v1/claim',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(claim),cache:'no-store'});const d=await r.json();if(!r.ok)throw new Error(d.error?.code||'Không nhận được thẻ');setDone(true);claim.token=null;setMessage('Đã nhận. Chờ ADMIN quẹt và liên kết thẻ RFID.');
 }catch(e){setMessage(e.message)}finally{setBusy(false)}}}>Xác nhận nhận thẻ</button></section></main>;
}

export function EnrollmentPanel({api,role,active,parkingSnapshot,parkingSync,onGateIntent}){
 const apiRef=useRef(api);apiRef.current=api;
 const [view,setView]=useState(null),[online,setOnline]=useState(false),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [notice,setNotice]=useState('');
 const [gateIntents,setGateIntents]=useState({});
 const [label,setLabel]=useState(''),[plate,setPlate]=useState(''),[created,setCreated]=useState(null),[qr,setQR]=useState(''),[origin,setOrigin]=useState(location.origin),[reader,setReader]=useState('rfid-entry');
 const [selectedEnrollmentId,setSelectedEnrollmentId]=useState(null);
 const [now,setNow]=useState(Date.now()),[plates,setPlates]=useState({});const intents=useRef(new Map()),createIntent=useRef(null),pending=useRef(false);
 const [recognitions,setRecognitions]=useState({}),[corrections,setCorrections]=useState({});
 const manualANPR=useRef(new Set());
 const anprFilled=useRef(new Map()),anprApplied=useRef(new Set());
 useEffect(()=>{if(!active)return;let cancelled=false,ws,timer,attempt=0,lastMessage=0;
  async function connect(){if(cancelled)return;try{
   const ticket=await apiRef.current('/auth/ws-ticket',{method:'POST'});if(cancelled)return;
   ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/v3-ext/qr-rfid/v1`,['smartparking.v3-ext','ticket.'+ticket.ticket]);
   ws.onopen=()=>{lastMessage=Date.now()};
   ws.onmessage=e=>{if(cancelled)return;try{const data=JSON.parse(e.data);if(data.schema_version!=='qr-rfid-arrival/1')throw new Error('Sai schema extension');lastMessage=Date.now();setView(data);setOnline(true);attempt=0}catch(err){setError(err.message);ws.close()}};
   ws.onclose=()=>{if(cancelled)return;setOnline(false);timer=setTimeout(connect,Math.min(30000,1000*2**Math.min(attempt++,5))*(1+Math.random()*.2))};ws.onerror=()=>ws.close();
  }catch(e){if(!cancelled){setError(e.message);timer=setTimeout(connect,5000)}}}
  connect();const clock=setInterval(()=>{
   const now=Date.now();setNow(now);
   if(ws?.readyState===WebSocket.OPEN&&now-lastMessage>6000){setOnline(false);ws.close()}
  },1000);
  return()=>{cancelled=true;clearTimeout(timer);clearInterval(clock);ws?.close();setOnline(false);setView(null);setCreated(null);setQR('');setGateIntents({});intents.current.clear()};
 },[active]);
 async function post(path,data){return apiRef.current('/ext'+path,{method:'POST',body:JSON.stringify(data)})}
 async function action(fn){
  if(pending.current)return;
  pending.current=true;setBusy(true);setError('');setNotice('');
  try{await fn()}catch(e){setError(rfidError(e.message))}finally{pending.current=false;setBusy(false)}
 }
 function requestId(parts){
  const key=JSON.stringify(parts);
  if(!intents.current.has(key)){
   if(intents.current.size>=200)intents.current.delete(intents.current.keys().next().value);
   intents.current.set(key,crypto.randomUUID());
  }
  return intents.current.get(key);
 }
 if(!active)return null;
 const enrollment=selectEnrollment(view,selectedEnrollmentId,created?.enrollment_id);
 const challengeSeconds=Math.max(0,Math.ceil((Date.parse(enrollment?.challenge_expires_at||'')-now)/1000))||0;
 const synchronized=online&&parkingSync&&parkingSnapshot?.connection?.synchronized===true;
 const readerReady=synchronized&&enrollment?.reader_ready&&challengeSeconds>0;
 const reads=view?.events.filter(e=>e.outcome==='ENROLLMENT_READ'&&e.challenge_id===enrollment?.challenge_id)||[];
 return <section className="panel extension-panel" aria-busy={busy}><h2>Tiếp nhận và trả xe</h2><p>{synchronized?'Đã đồng bộ với thiết bị':'Đang đồng bộ. Thao tác tại cổng đang tạm khóa.'}</p>
 {error&&<div className="form-error" role="alert">{error}</div>}
 {notice&&<p className="rfid-notice" role="status">{notice}</p>}
 <div className="arrival-grid">{['ENTRY','EXIT'].map(gate=>{
  const workflow=gateWorkflow(view,parkingSnapshot,gate),a=workflow.arrival;
  const event=view?.events.find(e=>e.event_id===a?.selected_read_event_id);
  const card=view?.pool_cards?.find(c=>c.card_id===event?.card_id);
  const binding=view?.bindings.find(b=>b.card_id===event?.card_id);
  const session=workflow.owner||view?.sessions?.find(s=>s.session_id===a?.session_id||s.card_id===event?.card_id);
  const left=a?Math.max(0,Math.ceil((Date.parse(a.expires_at)-now)/1000)):0;
  const isEntry=gate==='ENTRY';
  const confirmedPlate=plates[a?.arrival_id]??'';
  const recognition=recognitions[a?.arrival_id];
  const recognitionValid=recognition?.usable&&recognition.recognition_status==='READY'&&now<Date.parse(recognition.expires_at);
  const correctionRequired=recognitionValid&&confirmedPlate.toUpperCase().replace(/[ .-]/g,'')!==recognition.plate_normalized;
  const cardReady=card?(isEntry?card.state==='AVAILABLE':card.state==='IN_USE'&&!!session):!!binding;
  const title=isEntry?'Cổng vào · ENTRY':'Cổng ra · EXIT';
  const heldRecovery=session?.state==='RECOVERY';
  const arrivalLabel=heldRecovery?'Đã nhận diện — cần phục hồi phiên':({WAITING_CREDENTIAL:'Chờ quẹt thẻ',READY_FOR_REVIEW:'Chờ xác nhận',BOUND_TO_SESSION:'Đã xác nhận'}[a?.state]||'Không có xe chờ');
  return <article id={'arrival-'+gate} tabIndex={-1} key={gate}><h3>{title}</h3>
  <p className="rfid-arrival-state" aria-live="polite">{arrivalLabel}</p>
  {event?.uid_fingerprint&&<p>{card?.label||(binding?'Thẻ cá nhân':'Thẻ chưa đăng ký')} · {event.uid_fingerprint}</p>}
  {a?.state==='READY_FOR_REVIEW'&&!event?.card_id&&<p role="status">Thẻ vừa đọc chưa có trong kho. Dùng thẻ đã đăng ký hoặc đăng ký lúc đầu đọc rảnh.</p>}
  {isEntry&&card?.state==='RETURN_PENDING'&&<p>{rfidError('CARD_RETURN_PENDING')}</p>}
  {isEntry&&card?.state==='IN_USE'&&<p>{rfidError('CARD_IN_USE')}</p>}
  {['BLOCKED','LOST'].includes(card?.state)&&<p>{rfidError('CARD_'+card.state)}</p>}
  {workflow.hint&&<p role="status">{workflow.hint}</p>}
  {session&&<p>{session.plate} · ô {session.slot_id} · {stageLabels[session.stage]||session.state}</p>}
  {session&&['ENTRY_PENDING','EXIT_PENDING'].includes(session.state)&&session.stage!=='INSIDE_WAITING_SLOT'&&<p className="rfid-help">Sau khi cổng mở và ACK được chấp nhận, hoàn tất presence trái → phải và safety phải/CLEAR trong 30 giây. Còn vật cản thì giữ safety BLOCKED; quá hạn hệ thống giữ RECOVERY để xác minh.</p>}
  <GatePassageGuide session={session} gate={parkingSnapshot?.gates?.find(g=>g.gate_id===gate)} intent={gateIntents[gate]} api={api} generatedAt={parkingSnapshot?.generated_at}/>
  {heldRecovery&&<p>ADMIN mở mục <a href="#session-exceptions">Điều chỉnh ô và phục hồi phiên</a> bên dưới để xử lý lượt này.</p>}
  {!heldRecovery&&<ANPRPanel api={api} gate={gate} arrival={a?.state==='BOUND_TO_SESSION'?null:a} online={synchronized} comparisonPlate={!isEntry?session?.plate:null}
   onStart={()=>{if(a){manualANPR.current.delete(a.arrival_id);setRecognitions(p=>({...p,[a.arrival_id]:{usable:false,recognition_status:'PROCESSING'}}))}}}
   onResult={value=>{
    if(!a||value.arrival_id!==a.arrival_id||manualANPR.current.has(a.arrival_id))return;
    setRecognitions(p=>({...p,[a.arrival_id]:value}));
    if(value.usable&&!anprApplied.current.has(value.recognition_id)){
     anprApplied.current.add(value.recognition_id);
     setPlates(p=>{
      if(p[a.arrival_id]?.trim()&&p[a.arrival_id]!==anprFilled.current.get(a.arrival_id))return p;
      anprFilled.current.set(a.arrival_id,value.plate_normalized);return {...p,[a.arrival_id]:value.plate_normalized};
     });
    }
   }}
   onManual={()=>{if(a){manualANPR.current.add(a.arrival_id);setRecognitions(p=>({...p,[a.arrival_id]:null}));setPlates(p=>({...p,[a.arrival_id]:''}))}}}
  />}
  {a&&a.state!=='BOUND_TO_SESSION'&&!heldRecovery&&<form onSubmit={event=>{
   event.preventDefault();
   action(async()=>{
    const payload={expected_revision:a.revision,selected_read_event_id:a.selected_read_event_id,confirmed_plate:confirmedPlate.trim()};
    const confirmation={...payload,...(recognition?{recognition_id:recognition.recognition_id,correction_reason:corrections[a.arrival_id]||''}:{})};
    const body={...confirmation,request_id:requestId([a.arrival_id,confirmation])};
    const result=recognition?await apiRef.current('/anpr/arrivals/'+a.arrival_id+'/authorize',{method:'POST',body:JSON.stringify(body)}):await post('/arrivals/'+a.arrival_id+'/authorize',body);
    setGateIntents(current=>({...current,[gate]:{command_id:result.command_id,session_id:result.session_id}}));
    onGateIntent?.(gate,{command_id:result.command_id,session_id:result.session_id});
    setNotice(isEntry?`Đã giữ ô ${result.assigned_slot}. Chờ cổng vào mở rồi cho xe đi qua.`:'Đã xác nhận xe ra. Chờ cổng ra mở rồi cho xe đi qua.');
   });
  }}>
   <p><small>Còn {left}s để xác nhận</small></p>
   <label>{isEntry?'Biển số xe':'Biển số đã đối chiếu'}<input value={confirmedPlate} required minLength={5} maxLength={20} onChange={e=>setPlates(p=>({...p,[a.arrival_id]:e.target.value}))}/></label>
   {recognition&&!recognitionValid&&<p role="status">Kết quả OCR chưa dùng được. Chờ kết quả, nhận diện lại hoặc chọn Nhập biển số thủ công.</p>}
   {correctionRequired&&<label>Lý do sửa biển số OCR<input value={corrections[a.arrival_id]||''} required minLength={3} maxLength={300} onChange={e=>setCorrections(p=>({...p,[a.arrival_id]:e.target.value}))}/></label>}
   <button className="primary" disabled={busy||!synchronized||!left||a.state!=='READY_FOR_REVIEW'||!cardReady||workflow.blocked||confirmedPlate.trim().length<5||!!recognition&&!recognitionValid||correctionRequired&&(corrections[a.arrival_id]||'').trim().length<3}>
    {busy?'Đang xử lý…':isEntry&&card?'Cấp thẻ & cho vào':isEntry?'Xác nhận xe vào':'Xác nhận xe ra'}
   </button>
  </form>}
  {!isEntry&&role==='ADMIN'&&a&&a.state!=='BOUND_TO_SESSION'&&<LostCardExit key={a.arrival_id} arrival={a} sessions={view.sessions} blocked={!synchronized||!left||workflow.blocked} busy={busy} action={action} post={post} requestId={requestId} onMessage={setNotice}/>}
  </article>;
 })}</div>
 {view?.departures.filter(d=>!d.invalidated_at).map(d=><p className="rfid-help" key={d.departure_id}>{d.slot_id} đã trống. Chỗ vẫn được giữ đến khi xe hoàn tất lượt ra.</p>)}
 <RFIDInventory view={view} role={role} online={synchronized} busy={busy} now={now} api={api} action={action} post={post} requestId={requestId} onMessage={setNotice}/>
 <SessionExceptions view={view} role={role} parkingSnapshot={parkingSnapshot} online={synchronized} busy={busy} action={action} post={post} api={api} requestId={requestId} onMessage={setNotice}/>
 {role==='ADMIN'&&<details className="enrollment-form"><summary>Thẻ cá nhân và mã QR</summary>
  {!!view?.enrollments.length&&<label>Tiếp tục yêu cầu đã tạo<select value={enrollment?.enrollment_id||''} onChange={e=>{setSelectedEnrollmentId(e.target.value);setCreated(null);setQR('');setError('')}}>{view.enrollments.map(e=><option key={e.enrollment_id} value={e.enrollment_id}>{e.label} · {e.normalized_plate} · {e.state}</option>)}</select></label>}
  <p>Tạo QR mới chỉ khi cấp thẻ mới. Thẻ đã BOUND dùng lại để vào/ra; không liên kết lại cùng UID sang thẻ khác.</p>
  <label>Nhãn thẻ<input value={label} onChange={e=>setLabel(e.target.value)} maxLength={80}/></label><label>Biển số<input value={plate} onChange={e=>setPlate(e.target.value)}/></label>
  <label>Địa chỉ app điện thoại truy cập được<input value={origin} onChange={e=>setOrigin(e.target.value)}/></label>
  <button className="secondary" disabled={busy||!label||!plate} onClick={()=>action(async()=>{
   const url=new URL(origin);if(!['http:','https:'].includes(url.protocol))throw new Error('URL không hợp lệ');const key=JSON.stringify([label,plate]);if(createIntent.current?.key!==key)createIntent.current={key,id:crypto.randomUUID()};
   const e=await post('/enrollments',{request_id:createIntent.current.id,label,plate});setCreated(e);setSelectedEnrollmentId(e.enrollment_id);
   if(e.claim_token){setQR(await QRCode.toDataURL(url.origin+'/#claim='+new URLSearchParams({id:e.enrollment_id,token:e.claim_token}),{width:280,margin:2}));createIntent.current=null}else setError('Token chỉ hiển thị một lần; không tạo thẻ thứ hai khi retry.');
  })}>Tạo QR nhận thẻ</button>
  {qr&&<div><img className="claim-qr" src={qr} alt="QR nhận thẻ dùng một lần"/><p>Còn {Math.max(0,Math.ceil((Date.parse(created.expires_at)-now)/1000))}s · {enrollment?.state||created.state}</p></div>}
  {enrollment?.state==='CLAIMED'&&<><select aria-label="Reader liên kết" value={reader} onChange={e=>setReader(e.target.value)}><option value="rfid-entry">RFID ENTRY</option><option value="rfid-exit">RFID EXIT</option></select><button className="secondary" disabled={busy||!synchronized} onClick={()=>action(()=>post('/enrollments/'+enrollment.enrollment_id+'/challenge',{reader_id:reader}))}>Chờ quẹt thẻ</button>
   {reads.map(e=><button className="primary" key={e.event_id} disabled={busy||!readerReady} onClick={()=>action(()=>post('/enrollments/'+enrollment.enrollment_id+'/bind',{request_id:requestId([enrollment.enrollment_id,e.event_id,enrollment.revision]),expected_revision:enrollment.revision,reader_event_id:e.event_id}))}>Xác nhận liên kết {e.uid_fingerprint}</button>)}</>}
  {enrollment?.state==='CLAIMED'&&<p role="status">Bước 1: giữ hai ARRIVAL bên phải/OFF → bấm Chờ quẹt thẻ → Tap tại đúng reader → bấm Xác nhận liên kết. CLAIMED chưa phải thẻ ACTIVE và không tạo xe chờ.</p>}
 {enrollment&&<p>Đang xử lý: {enrollment.label} · {enrollment.normalized_plate} · {enrollment.state}</p>}
 {enrollment?.challenge_id&&enrollment.state==='CLAIMED'&&!reads.length&&<p role="status">
  {!challengeSeconds?'Lượt chờ đã hết hạn. Bấm Chờ quẹt thẻ lại.'
   :readerReady?`Đầu đọc ${enrollment.reader_id} đã xác nhận. TAP thẻ ngay.`
   :!online||parkingSnapshot?.connection?.synchronized!==true?'Thiết bị chưa đồng bộ. Chờ đồng bộ rồi bấm Chờ quẹt thẻ lại.'
   :'Đang chờ đầu đọc xác nhận. Nếu vừa mất đồng bộ, bấm Chờ quẹt thẻ lại.'}
 </p>}
 {enrollment?.challenge_id&&enrollment.state==='CLAIMED'&&<p>Challenge {enrollment.reader_id}: còn {Math.max(0,Math.ceil((Date.parse(enrollment.challenge_expires_at)-now)/1000))}s. Hết hạn thì bấm Chờ quẹt thẻ lại; không cần tạo QR mới.</p>}
 {enrollment?.state==='BOUND'&&<p className="success">Thẻ ACTIVE · {enrollment.bound_card_id}</p>}
 </details>}
 </section>;
}
