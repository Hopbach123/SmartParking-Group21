import React,{useEffect,useRef,useState} from 'react';
import {AlertTriangle,ArrowDownLeft,ArrowRight,ArrowUpRight,CarFront,Check,ChevronRight,HelpCircle,LockKeyhole,MapPin,ParkingCircle,Radio,ScanLine,ShieldCheck,X} from 'lucide-react';
import {sensorStatus} from './sensor-status.js';

const gateLabels={CLOSED:'Đã đóng',OPEN:'Đã mở',OPENING:'Đang mở',CLOSING:'Đang đóng',UNKNOWN:'Chưa xác định',ERROR:'Lỗi thiết bị'};
const sessionLabels={ENTRY_PENDING:'Đang vào',ACTIVE:'Đang đỗ',EXIT_PENDING:'Đang ra',RECOVERY:'Cần xử lý'};

export function CapacityStrip({snapshot}){
 const items=[
  ['Có thể cấp chỗ',snapshot?.available??'—',ParkingCircle,'blue'],
  ['Đang có xe',snapshot?.occupied??'—',CarFront,'teal'],
  ['Giữ chỗ',snapshot?.slots?.filter(s=>s.reserved_by).length??'—',LockKeyhole,'amber'],
  ['Chưa xác định',snapshot?.unknown??4,HelpCircle,'slate'],
 ];
 return <section className="capacity-strip" aria-label="Tình trạng bãi xe">{items.map(([label,value,Icon,tone])=><article key={label} className={'capacity-item '+tone}><span className="metric-symbol"><Icon size={20}/></span><div><span>{label}</span><strong>{value}<small>/ 4</small></strong></div></article>)}</section>;
}

export function ParkingMap({snapshot,now,demo}){
 const [selected,setSelected]=useState(null);const dialog=useRef(null);
 const slots=snapshot?.slots||['P01','P02','P03','P04'].map(slot_id=>({slot_id,occupancy:'UNKNOWN',trusted:false}));
 const slot=slots.find(s=>s.slot_id===selected);
 const session=snapshot?.sessions?.find(s=>s.slot_id===selected);
 useEffect(()=>{if(selected)dialog.current?.showModal();else if(dialog.current?.open)dialog.current.close()},[selected]);
 return <section className="panel parking-overview" aria-labelledby="parking-map-title">
  <header className="ops-section-head"><div><span className="section-kicker">PARKING MAP</span><h2 id="parking-map-title">Sơ đồ bãi xe</h2></div><span className="zone-tag"><MapPin size={13}/>Khu A</span></header>
  <div className="map-key" aria-label="Chú giải"><span><i className="key-dot empty"/>Trống</span><span><i className="key-dot occupied"/>Có xe</span><span><i className="key-dot reserved"/>Giữ chỗ</span><span><i className="key-dot unknown"/>Chưa rõ</span></div>
  <div className="smart-lot"><div className="lot-walkway"><span>LỐI ĐI BỘ</span></div><div className="smart-spaces">{slots.map(item=>{
   const status=sensorStatus(item,snapshot?.connection,now,demo),fresh=demo||status==='ONLINE';
   const occupancy=fresh?item.occupancy:'UNKNOWN',held=!!item.reserved_by;
   const vehicle=snapshot?.sessions?.find(s=>s.slot_id===item.slot_id);
   const state=occupancy==='OCCUPIED'?'occupied':occupancy==='UNKNOWN'?'unknown':held?'reserved':'empty';
   const label={occupied:'Có xe',unknown:'Chưa xác định',reserved:'Đã giữ chỗ',empty:'Sẵn sàng'}[state];
   return <button type="button" key={item.slot_id} className={'smart-space '+state} onClick={()=>setSelected(item.slot_id)} aria-label={`Ô ${item.slot_id} · ${label}${vehicle?.plate?' · '+vehicle.plate:''}`}>
    <span className="space-top"><strong>{item.slot_id}</strong><span className={'space-signal '+(fresh?'fresh':'stale')} title={fresh?'Cảm biến cập nhật':'Cần đồng bộ cảm biến'}><Radio size={13}/></span></span>
    <span className="space-object">{state==='occupied'?<CarFront size={64} strokeWidth={1.35}/>:state==='reserved'?<LockKeyhole size={38} strokeWidth={1.4}/>:state==='unknown'?<HelpCircle size={40} strokeWidth={1.4}/>:<ParkingCircle size={48} strokeWidth={1.15}/>}</span>
    <span className="space-label">{label}</span><span className="space-plate">{vehicle?.plate||'—'}</span>
    {held&&occupancy==='UNKNOWN'&&<span className="space-hold"><LockKeyhole size={12}/>Vẫn giữ chỗ</span>}
    <ChevronRight className="space-more" size={15}/>
   </button>;
  })}</div><div className="lot-aisle"><ArrowRight size={24}/><span>LÀN DI CHUYỂN</span><ArrowRight size={24}/></div><div className="lot-directions"><span><ArrowDownLeft size={15}/>ENTRY</span><span>EXIT<ArrowUpRight size={15}/></span></div></div>
  <footer className="map-summary"><span><ShieldCheck size={15}/>{demo?'Dữ liệu minh họa':snapshot?.connection?.synchronized?'Đã đồng bộ cảm biến':'Chờ dữ liệu tin cậy'}</span><strong>{snapshot?.available??'—'}<small> ô có thể cấp</small></strong></footer>
  <dialog className="slot-dialog" ref={dialog} onCancel={()=>setSelected(null)} onClose={()=>setSelected(null)} aria-labelledby="slot-dialog-title">
   <header><div><span className="section-kicker">CHI TIẾT VỊ TRÍ</span><h2 id="slot-dialog-title">Ô {selected}</h2></div><button type="button" className="icon-button" aria-label="Đóng chi tiết ô đỗ" onClick={()=>setSelected(null)}><X size={20}/></button></header>
   {slot&&<dl className="data-pairs"><dt>Quan sát</dt><dd>{slot.occupancy==='OCCUPIED'?'Có xe':slot.occupancy==='EMPTY'?'Trống':'Chưa xác định'}</dd><dt>Cảm biến</dt><dd>{sensorStatus(slot,snapshot?.connection,now,demo)}</dd><dt>Biển số</dt><dd>{session?.plate||'—'}</dd><dt>Phiên</dt><dd>{sessionLabels[session?.state]||session?.state||'Không có phiên'}</dd><dt>Giữ chỗ</dt><dd>{slot.reserved_by?'Đang giữ':'Không'}</dd><dt>Cập nhật</dt><dd>{slot.received_at?new Date(slot.received_at).toLocaleTimeString('vi-VN'):'Chưa có dữ liệu'}</dd></dl>}
  </dialog>
 </section>;
}

export function GateHeading({gateId,gate,synchronized}){
 const entry=gateId==='ENTRY',Icon=entry?ArrowDownLeft:ArrowUpRight;
 const moving=['OPENING','CLOSING'].includes(gate?.state);
 const trusted=gate?.trusted&&synchronized;
 return <header className="ops-gate-heading"><span className={'ops-gate-icon '+(entry?'entry':'exit')}><Icon size={21}/></span><div><span className="section-kicker">{gateId}</span><h3>Cổng {entry?'vào':'ra'}</h3></div><span className={'gate-state-pill '+(trusted?'verified':'unverified')}><span className={trusted&&moving?'moving':''}/>{trusted?gateLabels[gate?.state]||gateLabels.UNKNOWN:gateLabels.UNKNOWN}</span></header>;
}

export function GateIllustration({gateId,gate,synchronized}){
 const known=!!(synchronized&&gate?.trusted&&['CLOSED','OPEN','OPENING','CLOSING'].includes(gate.state));
 const state=known?gate.state:'UNKNOWN';
 const angle=state==='OPEN'?-72:state==='OPENING'||state==='CLOSING'?-36:0;
 const label=`Minh họa cổng ${gateId==='ENTRY'?'vào':'ra'} · ${gateLabels[state]}`;
 return <div className={'gate-illustration '+state.toLowerCase()} data-testid={'gate-illustration-'+gateId}>
  <svg viewBox="0 0 300 160" role="img" aria-label={label}>
   <path d="M30 156H270" stroke="currentColor" strokeWidth="2" opacity=".18"/>
   <path d="M134 150H244" stroke="currentColor" strokeWidth="1" strokeDasharray="5 6" opacity=".18"/>
   <rect x="68" y="122" width="24" height="34" rx="4" fill="currentColor" opacity=".75"/>
   <rect x="73" y="128" width="14" height="5" rx="2" fill="white" opacity=".8"/>
   <circle cx="80" cy="120" r="7" fill="currentColor"/>
   {known?<g className="illustration-arm" transform={`rotate(${angle} 80 120)`}><rect x="80" y="115" width="114" height="9" rx="2" fill="white" stroke="currentColor" strokeWidth="1.5"/>{[96,116,136,156,176].map(x=><path key={x} d={`M${x} 115l-5 9h11l5-9Z`} fill="currentColor" opacity=".8"/>)}</g>:<g className="unverified-arm"><path d="M86 120H194M84 116l29-88" stroke="currentColor" strokeWidth="7" strokeDasharray="7 5" opacity=".35"/><circle cx="230" cy="105" r="15" fill="white" stroke="currentColor" opacity=".8"/><text x="230" y="110" textAnchor="middle" fill="currentColor" fontSize="17" fontFamily="system-ui" fontWeight="600">?</text></g>}
   <path d="M218 149h25m-6-5 6 5-6 5" stroke="currentColor" strokeWidth="1.5" fill="none" opacity=".5"/>
  </svg>
 </div>;
}

export function GateSteps({arrival,session,synchronized=true}){
 if(session?.state==='RECOVERY')return <div className="recovery-step"><AlertTriangle size={14}/>Phiên đang giữ để xác minh</div>;
 const steps=[[CarFront,'Xe đến'],[ScanLine,'Quẹt thẻ'],[ShieldCheck,'Xác nhận'],[ArrowRight,'Qua cổng']];
 const index=!synchronized?-1:session&&['ENTRY_PENDING','EXIT_PENDING'].includes(session.state)?3:arrival?.state==='READY_FOR_REVIEW'?2:arrival?.state==='WAITING_CREDENTIAL'?1:-1;
 return <ol className="gate-steps" aria-label="Tiến trình tại cổng">{steps.map(([Icon,title],i)=><li key={title} className={i<index?'complete':i===index?'current':''} aria-current={i===index?'step':undefined}><span>{i<index?<Check size={13}/>:<Icon size={13}/>}</span><small>{title}</small></li>)}</ol>;
}
