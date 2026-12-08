import React,{useEffect,useRef,useState} from 'react';

export function GateRecoveryPanel({session,online,busy,action,api,confirmedPlate,reason,onMessage,requestId}) {
 const [parked,setParked]=useState(false),[open,setOpen]=useState(false),[status,setStatus]=useState(null);
 const [enabled,setEnabled]=useState(false),[loadError,setLoadError]=useState(''),[attempt,setAttempt]=useState(0);
 const [entryCheck,setEntryCheck]=useState(null);
 const apiRef=useRef(api);apiRef.current=api;
 useEffect(()=>{
  let cancelled=false,timer;
  async function refresh(){
   try{
    const data=await apiRef.current('/recovery/requests');
    if(cancelled)return;setEnabled(data.enabled);setLoadError('');
    setStatus(data.items.find(row=>row.session_id===session.session_id)||null);
    setEntryCheck(data.entry_sessions?.find(row=>row.session_id===session.session_id)||null);
   }catch{if(!cancelled){setEnabled(false);setEntryCheck(null);setLoadError('Chưa kết nối được chức năng phục hồi. Kiểm tra backend và migration mới.')}}
   if(!cancelled)timer=setTimeout(refresh,2000);
  }
  refresh();return()=>{cancelled=true;clearTimeout(timer)};
 },[session.session_id]);
 const pending=['WAITING_SENSOR','READY','ATTEMPTED','CLOSED'].includes(status?.state);
 const openAcknowledged=entryCheck?.open_acknowledged===true;
 const messages={
  WAITING_SENSOR:'Đang chờ ESP32 đọc lại presence và safety của ENTRY.',
  READY:'Thiết bị xác nhận CLEAR; backend đang kiểm tra quyền phát CLOSE.',
  ATTEMPTED:'Đã bắt đầu gửi CLOSE. Chờ ACK đóng từ ESP32, chưa coi cổng đã đóng.',
  CLOSED:'Đã nhận ACK đóng; phiên vẫn được giữ vì chưa đủ điều kiện phục hồi ACTIVE.',
  RESUMED:'Đã nhận ACK đóng và phục hồi ACTIVE; giữ nguyên thẻ và ô đỗ.',
  ERROR:'Thiết bị hoặc điều kiện an toàn từ chối. Kiểm tra presence/safety và bằng chứng ô đỗ trước khi xác minh lại.',
  TIMEOUT:'Yêu cầu đã hết hạn. Không tự gửi lại lệnh; kiểm tra kết nối và xác minh lại nếu cổng vẫn mở.',
  AMBIGUOUS:'Kết quả điều khiển chưa rõ. Giữ RECOVERY; không tự gửi lại CLOSE.',
 };
 return <section className="gate-recovery-panel" aria-label="Phục hồi cổng vào quá hạn">
  <h3>Đóng cổng và phục hồi lượt vào</h3>
  <p>ADMIN kiểm tra trực tiếp xe và thanh chắn. ESP32 sẽ đọc lại vùng cổng; BLOCKED hoặc UNKNOWN đều không được đóng. Chỉ ACK đóng hợp lệ mới cho phép phục hồi.</p>
  {loadError&&<p role="status">{loadError}</p>}
  {status&&<p role="status" data-testid="recovery-result">{messages[status.state]||status.state}</p>}
  {!openAcknowledged&&<p className="rfid-help" role="status" data-testid="entry-recovery-blocked">{entryCheck
   ?'Chưa có ACK mở ENTRY hợp lệ. Nhánh này chỉ phục hồi xe đã vào và đang đỗ; chưa hỗ trợ hủy lượt xe còn ngoài. Không xác nhận xe đang đỗ nếu xe chưa vào.'
   :'Đang kiểm tra ACK mở ENTRY từ backend. Chưa cho phép yêu cầu phục hồi.'}</p>}
  <label className="recovery-confirm"><input type="checkbox" disabled={!online||!openAcknowledged||busy||pending} checked={parked} onChange={e=>setParked(e.target.checked)}/>Đã kiểm tra đúng xe đang đỗ tại {session.slot_id}</label>
  <label className="recovery-confirm"><input type="checkbox" disabled={!online||!openAcknowledged||busy||pending} checked={open} onChange={e=>setOpen(e.target.checked)}/>Đã kiểm tra thanh chắn ENTRY và vùng đóng không còn xe hoặc người</label>
  <button className="primary" disabled={!enabled||!openAcknowledged||!online||busy||pending||!parked||!open||confirmedPlate.trim().length<5||!reason.trim()} onClick={()=>action(async()=>{
   const payload={session_id:session.session_id,expected_revision:session.revision,confirmed_plate:confirmedPlate.trim(),reason:reason.trim(),vehicle_parked_confirmed:parked,barrier_inspected:open};
   const result=await api('/recovery/requests',{method:'POST',body:JSON.stringify({...payload,request_id:requestId(['gate-recovery',payload,attempt])})});
   setStatus({...result,session_id:session.session_id});setAttempt(n=>n+1);setParked(false);setOpen(false);
   onMessage('Đã gửi yêu cầu kiểm tra an toàn tới ESP32. Chờ ACK trước khi tiếp tục.');
  })}>Kiểm tra an toàn và đóng ENTRY</button>
 </section>;
}

export function ExitRecoveryPanel({session,online,busy,action,api,confirmedPlate,reason,onMessage,requestId}) {
 const [disposition,setDisposition]=useState(''),[card,setCard]=useState(false),[location,setLocation]=useState(false),[barrier,setBarrier]=useState(false);
 const [enabled,setEnabled]=useState(false),[status,setStatus]=useState(null),[loadError,setLoadError]=useState(''),[attempt,setAttempt]=useState(0);
 const apiRef=useRef(api);apiRef.current=api;
 useEffect(()=>{
  let cancelled=false,timer;
  async function refresh(){
   try{
    const data=await apiRef.current('/recovery/requests');
    if(cancelled)return;setEnabled(data.exit_enabled===true);setLoadError('');
    setStatus(data.items.find(row=>row.session_id===session.session_id&&row.gate_id==='EXIT')||null);
   }catch{if(!cancelled){setEnabled(false);setLoadError('Chưa tải được trạng thái phục hồi EXIT. Kiểm tra kết nối rồi thử lại.')}}
   if(!cancelled)timer=setTimeout(refresh,2000);
  }
  refresh();return()=>{cancelled=true;clearTimeout(timer)};
 },[session.session_id]);
 const pending=['WAITING_SENSOR','READY','ATTEMPTED','CLOSED'].includes(status?.state);
 const messages={WAITING_SENSOR:'Đang chờ ESP32 kiểm tra lại presence và safety EXIT.',
  READY:'Vùng cổng CLEAR; backend đang kiểm tra quyền gửi CLOSE mới.',
  ATTEMPTED:'Đang chờ ACK đóng. Chưa giải phóng cổng hoặc phiên.',
  CLOSED:'Đã nhận ACK đóng nhưng chưa đủ điều kiện hoàn tất xác minh. Phiên vẫn được giữ.',
  RESUMED:'Đã lưu kết quả phục hồi. Chờ trạng thái phiên từ backend.',
  ERROR:'Điều kiện an toàn hoặc vị trí xe chưa hợp lệ. Kiểm tra lại trước khi xác minh mới.',
  TIMEOUT:'Kiểm tra đã hết hạn. Không tự gửi lại CLOSE.',
  AMBIGUOUS:'Chưa xác định được kết quả CLOSE. Giữ phiên, cần kiểm tra thực tế trước khi xác minh lại.'};
 return <section className="gate-recovery-panel" aria-label="Phục hồi cổng ra">
  <h3>Xử lý lượt xe ra bị gián đoạn</h3>
  <p>Chọn theo vị trí xe đã kiểm tra. Hai lựa chọn đều yêu cầu ESP32 đọc CLEAR và ACK đóng mới; không gửi lại OPEN cũ.</p>
  {loadError&&<p role="status">{loadError}</p>}
  {status&&<p role="status" data-testid="exit-recovery-result">{messages[status.state]||status.state}</p>}
  <label>Hướng xử lý EXIT<select aria-label="Hướng xử lý EXIT" value={disposition} disabled={busy||pending} onChange={e=>{
   setDisposition(e.target.value);setCard(false);setLocation(false);setBarrier(false);
  }}>
   <option value="">Chọn vị trí xe đã xác minh</option>
   <option value="RETRY_EXIT">Xe còn trong bãi — đưa về ô cũ và khôi phục phiên</option>
   <option value="COMPLETE_EXIT">Đã kiểm tra xe thực sự ra ngoài — hoàn tất có xác minh</option>
  </select></label>
  {disposition==='RETRY_EXIT'&&<p>Đưa đúng xe về {session.slot_id}, chờ cảm biến OCCUPIED đáng tin cậy. Sau khi phục hồi ACTIVE, xe ra bằng một lượt ARRIVAL và TAP mới; hệ thống không tự mở cổng.</p>}
  {disposition==='COMPLETE_EXIT'&&<p>ADMIN kiểm tra xe đã ra ngoài và ô {session.slot_id} EMPTY. Ô trống hoặc TAP riêng lẻ không chứng minh xe đã ra. Kết quả được lưu là xác minh thủ công, không tạo passage giả.</p>}
  <label className="recovery-confirm"><input type="checkbox" checked={card} onChange={e=>setCard(e.target.checked)}/>Đã đối chiếu đúng thẻ và xe {session.plate}</label>
  <label className="recovery-confirm"><input type="checkbox" disabled={!disposition} checked={location} onChange={e=>setLocation(e.target.checked)}/>{disposition==='COMPLETE_EXIT'?'Đã kiểm tra xe thực sự ở ngoài bãi':`Đã kiểm tra đúng xe đang đỗ lại tại ${session.slot_id}`}</label>
  <label className="recovery-confirm"><input type="checkbox" checked={barrier} onChange={e=>setBarrier(e.target.checked)}/>Đã kiểm tra vùng đóng EXIT không còn xe hoặc người</label>
  <button className="primary" disabled={!enabled||!online||busy||pending||!disposition||!card||!location||!barrier||confirmedPlate.trim().length<5||!reason.trim()} onClick={()=>action(async()=>{
   const payload={session_id:session.session_id,expected_revision:session.revision,confirmed_plate:confirmedPlate.trim(),reason:reason.trim(),
    disposition,card_verified:card,vehicle_location_confirmed:location,barrier_inspected:barrier};
   const result=await api('/exit-recovery/requests',{method:'POST',body:JSON.stringify({...payload,request_id:requestId(['exit-recovery',payload,attempt])})});
   setStatus({...result,session_id:session.session_id,gate_id:'EXIT'});setAttempt(n=>n+1);setCard(false);setLocation(false);setBarrier(false);
   onMessage('Đã gửi kiểm tra an toàn EXIT. Chờ ACK đóng và trạng thái xác minh từ backend.');
  })}>Kiểm tra an toàn và xử lý EXIT</button>
 </section>;
}
