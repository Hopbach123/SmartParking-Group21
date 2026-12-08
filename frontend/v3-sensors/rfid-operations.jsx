import React, {useState} from 'react';
import {GateRecoveryPanel,ExitRecoveryPanel} from './gate-recovery.jsx';
import {CreditCard,LockKeyhole} from 'lucide-react';

const cardLabels = {
 AVAILABLE:'Khả dụng', IN_USE:'Đang sử dụng', RETURN_PENDING:'Chờ thu hồi',
 LOST:'Đã báo mất', BLOCKED:'Bị khóa',
};

export const stageLabels = {
 ENTRY_AUTHORIZED:'Đã cho vào', PASSING_ENTRY:'Đang qua cổng vào',
 INSIDE_WAITING_SLOT:'Đã vào bãi, chưa xác nhận đỗ', PARKED:'Đang đỗ',
 WAITING_EXIT:'Đã rời ô, đang giữ chỗ đến khi xe ra', EXIT_AUTHORIZED:'Đã cho ra',
 PASSING_EXIT:'Đang qua cổng ra', RECOVERY:'Cần phục hồi',
};

const explanations = {
 ARRIVAL_NOT_CURRENT:'Lượt chờ đã đổi hoặc hết hạn. Kiểm tra ARRIVAL và quẹt lại thẻ.',
 READER_EVIDENCE_REQUIRED:'Chưa có lượt đọc hợp lệ. Chờ đầu đọc sẵn sàng rồi TAP đúng thẻ.',
 DEVICE_UNTRUSTED:'Thiết bị chưa đồng bộ. Chờ kết nối ổn định rồi thử lại.',
 READER_BUSY:'Đầu đọc đang phục vụ xe chờ. Dùng đầu đọc còn rảnh.',
 RFID_ALREADY_BOUND:'UID này đã được đăng ký. Dùng thẻ đã có hoặc chọn một thẻ khác.',
 CARD_OR_PLATE_MISMATCH:'Thẻ hoặc biển số không khớp với lượt gửi xe.',
 SESSION_OR_PLATE_MISMATCH:'Biển số không khớp với phiên đã chọn.',
 CARD_RETURN_PENDING:'Thẻ đang chờ thu hồi. Xác nhận đã nhận lại thẻ trong Kho thẻ.',
 CARD_RETURN_NOT_READY:'Chỉ thu hồi thẻ sau khi phiên hoàn tất.',
 CARD_IN_USE:'Thẻ đang giữ một phiên gửi xe.',
 CARD_LOST:'Thẻ đã báo mất.',
 CARD_BLOCKED:'Thẻ đang bị khóa.',
 GATE_BUSY:'Cổng đang giữ một lượt xe. Chờ cổng hoàn tất hoặc xử lý phục hồi.',
 GATE_UNTRUSTED:'Cổng chưa xác nhận trạng thái đóng.',
 PARKING_CAPACITY_EXHAUSTED:'Bãi đã hết ô có thể cấp.',
 SLOT_MOVE_OBSERVATIONS_REQUIRED:'Cần quan sát tin cậy ô cũ trống và ô mới có xe.',
 SLOT_ALREADY_RESERVED:'Ô đích đang được một phiên khác giữ.',
 ENTRY_EVIDENCE_REQUIRED:'Cần hoàn tất lượt qua cổng ENTRY và xác nhận ô được cấp trống.',
 RECOVERY_EVIDENCE_REQUIRED:'Chưa đủ bằng chứng để tiếp tục phiên. Ô và thẻ vẫn được giữ.',
 RECOVERY_ALREADY_PENDING:'Đã có yêu cầu phục hồi đang xử lý. Chờ kết quả từ ESP32.',
 RECOVERY_SCOPE_UNSUPPORTED:'Trạng thái phiên chưa phù hợp với cách phục hồi này.',
 RECOVERY_OWNER_MISMATCH:'Quyền xử lý cổng hoặc phiên đã thay đổi. Tải trạng thái mới trước khi xác minh.',
 REVISION_CONFLICT:'Dữ liệu vừa thay đổi. Xem trạng thái mới rồi xác nhận lại.',
 DATABASE_UNAVAILABLE:'Chưa kết nối được PostgreSQL. Các thao tác đang tạm khóa.',
};
export const rfidError = code => explanations[code] || code;

export function RFIDInventory({view, role, online, busy, now, api, post, action, requestId, onMessage, compact=false}) {
 const [query,setQuery]=useState('');
 const [label,setLabel]=useState('');
 const [reader,setReader]=useState('rfid-entry');
 const [requested,setRequested]=useState(null);
 const [reason,setReason]=useState('');
 const [history,setHistory]=useState(null);
 const cards=view?.pool_cards||[];
 const matched=cards.filter(card=>compact?card.state==='RETURN_PENDING':[card.label,card.plate,card.fingerprint].some(value=>value?.toLowerCase().includes(query.trim().toLowerCase())));
 const intake=view?.pool_intakes?.find(row=>row.challenge_id===requested?.challenge_id);
 const age=Math.max(0,Math.ceil(((Date.parse(intake?.expires_at)||requested?.expiresAt||0)-now)/1000));
 const events=(view?.events||[]).filter(event=>event.challenge_id===intake?.challenge_id);
 const armed=events.some(event=>event.outcome==='ENROLLMENT_ARMED');
 const reading=events.find(event=>event.outcome==='ENROLLMENT_READ');
 const canRegister=online&&armed&&age>0&&reading&&!reading.card_id;
 const admin=role==='ADMIN';

 const applyCard=(card,verb)=>action(async()=>{
  const payload={action:verb,session_id:verb==='RETURN'?card.session_id:null,reason:verb==='RETURN'?'':reason.trim()};
  await post('/cards/'+card.card_id+'/actions',{...payload,request_id:requestId([card.card_id,payload])});
  onMessage(verb==='RETURN'?'Đã ghi nhận thu hồi thẻ.': 'Đã ghi nhận thay đổi trạng thái thẻ.');
  setReason('');
 });

 if(compact&&!matched.length)return null;
 return <section className={'rfid-inventory '+(compact?'return-tray':'')} id="rfid-inventory" aria-labelledby="inventory-title">
  <div className="rfid-section-head">
   <div><h3 id="inventory-title">{compact?'Thu hồi thẻ':'Kho thẻ luân chuyển'}</h3>{!compact&&<p>{cards.filter(card=>card.state==='AVAILABLE').length} khả dụng · {cards.filter(card=>card.state==='RETURN_PENDING').length} chờ thu hồi</p>}</div>
   {!compact&&<label>Tìm thẻ<input type="search" value={query} onChange={event=>setQuery(event.target.value)} placeholder="Nhãn hoặc biển số" /></label>}
  </div>
  {admin&&!compact&&<details>
   <summary>Đăng ký thẻ từ đầu đọc</summary>
   <form className="rfid-inline-form" onSubmit={event=>{
    event.preventDefault();
    action(async()=>{
     const challenge=await post('/cards/challenges',{label:label.trim(),reader_id:reader});
     setRequested({...challenge,expiresAt:Date.now()+challenge.ttl_seconds*1000});
    });
   }}>
    <label>Nhãn thẻ<input value={label} onChange={event=>setLabel(event.target.value)} required maxLength={80} placeholder="Thẻ 01" /></label>
    <label>Đầu đọc<select value={reader} onChange={event=>setReader(event.target.value)}><option value="rfid-entry">RFID ENTRY</option><option value="rfid-exit">RFID EXIT</option></select></label>
    <button className="secondary" disabled={!online||busy||!label.trim()}>{busy?'Đang xử lý…':'Chờ quẹt thẻ'}</button>
   </form>
   {requested&&<div className="rfid-help">
    <p role="status">{age===0?'Lượt chờ hết hạn. Bấm Chờ quẹt thẻ để thử lại.'
     :!armed?'Đang chờ đầu đọc xác nhận. Giữ công tắc ARRIVAL của đầu đọc ở OFF.'
     :reading?.card_id?'Thẻ vừa đọc đã có trong hệ thống. Chọn thẻ khác.'
     :reading?'Đã đọc thẻ. Kiểm tra mã nhận diện rồi đăng ký.':`Đầu đọc ${requested.reader_id} đã sẵn sàng. TAP thẻ trong ${age}s.`}</p>
    {canRegister&&<button type="button" className="primary" disabled={busy} onClick={()=>action(async()=>{
     await post('/cards/challenges/'+requested.challenge_id+'/register',{
      request_id:requestId([requested.challenge_id,reading.event_id]),reader_event_id:reading.event_id,
     });
     setRequested(null);setLabel('');onMessage('Đã thêm thẻ vào kho.');
    })}>Đăng ký thẻ {reading.uid_fingerprint}</button>}
   </div>}
  </details>}
  {admin&&!compact&&cards.some(card=>['AVAILABLE','BLOCKED'].includes(card.state))&&<details className="card-status-tools"><summary><LockKeyhole size={14}/>Khóa / báo mất thẻ</summary><label className="rfid-reason">Lý do khóa, mở khóa hoặc báo mất<input value={reason} maxLength={300} onChange={event=>setReason(event.target.value)} placeholder="Nhập lý do trước khi đổi trạng thái" /></label></details>}
  {!matched.length?<p>{query?'Không tìm thấy thẻ phù hợp.':'Kho chưa có thẻ luân chuyển.'}</p>:<ul className="rfid-card-list">
   {matched.map(card=><li key={card.card_id}>
    <div className="inventory-card-name"><span className={'inventory-card-icon '+(card.label==='Green'?'green':'blue')}><CreditCard size={22}/></span><div><strong>{card.label}</strong><p>{card.plate||(!compact?card.fingerprint:'Đã hoàn tất lượt xe')}{card.plate&&` · ${card.slot_id}`}</p></div></div>
    <span className={`badge ${card.state==='AVAILABLE'?'ok':card.state==='IN_USE'?'info':'warn'}`}>{cardLabels[card.state]||card.state}</span>
    <div className="rfid-actions">
     {card.state==='RETURN_PENDING'&&<button className="primary" type="button" disabled={busy||!online} onClick={()=>applyCard(card,'RETURN')}>Xác nhận đã nhận thẻ</button>}
     {admin&&card.state==='AVAILABLE'&&<><button className="secondary" type="button" disabled={busy||!online||!reason.trim()} onClick={()=>applyCard(card,'BLOCK')}>Khóa thẻ</button><button className="secondary" type="button" disabled={busy||!online||!reason.trim()} onClick={()=>applyCard(card,'LOST')}>Báo mất</button></>}
     {admin&&card.state==='BLOCKED'&&<button className="secondary" type="button" disabled={busy||!online||!reason.trim()} onClick={()=>applyCard(card,'UNBLOCK')}>Mở khóa</button>}
     <button className="text-btn" type="button" disabled={busy||!online} onClick={()=>action(async()=>{
      setHistory({label:card.label,...await api('/ext/cards/'+card.card_id+'/history')});
     })}>Lịch sử</button>
    </div>
   </li>)}
  </ul>}
  {history&&<div className="rfid-history">
   <h4>Lịch sử {history.label}</h4><button type="button" className="text-btn" onClick={()=>setHistory(null)}>Đóng lịch sử</button>
   {history.sessions.length?<ul>{history.sessions.map(session=><li key={session.session_id}>{session.plate} · {session.slot_id} · {session.state}{session.returned_at&&' · Đã thu hồi thẻ'}</li>)}</ul>:<p>Chưa có lượt gửi xe.</p>}
   <ul>{history.actions.map(log=><li key={log.received_at+log.action}>{new Date(log.received_at).toLocaleString('vi-VN')} · {log.action}{log.details?.reason&&` · ${log.details.reason}`}</li>)}</ul>
  </div>}
 </section>;
}

export function SessionExceptions({view, parkingSnapshot, role, online, busy, action, post, api, requestId, onMessage}) {
 const [selected,setSelected]=useState('');
 const [plate,setPlate]=useState('');
 const [target,setTarget]=useState('');
 const [reason,setReason]=useState('');
 const sessions=(view?.sessions||[]).filter(session=>session.state==='ACTIVE'||
  session.stage==='INSIDE_WAITING_SLOT'||(role==='ADMIN'&&session.state==='RECOVERY'));
 const session=sessions.find(s=>s.session_id===selected);
 const recovery=session?.state==='RECOVERY';
 const targets=(parkingSnapshot?.slots||[]).filter(slot=>slot.slot_id!==session?.slot_id&&slot.occupancy==='OCCUPIED'&&slot.trusted&&!slot.reserved_by);
 const disabled=!online||busy||!session||plate.trim().length<5||!reason.trim();
 const submit=verb=>action(async()=>{
  const payload={action:verb,expected_revision:session.revision,confirmed_plate:plate.trim(),reason:reason.trim(),target_slot:verb==='MOVE_SLOT'?target:null};
  await post('/sessions/'+session.session_id+'/review',{...payload,request_id:requestId([session.session_id,payload])});
  setReason('');setTarget('');onMessage(verb==='PRESERVE_HOLD'
   ?'Đã lưu ghi nhận. Phiên vẫn cần phục hồi; cổng, ô và thẻ tiếp tục được giữ.'
   :verb==='RESUME_ACTIVE'?'Đã xác nhận xe đang đỗ và khôi phục phiên ACTIVE.'
   :'Đã cập nhật vị trí đỗ theo xác minh.');
 });
 if(!sessions.length)return null;
 return <details className="rfid-exceptions" id="session-exceptions">
  <summary>Điều chỉnh ô và phục hồi phiên</summary>
  <div className="rfid-inline-form">
   <label>Phiên gửi xe<select aria-label="Phiên gửi xe" value={selected} onChange={event=>{setSelected(event.target.value);setPlate('');setTarget('');setReason('')}}>
    <option value="">Chọn phiên</option>{sessions.map(s=><option value={s.session_id} key={s.session_id}>{s.plate} · {s.slot_id} · {stageLabels[s.stage]||s.state}</option>)}
   </select></label>
   {session&&<>
    <label>Biển số đã đối chiếu<input value={plate} onChange={event=>setPlate(event.target.value)} maxLength={20}/></label>
    {!recovery&&<label>Ô xe đang đỗ<select value={target} onChange={event=>setTarget(event.target.value)}><option value="">Chọn ô có xe</option>{targets.map(slot=><option key={slot.slot_id}>{slot.slot_id}</option>)}</select></label>}
    <label>Lý do xác minh<input value={reason} onChange={event=>setReason(event.target.value)} maxLength={300}/></label>
   </>}
  </div>
  {recovery&&<p>Trạng thái trước khi phục hồi {session.recovery_from_state} · {session.recovery_reason==='ACK_TIMEOUT'
   ?'Thiết bị chưa xác nhận lệnh trong hạn. Chưa đủ bằng chứng kết luận cổng đã mở hoặc đóng.'
   :session.recovery_reason}</p>}
  {recovery&&session.recovery_from_state==='ENTRY_PENDING'&&role==='ADMIN'&&<GateRecoveryPanel key={session.session_id} session={session} online={online} busy={busy} action={action} api={api} confirmedPlate={plate} reason={reason} onMessage={onMessage} requestId={requestId}/>}
  {recovery&&session.recovery_from_state==='EXIT_PENDING'&&role==='ADMIN'&&<ExitRecoveryPanel key={session.session_id} session={session} online={online} busy={busy} action={action} api={api} confirmedPlate={plate} reason={reason} onMessage={onMessage} requestId={requestId}/>}
  {recovery?<div className="rfid-actions">
   <button className="secondary" disabled={disabled} onClick={()=>submit('PRESERVE_HOLD')}>Ghi nhận và giữ phiên</button>
   {session.recovery_from_state==='ACTIVE'&&<button className="primary" disabled={disabled} onClick={()=>submit('RESUME_ACTIVE')}>Xác nhận xe vẫn đỗ</button>}
  </div>:session&&<button className="primary" disabled={disabled||!target} onClick={()=>submit('MOVE_SLOT')}>Xác nhận vị trí mới</button>}
 </details>;
}

export function LostCardExit({arrival, sessions, blocked, busy, action, post, requestId, onMessage}) {
 const [selected,setSelected]=useState('');
 const [plate,setPlate]=useState('');
 const [reason,setReason]=useState('');
 const candidates=sessions.filter(s=>s.state==='ACTIVE'||s.stage==='INSIDE_WAITING_SLOT');
 if(!candidates.length)return null;
 return <details className="rfid-exceptions">
  <summary>Xác minh xe mất thẻ</summary>
  <form onSubmit={event=>{
   event.preventDefault();
   action(async()=>{
    const payload={session_id:selected,expected_revision:arrival.revision,confirmed_plate:plate.trim(),reason:reason.trim()};
    await post('/arrivals/'+arrival.arrival_id+'/lost-card',{...payload,request_id:requestId([arrival.arrival_id,payload])});
    onMessage('Đã ghi nhận xác minh mất thẻ và yêu cầu mở EXIT.');
   });
  }}>
   <label>Phiên gửi xe<select value={selected} required onChange={event=>setSelected(event.target.value)}><option value="">Chọn phiên</option>{candidates.map(s=><option key={s.session_id} value={s.session_id}>{s.plate} · {s.slot_id}</option>)}</select></label>
   <label>Biển số đã đối chiếu<input value={plate} required minLength={5} maxLength={20} onChange={event=>setPlate(event.target.value)}/></label>
   <label>Bằng chứng đối chiếu và lý do<input value={reason} required maxLength={300} onChange={event=>setReason(event.target.value)} /></label>
   <button className="primary" disabled={blocked||busy||!selected||plate.trim().length<5||!reason.trim()}>Khóa thẻ mất và xác nhận xe ra</button>
  </form>
 </details>;
}
