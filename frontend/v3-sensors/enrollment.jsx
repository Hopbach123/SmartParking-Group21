import React,{useEffect,useRef,useState} from 'react';
import QRCode from 'qrcode';
import {gateWorkflow,selectEnrollment} from './rfid-workflow.mjs';

export function ClaimPage(){
 const [claim]=useState(()=>{const p=new URLSearchParams(location.hash.slice(7));history.replaceState(null,'',location.pathname);return {enrollment_id:p.get('id'),token:p.get('token')}});
 const [message,setMessage]=useState('Nhận thẻ không đồng nghĩa được mở cổng.'),[busy,setBusy]=useState(false),[done,setDone]=useState(false);
 return <main className="claim-page"><section className="panel"><h1>Nhận thẻ SmartParking</h1><p role="status">{message}</p><button className="primary" disabled={busy||done||!claim.token} onClick={async()=>{setBusy(true);try{
  const r=await fetch('/api/v3-ext/qr-rfid/v1/claim',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(claim),cache:'no-store'});const d=await r.json();if(!r.ok)throw new Error(d.error?.code||'Không nhận được thẻ');setDone(true);claim.token=null;setMessage('Đã nhận. Chờ ADMIN quẹt và liên kết thẻ RFID.');
 }catch(e){setMessage(e.message)}finally{setBusy(false)}}}>Xác nhận nhận thẻ</button></section></main>;
}

export function EnrollmentPanel({api,role,active,parkingSnapshot}){
 const apiRef=useRef(api);apiRef.current=api;
 const [view,setView]=useState(null),[online,setOnline]=useState(false),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [label,setLabel]=useState(''),[plate,setPlate]=useState(''),[created,setCreated]=useState(null),[qr,setQR]=useState(''),[origin,setOrigin]=useState(location.origin),[reader,setReader]=useState('rfid-entry');
 const [selectedEnrollmentId,setSelectedEnrollmentId]=useState(null);
 const [now,setNow]=useState(Date.now()),[plates,setPlates]=useState({});const intents=useRef(new Map()),createIntent=useRef(null);
 useEffect(()=>{if(!active)return;let cancelled=false,ws,timer,attempt=0;
  async function connect(){if(cancelled)return;try{
   const ticket=await apiRef.current('/auth/ws-ticket',{method:'POST'});if(cancelled)return;
   ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/v3-ext/qr-rfid/v1`,['smartparking.v3-ext','ticket.'+ticket.ticket]);
   ws.onmessage=e=>{if(cancelled)return;try{const data=JSON.parse(e.data);if(data.schema_version!=='qr-rfid-arrival/1')throw new Error('Sai schema extension');setView(data);setOnline(true);attempt=0}catch(err){setError(err.message);ws.close()}};
   ws.onclose=()=>{if(cancelled)return;setOnline(false);timer=setTimeout(connect,Math.min(30000,1000*2**Math.min(attempt++,5))*(1+Math.random()*.2))};ws.onerror=()=>ws.close();
  }catch(e){if(!cancelled){setError(e.message);timer=setTimeout(connect,5000)}}}
  connect();const clock=setInterval(()=>setNow(Date.now()),1000);
  return()=>{cancelled=true;clearTimeout(timer);clearInterval(clock);ws?.close();setOnline(false);setView(null);setCreated(null);setQR('');intents.current.clear()};
 },[active]);
 async function post(path,data){return apiRef.current('/ext'+path,{method:'POST',body:JSON.stringify(data)})}
 async function action(fn){setBusy(true);setError('');try{await fn()}catch(e){setError(e.message)}finally{setBusy(false)}}
 if(!active)return null;
 const enrollment=selectEnrollment(view,selectedEnrollmentId,created?.enrollment_id);
 const reads=view?.events.filter(e=>e.outcome==='ENROLLMENT_READ'&&e.challenge_id===enrollment?.challenge_id)||[];
 return <section className="panel extension-panel"><h2>RFID · Xe chờ xác minh</h2><p>{online?'Đã đồng bộ extension':'Đang đồng bộ — khóa xác nhận'} · {view?.evidence_trust||'Chưa có dữ liệu'}</p>
 {error&&<div className="form-error" role="alert">{error}</div>}
 <div className="arrival-grid">{['ENTRY','EXIT'].map(gate=>{
  const workflow=gateWorkflow(view,parkingSnapshot,gate),a=workflow.arrival;
  const event=view?.events.find(e=>e.event_id===a?.selected_read_event_id),binding=view?.bindings.find(b=>event?.uid_fingerprint&&b.uid_digest.startsWith(event.uid_fingerprint));
  const session=view?.sessions?.find(s=>s.session_id===a?.session_id||s.card_id===binding?.card_id);
  const left=a?Math.max(0,Math.ceil((Date.parse(a.expires_at)-now)/1000)):0;
  return <article key={gate}><h3>{gate}</h3><p>{a?a.state:'Không có xe chờ'}</p><p>Reader {gate==='ENTRY'?'rfid-entry':'rfid-exit'} · {event?.uid_fingerprint||'Chưa quẹt thẻ'}</p>
  {a?.state==='READY_FOR_REVIEW'&&!binding&&<p role="status">Thẻ vừa đọc chưa có liên kết tương ứng trong dữ liệu hiển thị. Kiểm tra đúng thẻ BOUND; không nhập UID tay.</p>}
  <p>Device: {view?.device_state||'UNKNOWN'} · Gate: {parkingSnapshot?.gates?.find(g=>g.gate_id===gate)?.state||'UNKNOWN'}</p>
  {workflow.hint&&<p role="status">{workflow.hint}</p>}
  {session&&<p>Phiên {session.session_id.slice(0,8)} · {session.state} · ô {session.slot_id} · {session.plate}</p>}
  {a&&<><small>Lượt {a.arrival_id.slice(0,8)} · còn {left}s</small><label>Xác nhận biển số<input value={plates[a.arrival_id]??binding?.normalized_plate??''} onChange={e=>setPlates(p=>({...p,[a.arrival_id]:e.target.value}))}/></label>
  <button className="primary" disabled={busy||!online||!left||a.state!=='READY_FOR_REVIEW'||!binding||workflow.blocked} onClick={()=>action(async()=>{
   const confirmed_plate=plates[a.arrival_id]??binding?.normalized_plate??'';const key=JSON.stringify([a.arrival_id,a.revision,a.selected_read_event_id,confirmed_plate]);if(!intents.current.has(key))intents.current.set(key,crypto.randomUUID());
   await post('/arrivals/'+a.arrival_id+'/authorize',{request_id:intents.current.get(key),expected_revision:a.revision,selected_read_event_id:a.selected_read_event_id,confirmed_plate});
  })}>Xác nhận {gate==='ENTRY'?'xe vào':'xe ra'}</button></>}
  </article>;
 })}</div>
 {view?.departures.filter(d=>!d.invalidated_at).map(d=><p key={d.departure_id}>{d.slot_id}: LEFT_SLOT_WAITING_EXIT · vẫn giữ reservation · {d.session_id.slice(0,8)}</p>)}
 {role==='ADMIN'&&<div className="enrollment-form"><h3>QR nhận một lần → quẹt RFID → liên kết thẻ</h3>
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
  {enrollment?.state==='CLAIMED'&&<><select aria-label="Reader liên kết" value={reader} onChange={e=>setReader(e.target.value)}><option value="rfid-entry">RFID ENTRY</option><option value="rfid-exit">RFID EXIT</option></select><button className="secondary" disabled={busy||!online} onClick={()=>action(()=>post('/enrollments/'+enrollment.enrollment_id+'/challenge',{reader_id:reader}))}>Chờ quẹt thẻ</button>
   {reads.map(e=><button className="primary" key={e.event_id} disabled={busy||!online} onClick={()=>action(()=>post('/enrollments/'+enrollment.enrollment_id+'/bind',{request_id:crypto.randomUUID(),expected_revision:enrollment.revision,reader_event_id:e.event_id}))}>Xác nhận liên kết {e.uid_fingerprint}</button>)}</>}
  {enrollment?.state==='CLAIMED'&&<p role="status">Bước 1: giữ hai ARRIVAL bên phải/OFF → bấm Chờ quẹt thẻ → Tap tại đúng reader → bấm Xác nhận liên kết. CLAIMED chưa phải thẻ ACTIVE và không tạo xe chờ.</p>}
 {enrollment&&<p>Đang xử lý: {enrollment.label} · {enrollment.normalized_plate} · {enrollment.state}</p>}
 {enrollment?.challenge_id&&enrollment.state==='CLAIMED'&&<p>Challenge {enrollment.reader_id}: còn {Math.max(0,Math.ceil((Date.parse(enrollment.challenge_expires_at)-now)/1000))}s. Hết hạn thì bấm Chờ quẹt thẻ lại; không cần tạo QR mới.</p>}
 {enrollment?.state==='BOUND'&&<p className="success">Thẻ ACTIVE · {enrollment.bound_card_id}</p>}
 </div>}
 </section>;
}
