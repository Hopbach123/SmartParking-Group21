import React,{useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {LayoutDashboard,CarFront,ArrowDownLeft,ArrowUpRight,ShieldCheck,Activity,LogOut,Plus,Search,ArrowRight,Wifi,WifiOff,ParkingCircle,AlertTriangle,Check,ChevronRight,Ticket,LockKeyhole,Menu,X,LoaderCircle} from 'lucide-react';
import './style.css';
import {SensorHealth} from './sensor-panel.jsx';
import {CapacityStrip,ParkingMap} from './operations-overview.jsx';
import {ClaimPage,EnrollmentPanel} from './enrollment.jsx';
import {demoSnapshot, demoEntry, demoExit} from './demo-state.js';
import {SystemStatus} from './system-status.jsx';
import './operations.css';

const ids=['P01','P02','P03','P04'];
const uid=()=>crypto.randomUUID();
const fmtDate=t=>t?new Date(t).toLocaleString('vi-VN',{hour:'2-digit',minute:'2-digit',day:'2-digit',month:'2-digit'}):'—';
const labels={CREATED:'Khởi tạo',RESERVED:'Đã giữ chỗ',ENTRY_PENDING:'Đang vào',ACTIVE:'Đang đỗ',EXIT_PENDING:'Đang ra',COMPLETED:'Hoàn tất',RECOVERY:'Cần xử lý',CANCELLED:'Đã hủy',UNKNOWN:'Chưa xác định',OPENING:'Đang mở',CLOSING:'Đang đóng',OPEN:'Đã mở',CLOSED:'Đã đóng',ERROR:'Lỗi'};

function CopyToken({value,onMessage,onError}){
 return <button type="button" className="secondary copy-token" onClick={async()=>{
  try{await navigator.clipboard.writeText(value);onMessage('Đã sao chép mã thẻ')}
  catch{onError('Không truy cập được clipboard. Chọn mã rồi nhấn Ctrl+C.')}
 }}>Sao chép mã thẻ</button>;
}

function App(){
 const [mode,setMode]=useState('SIMULATION'),[user,setUser]=useState(null),[page,setPage]=useState('overview'),[snap,setSnap]=useState(null),[sync,setSync]=useState(false),[error,setError]=useState(''),[toast,setToast]=useState(''),[busy,setBusy]=useState(false),[mobile,setMobile]=useState(false),[modal,setModal]=useState(null),[history,setHistory]=useState([]),[search,setSearch]=useState(''),[clock,setClock]=useState(new Date());
 const [username,setUsername]=useState(''),[password,setPassword]=useState(''),[plate,setPlate]=useState(''),[cardToken,setCardToken]=useState(''),[cardLabel,setCardLabel]=useState(''),[newToken,setNewToken]=useState(''),[receipt,setReceipt]=useState(null);
 const token=useRef(null),socket=useRef(null),alive=useRef(false),current=useRef(null),retry=useRef(0),intent=useRef(null),cardIntent=useRef(null);
 const dialog=useRef(null),busyRef=useRef(false);
 busyRef.current=busy;
 function closeModal(){if(busyRef.current)return;setModal(null);setCardToken('');setNewToken('');setReceipt(null);setError('')}
 useEffect(()=>{
  if(!modal)return;
  const previous=document.activeElement;
  const bodyOverflow=document.body.style.overflow;document.body.style.overflow='hidden';
  const focusable=()=>Array.from(dialog.current?.querySelectorAll('button:not(:disabled),input:not(:disabled),[tabindex="0"]')||[]).filter(el=>el.getClientRects().length);
  const frame=requestAnimationFrame(()=>{const input=dialog.current?.querySelector('input:not([readonly]):not(:disabled)');(input||dialog.current)?.focus()});
  function keydown(event){
   if(event.key==='Escape'){event.preventDefault();closeModal()}
   if(event.key==='Tab'){
    const nodes=focusable();const first=nodes[0],last=nodes.at(-1);
    if(!first){event.preventDefault();dialog.current?.focus();return}
    if(event.shiftKey&&(document.activeElement===first||!dialog.current?.contains(document.activeElement))){event.preventDefault();last.focus()}
    else if(!event.shiftKey&&(document.activeElement===last||!dialog.current?.contains(document.activeElement))){event.preventDefault();first.focus()}
   }
  }
  document.addEventListener('keydown',keydown);
  return()=>{cancelAnimationFrame(frame);document.removeEventListener('keydown',keydown);document.body.style.overflow=bodyOverflow;if(previous?.isConnected)previous.focus()};
 },[modal]);
 useEffect(()=>{const id=setInterval(()=>setClock(new Date()),1000);return()=>clearInterval(id)},[]);
 useEffect(()=>{if(toast){const t=setTimeout(()=>setToast(''),4500);return()=>clearTimeout(t)}},[toast]);
 async function api(path,options={}){
  const response=await fetch(path.startsWith('/anpr/')?'/api/v3-ext/anpr/v1'+path.slice(5):path.startsWith('/exit-recovery/')?path.replace('/exit-recovery','/api/v3-ext/gate-recovery/v2'):path.startsWith('/recovery/')?'/api/v3-ext/gate-recovery/v1'+path.slice(9):path.startsWith('/ext/')?'/api/v3-ext/qr-rfid/v1'+path.slice(4):'/api/v3'+path,{...options,headers:{'Content-Type':'application/json',...(token.current?{Authorization:'Bearer '+token.current}:{}),...options.headers},cache:'no-store'});
  const data=response.status===204?null:await response.json().catch(()=>null);
  if(!response.ok){if(response.status===401){token.current=null;setUser(null);setSync(false)}const code=data?.error?.code;const messages={AUTH_INVALID:'Phiên đăng nhập không hợp lệ. Vui lòng đăng nhập lại.',CREDENTIAL_MISMATCH:'Thông tin thẻ hoặc biển số không khớp.',FORBIDDEN:'Tài khoản không có quyền thực hiện thao tác này.',INVALID_CREDENTIALS:'Tên đăng nhập hoặc mật khẩu không đúng.'};const failure=new Error(messages[code]||code||`Máy chủ chưa xử lý được yêu cầu (${response.status}). Vui lòng thử lại.`);failure.code=code;throw failure}
  return data;
 }
 function apply(data){
  if(!data||data.schema_version!=='3.0'||data.slots?.length!==4||new Set(data.slots.map(s=>s.slot_id)).size!==4||data.gates?.length!==2)throw new Error('Snapshot không hợp lệ');
  const prev=current.current;if(prev&&prev.stream_id===data.stream_id&&data.revision<prev.revision)return;
  current.current=data;setSnap(data);
 }
 function stop(){alive.current=false;socket.current?.close();socket.current=null;setSync(false)}
 async function historyRefresh(){if(token.current&&user?.role!=='SIMULATION'){try{setHistory((await api('/sessions?limit=100')).items)}catch(e){setError(e.message)}}}
 useEffect(()=>{
  if(mode==='DEMO'){stop();current.current=null;setSnap(demoSnapshot());setSync(true);return}
  if(!user)return;
  alive.current=true;let cancelled=false;let timer;let lastPacket=Date.now();let watchdog;let refreshing=false;
  async function connect(){
   if(cancelled||!alive.current)return;setSync(false);
   try{
    const ticket=await api('/auth/ws-ticket',{method:'POST'});if(cancelled||!alive.current)return;
    clearTimeout(timer);
    const ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws/v3/parking`,['smartparking.v3','ticket.'+ticket.ticket]);socket.current=ws;
    const buffer=[];let restReady=false;const deadline=setTimeout(()=>ws.close(),10000);
    ws.onmessage=event=>{
     if(cancelled||socket.current!==ws)return;
     try{
      const message=JSON.parse(event.data);if(message.type!=='parking.snapshot'||message.stream_id!==message.data?.stream_id||message.revision!==message.data?.revision)throw new Error('Snapshot không đồng nhất');
      lastPacket=Date.now();
      if(!restReady){if(buffer.length>=64)throw new Error('Snapshot queue overflow');buffer.push(message.data);return}
      if(current.current&&current.current.stream_id!==message.stream_id){ws.close();return}
      apply(message.data);setSync(true);
     }catch(e){setError(e.message);ws.close()}
    };
    ws.onopen=async()=>{
     lastPacket=Date.now();
     try{
      const data=await api('/parking/snapshot');if(cancelled||socket.current!==ws)return;current.current=null;apply(data);
      for(const item of buffer){if(item.stream_id!==data.stream_id){ws.close();return}apply(item)}
      restReady=true;setSync(true);retry.current=0;setError('');clearTimeout(deadline);historyRefresh();
     }catch(e){setError(e.message);ws.close()}
    };
    ws.onclose=()=>{clearTimeout(deadline);if(cancelled||socket.current!==ws)return;setSync(false);if(alive.current){const delay=Math.min(30000,1000*2**retry.current++)*(1+Math.random()*.2);timer=setTimeout(connect,delay)}};
    ws.onerror=()=>ws.close();
   }catch(e){if(cancelled)return;setError(e.message);if(alive.current)timer=setTimeout(connect,5000)}
  }
  async function checkVisible(){
   if(document.hidden||cancelled||refreshing||Date.now()-lastPacket<=10000||socket.current?.readyState!==WebSocket.OPEN)return;
   refreshing=true;setSync(false);
   try{const data=await api('/parking/snapshot');if(cancelled)return;apply(data);lastPacket=Date.now();setSync(true)}
   catch(e){if(!cancelled){setError(e.message);socket.current?.close()}}
   finally{refreshing=false}
  }
  document.addEventListener('visibilitychange',checkVisible);
  connect();watchdog=setInterval(()=>{if(!document.hidden&&!refreshing&&Date.now()-lastPacket>10000){setSync(false);socket.current?.close()}},1000);
  return()=>{cancelled=true;document.removeEventListener('visibilitychange',checkVisible);clearTimeout(timer);clearInterval(watchdog);stop()};
 },[user,mode]);
 // History updates after state transitions, independently of the full snapshot.
 useEffect(()=>{if(user&&mode!=='DEMO'&&page==='sessions')historyRefresh()},[snap?.revision,page]);
 async function login(e){e.preventDefault();setBusy(true);setError('');try{const result=await api('/auth/login',{method:'POST',body:JSON.stringify({username,password})});token.current=result.access_token;setPassword('');setUser(await api('/auth/me'));current.current=null}catch(e){setError(e.message)}finally{setBusy(false)}}
 async function logout(){try{if(mode!=='DEMO')await api('/auth/logout',{method:'POST'})}catch{}stop();token.current=null;setUser(null);setSnap(null);setCardToken('');setNewToken('');setReceipt(null);intent.current=null;cardIntent.current=null}
 function openScan(kind){setModal(kind);setError('');setPlate('');setCardToken('');intent.current=null}
 function feedback(message){setToast(message);setModal(null)}
 async function submitScan(e){
  e.preventDefault();setBusy(true);setError('');
  try{
   if(mode==='DEMO'){
    if(modal==='entry'){
     const result=demoEntry(snap,plate);setSnap(result.snapshot);setHistory(h=>[result.session,...h]);feedback('DEMO: xe đã vào vị trí '+result.session.slot_id);
    }else{
     const result=demoExit(snap,plate);setSnap(result.snapshot);setHistory(h=>h.map(x=>x.session_id===result.session.session_id?result.session:x));feedback('DEMO: xe đã ra');
    }return;
   }
   if(!sync)throw new Error('Đang mất đồng bộ. Vui lòng chờ kết nối.');
   const values={plate,card_token:cardToken};const key=JSON.stringify(values);
   if(!intent.current||intent.current.key!==key)intent.current={key,request_id:uid()};
   const result=await api(`/${modal}/scan`,{method:'POST',body:JSON.stringify({...values,request_id:intent.current.request_id})});
   feedback(`Đã nhận yêu cầu ${modal==='entry'?'vào':'ra'} · ${result.assigned_slot}. Chờ đủ bằng chứng qua cổng.`);setCardToken('');intent.current=null;historyRefresh();
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 function generateToken(){const bytes=crypto.getRandomValues(new Uint8Array(32));return btoa(String.fromCharCode(...bytes)).replaceAll('+','-').replaceAll('/','_').replaceAll('=','')}
 function openCard(){setModal('card');setNewToken(generateToken());setCardLabel('');setReceipt(null);cardIntent.current=null;setError('')}
 async function registerCard(e){e.preventDefault();setBusy(true);setError('');try{const key=JSON.stringify([cardLabel,newToken]);if(cardIntent.current?.key!==key)cardIntent.current={key,request_id:uid()};const result=mode==='DEMO'?{card_id:uid(),label:cardLabel,status:'ACTIVE'}:await api('/admin/cards',{method:'POST',body:JSON.stringify({request_id:cardIntent.current.request_id,label:cardLabel,card_token:newToken})});setReceipt(result);setToast('Đã đăng ký thẻ. Lưu mã mô phỏng trước khi đóng.') }catch(e){setError(e.message)}finally{setBusy(false)}}
 const canScan=mode==='DEMO';
 const liveReady=sync&&snap?.connection?.synchronized&&snap?.connection?.device==='ONLINE';
 const sessions=page==='sessions'?history:snap?.sessions||[];
 const filtered=sessions.filter(s=>s.plate?.toLowerCase().includes(search.toLowerCase()));const nav=[['overview','Tổng quan',LayoutDashboard],['cards','Thẻ & QR',Ticket],['sessions','Lượt gửi xe',CarFront],['alerts','Cảnh báo',AlertTriangle],['about','Thông tin dự án',ShieldCheck]];

 return <div className="app-shell">
  <aside className={`sidebar ${mobile?'visible':''}`}>
   <a className="brand" href="#" onClick={e=>{e.preventDefault();setPage('overview')}}><span className="brand-mark"><ParkingCircle size={28}/></span><span>SmartParking<small>GROUP 21 · IOT PROJECT</small></span></a>
   <div className="workspace"><span className="workspace-icon">21</span><div>Không gian vận hành<small>Bãi xe thông minh · v3</small></div><ChevronRight size={15}/></div>
   <p className="nav-caption">KHÔNG GIAN LÀM VIỆC</p>
   <nav>{nav.map(([id,title,Icon])=><button key={id} className={page===id?'active':''} onClick={()=>{setPage(id);setMobile(false)}}><Icon size={19}/>{title}{id==='alerts'&&snap?.open_alert_count>0&&<span className="nav-count">{snap.open_alert_count}</span>}</button>)}</nav>
   <div className="sidebar-bottom"><div className="device-signature"><ShieldCheck size={17}/><span>ESP32 <small>Wokwi · 4 ô · 2 cổng</small></span></div><div className="profile"><div className="avatar">{user?.username?.slice(0,2).toUpperCase()||'21'}</div><div><strong>{mode==='DEMO'?'Khách trải nghiệm':user?.username||'Chưa đăng nhập'}</strong><small>{mode==='DEMO'?'DEMO LOCAL':user?.role||'Secure workspace'}</small></div>{user&&<button aria-label="Đăng xuất" onClick={logout}><LogOut size={17}/></button>}</div></div>
  </aside>
  {mobile&&<div className="overlay" onClick={()=>setMobile(false)}/>}
  <div className="main-shell"><header className="topbar"><div className="breadcrumb"><button className="menu-btn" onClick={()=>setMobile(true)} aria-label="Mở menu"><Menu/></button><span>Workspace</span><ChevronRight size={14}/><strong>{nav.find(n=>n[0]===page)?.[1]}</strong></div><div className="top-actions"><span className={`connection ${mode==='DEMO'||liveReady?'online':''}`}>{mode==='DEMO'||liveReady?<Wifi size={14}/>:<WifiOff size={14}/>} {mode==='DEMO'?'DEMO cục bộ':!sync?'Chưa đồng bộ':liveReady?'Đã đồng bộ':'Chờ thiết bị'}</span><div className="clock">{clock.toLocaleTimeString('vi-VN',{hour:'2-digit',minute:'2-digit'})}<small>{clock.toLocaleDateString('vi-VN')}</small></div><span className="avatar tiny">G21</span></div></header>
  <main aria-busy={busy}>
   <section className="page-heading"><div><div className="eyebrow"><span/> SMART PARKING SYSTEM</div><h1>{page==='overview'?'Điều hành bãi xe':nav.find(n=>n[0]===page)?.[1]}</h1><p>Giám sát vị trí · Xác minh xe · Điều phối cổng</p></div><div className="mode-switch"><button className={mode!=='DEMO'?'selected':''} onClick={()=>{if(mode==='DEMO'){setMode('SIMULATION');current.current=null;setHistory([]);setSnap(null)}}}><span/>Kết nối hệ thống</button><button className={mode==='DEMO'?'selected':''} onClick={()=>{stop();setMode('DEMO');setHistory([])}}>DEMO</button></div></section>
   {mode==='DEMO'&&<div className="demo-notice"><Activity size={17}/><span><strong>Chế độ trải nghiệm cục bộ.</strong> Dữ liệu minh họa, không kết nối PostgreSQL, MQTT hoặc điều khiển thiết bị.</span><button onClick={()=>{setSnap(demoSnapshot());setHistory([])}}>Đặt lại DEMO</button></div>}
   {mode!=='DEMO'&&!user?<section className="login-layout"><div className="login-visual"><span className="pill">SMARTPARKING V3</span><h2>Ít thao tác hơn.<br/>Nhiều kiểm soát hơn.</h2><p>Một góc nhìn thống nhất cho vị trí đỗ, cổng vào, cổng ra và các phiên đang hoạt động.</p><div className="mini-lot">{ids.map((id,i)=><div key={id} className={i===1?'parked':''}><CarFront size={40}/><span>{id}</span></div>)}</div><div className="visual-footer"><ShieldCheck size={17}/> Môi trường mô phỏng độc lập · 4 vị trí · 2 cổng</div></div><form className="login-card" onSubmit={login}><div className="form-icon"><LockKeyhole/></div><h2>Chào mừng trở lại</h2><p>Đăng nhập tài khoản được quản trị viên cấp.</p><label>Tên đăng nhập<input value={username} onChange={e=>setUsername(e.target.value)} autoComplete="username" placeholder="Tài khoản của bạn" required/></label><label>Mật khẩu<input type="password" value={password} onChange={e=>setPassword(e.target.value)} autoComplete="current-password" placeholder="Nhập mật khẩu" required minLength={12}/></label>{error&&<div className="form-error" role="alert">{error}</div>}<button className="primary full" disabled={busy}>{busy?<LoaderCircle className="spin" size={18}/>:<ArrowRight size={18}/>}Đăng nhập hệ thống</button><span className="login-foot">Không có tài khoản mặc định. Liên hệ quản trị viên dự án.</span><button type="button" className="text-btn" onClick={()=>setMode('DEMO')}>Khám phá giao diện DEMO <ArrowRight size={15}/></button></form></section>:<>
   {error&&!modal&&<div className="form-error global-error" role="alert">{error}<button onClick={()=>setError('')} aria-label="Đóng"><X size={16}/></button></div>}
   {mode!=='DEMO'&&!snap&&<div className="demo-notice" role="status"><LoaderCircle className="spin" size={17}/>Đang đồng bộ hệ thống…</div>}
   <SensorHealth snapshot={snap} wsConnected={sync} demo={mode==='DEMO'} now={clock.getTime()}/>
   <div className={'operations-area '+(page==='cards'?'inventory-view':'')} hidden={!['overview','cards'].includes(page)}>
    {page==='overview'&&<CapacityStrip snapshot={snap}/>}
    <div className={'operations-board '+(mode==='DEMO'?'demo-board':'')}>
     <div className="map-column" hidden={page!=='overview'}><ParkingMap snapshot={snap} now={clock.getTime()} demo={mode==='DEMO'}/></div>
     <EnrollmentPanel key={user?.user_id||'guest'} section={page} api={api} role={user?.role} parkingSnapshot={snap} parkingSync={sync} active={mode!=='DEMO'&&!!user&&['ADMIN','OPERATOR'].includes(user.role)}/>
     {mode==='DEMO'&&page==='overview'&&<section className="panel demo-gate-controls"><div className="ops-section-head"><h2>Trải nghiệm thao tác</h2><span className="badge info">DEMO</span></div>{['ENTRY','EXIT'].map(g=><button key={g} className="secondary" disabled={!canScan||(g==='ENTRY'&&snap?.available===0)} onClick={()=>openScan(g==='ENTRY'?'entry':'exit')}>{g==='ENTRY'?<ArrowDownLeft/>:<ArrowUpRight/>}{g==='ENTRY'?'Tiếp nhận xe vào':'Xác nhận xe ra'}<ArrowRight size={16}/></button>)}</section>}
     {mode==='DEMO'&&page==='cards'&&<section className="panel demo-gate-controls"><h2>Thẻ mô phỏng</h2><p>Thẻ DEMO chỉ sử dụng trong trình duyệt.</p><button className="primary" onClick={openCard}><Plus size={16}/>Đăng ký thẻ</button></section>}
    </div>
   </div>
   {(page==='overview'||page==='sessions')&&<section className="panel sessions-panel"><div className="panel-heading"><div><h2>{page==='overview'?'Phiên đang hoạt động':'Lịch sử gửi xe'} <span className="count">{sessions.length}</span></h2><p>Theo dõi theo biển số, vị trí và trạng thái xác nhận</p></div><div className="table-actions"><label className="search-field"><Search size={16}/><input aria-label="Tìm biển số" placeholder="Tìm biển số…" value={search} onChange={e=>setSearch(e.target.value)}/></label>{mode==='DEMO'?<button className="secondary" onClick={openCard}><Plus size={16}/> Đăng ký thẻ</button>:null}{page==='overview'&&<button className="text-btn" onClick={()=>setPage('sessions')}>Xem tất cả <ChevronRight size={15}/></button>}</div></div><div className="table-scroll"><table><thead><tr><th>BIỂN SỐ</th><th>VỊ TRÍ</th><th>GIỜ VÀO</th><th>GIỜ RA</th><th>TRẠNG THÁI</th></tr></thead><tbody>{filtered.map(s=><tr key={s.session_id}><td><span className="plate"><CarFront size={16}/>{s.plate}</span></td><td><span className="slot-chip">{s.slot_id}</span></td><td>{fmtDate(s.entry_at||s.created_at)}</td><td>{fmtDate(s.exit_at)}</td><td><span className={`badge ${s.state==='ACTIVE'||s.state==='COMPLETED'?'ok':s.state==='RECOVERY'?'warn':'info'}`}>{labels[s.state]||s.state}</span></td></tr>)}</tbody></table>{filtered.length===0&&<div className="empty-state"><CarFront size={30}/><strong>Chưa có lượt xe {search?'phù hợp':'đang hoạt động'}</strong><p>{search?'Thử tìm bằng biển số khác.':'Tiếp nhận xe mới để bắt đầu phiên gửi xe.'}</p></div>}</div></section>}
   {page==='alerts'&&<section className="panel"><div className="panel-heading"><div><h2>Trung tâm cảnh báo</h2><p>Acknowledge cảnh báo không giải phóng phiên RECOVERY.</p></div><span className="zone-tag">{snap?.open_alert_count||0} CHƯA GIẢI QUYẾT</span></div>{snap?.alerts?.length?snap.alerts.map(a=><div className="alert-row" key={a.alert_id}><span className="kpi-icon amber"><AlertTriangle size={20}/></span><div><strong>{a.code}</strong><p>{a.entity_id} · {a.occurrences} lần ghi nhận</p></div><span className="badge warn">{a.status}</span>{a.status==='OPEN'&&mode!=='DEMO'&&<button className="secondary" onClick={async()=>{try{await api(`/alerts/${a.alert_id}/acknowledge`,{method:'POST',body:JSON.stringify({request_id:uid(),expected_revision:a.revision,reason:'Đã xem cảnh báo tại dashboard'})});setToast('Đã ghi nhận cảnh báo')}catch(e){setError(e.message)}}}>Đã xem</button>}</div>):<div className="empty-state"><ShieldCheck size={36}/><strong>Không có cảnh báo đang mở</strong><p>Hệ thống sẽ hiển thị tại đây khi phát hiện sự cố.</p></div>}</section>}
   {page==='about'&&<section className="panel about-panel"><span className="brand-mark"><ParkingCircle size={36}/></span><h2>SmartParking · Group 21</h2><p>Bốn vị trí đỗ, hai cổng độc lập và nhận diện biển số có nhân viên xác nhận.</p><div className="about-grid">{[['PostgreSQL','Giao dịch cùng session giữ lease'],['MQTT QoS1','Telemetry và application ACK'],['Wokwi ESP32','Bốn ô đỗ và hai đầu đọc RFID'],['ANPR','OCR ảnh độc lập tại ENTRY / EXIT']].map(([a,b])=><article key={a}><ShieldCheck size={21}/><strong>{a}</strong><p>{b}</p></article>)}</div><div className="demo-notice">Ảnh mô phỏng được gắn nhãn riêng. Camera thật chưa được xác minh.</div></section>}
   {page==='about'&&mode!=='DEMO'&&user&&<SystemStatus api={api} role={user.role} snapshot={snap}/>}
   </>}
   <footer className="footer"><span>© 2026 SmartParking · Group 21</span><span>IoT Project <i/> PostgreSQL · MQTT · React 2D</span></footer>
  </main></div>
  {modal&&<div className="modal-backdrop"><section className="modal" ref={dialog} tabIndex={-1} role="dialog" aria-modal="true" aria-label={modal==='card'?'Đăng ký thẻ':'Yêu cầu qua cổng'}><button className="close-modal" disabled={busy} onClick={closeModal} aria-label="Đóng"><X size={20}/></button><span className="form-icon">{modal==='card'?<Ticket/>:modal==='entry'?<ArrowDownLeft/>:<ArrowUpRight/>}</span><h2>{modal==='card'?'Đăng ký thẻ mô phỏng':modal==='entry'?'Tiếp nhận xe vào':'Xác nhận xe ra'}</h2><p>{modal==='card'?'Mã thẻ chỉ giữ trong bộ nhớ trình duyệt. Backend chỉ lưu hash.':modal==='entry'?'Hệ thống sẽ giữ vị trí và gửi OPEN intent.':'Thẻ và biển số phải khớp phiên ACTIVE đang giữ chỗ.'}</p>{modal==='card'?<form onSubmit={registerCard}><label>Nhãn thẻ<input value={cardLabel} onChange={e=>setCardLabel(e.target.value)} required maxLength={80} disabled={!!receipt}/></label><label>Mã mô phỏng<input readOnly value={newToken} onFocus={e=>e.target.select()}/></label><CopyToken value={newToken} onMessage={setToast} onError={setError}/><div className="demo-notice">Hãy lưu mã này để dùng lúc xe vào/ra. Đóng hộp thoại sẽ xóa mã khỏi bộ nhớ giao diện.</div>{receipt?<div className="success"><Check size={18}/> Đã đăng ký · {receipt.card_id}</div>:<button className="primary full" disabled={busy}>{busy?<LoaderCircle size={17} className="spin"/>:<Plus size={17}/>}Đăng ký thẻ</button>}</form>:<form onSubmit={submitScan}><label>Biển số xe<input value={plate} onChange={e=>setPlate(e.target.value)} placeholder="51A-123.45" required minLength={5} maxLength={20}/></label><label>Mã thẻ mô phỏng<input value={cardToken} onChange={e=>setCardToken(e.target.value)} placeholder={mode==='DEMO'?'Nhập mã bất kỳ cho DEMO':'Mã base64url 43 ký tự'} required autoComplete="off"/></label><button className="primary full" disabled={busy||!canScan}>{busy?<LoaderCircle size={17} className="spin"/>:<ArrowRight size={17}/>}Gửi yêu cầu {modal==='entry'?'vào':'ra'}</button></form>}{error&&<div className="form-error" role="alert">{error}</div>}</section></div>}
  {toast&&<div className="toast" role="status"><Check size={18}/>{toast}</div>}
 </div>
}
createRoot(document.getElementById('root')).render(location.hash.startsWith('#claim=')?<ClaimPage/>:<App/>);
