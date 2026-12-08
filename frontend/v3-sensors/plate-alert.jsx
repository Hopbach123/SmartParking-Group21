import React,{useEffect,useRef} from 'react';
import {ArrowDownLeft,ArrowUpRight,LockKeyhole,ShieldX,Ticket,X} from 'lucide-react';

export function PlateIdentityAlert({issue,onDismiss}){
 const dialog=useRef(null),close=useRef(null),restore=useRef(0),dismiss=useRef(onDismiss);dismiss.current=onDismiss;
 useEffect(()=>{
  if(!issue)return;
  cancelAnimationFrame(restore.current);
  const node=dialog.current,previous=document.activeElement,bodyOverflow=document.body.style.overflow;
  const fallback=document.querySelector(`#arrival-${issue.gate} .anpr-read-action button`)||document.getElementById('arrival-'+issue.gate);
  document.body.style.overflow='hidden';node.showModal();close.current?.focus();
  return()=>{
   if(node.open)node.close();document.body.style.overflow=bodyOverflow;
   restore.current=requestAnimationFrame(()=>{
    if(document.querySelector('dialog[open]'))return;
    const target=previous!==document.body&&previous?.isConnected&&!previous.disabled?previous:fallback;
    if(target?.isConnected&&!target.disabled)target.focus();
   });
  };
 },[issue?.key]);
 const mismatch=issue?.kind==='PLATE_MISMATCH',unknown=issue?.kind==='UNKNOWN_CARD';
 const title=mismatch?'Biển số không khớp':unknown?'Thẻ chưa được đăng ký':'Thẻ không có xe đang gửi';
 const description=mismatch?'Biển số không khớp xe đang liên kết với thẻ này.':unknown?'Đầu đọc đã nhận thẻ, nhưng thẻ chưa được liên kết hoặc đăng ký trong kho.':'Thẻ vừa quẹt không gắn với lượt gửi xe hiện tại. Hãy dùng đúng thẻ đã nhận lúc vào.';
 function keepFocus(event){
  if(event.key!=='Tab')return;
  const controls=[...dialog.current.querySelectorAll('button:not(:disabled)')],first=controls[0],last=controls.at(-1);
  if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first?.focus()}
  else if(event.shiftKey&&document.activeElement===first){event.preventDefault();last?.focus()}
 }
 return <dialog ref={dialog} className="plate-alert-dialog" role="alertdialog" aria-labelledby="plate-alert-title" aria-describedby="plate-alert-description" onKeyDown={keepFocus} onCancel={event=>{event.preventDefault();dismiss.current()}}>
  {issue&&<><button type="button" className="plate-alert-close" aria-label="Đóng cảnh báo xác minh" onClick={onDismiss}><X size={19}/></button>
   <div className="plate-alert-symbol"><ShieldX size={28} strokeWidth={1.6}/></div>
   <span className="plate-alert-gate">{issue.gate==='EXIT'?<ArrowUpRight size={13}/>:<ArrowDownLeft size={13}/>}Xác minh cổng {issue.gate==='EXIT'?'ra':'vào'}</span>
   <h2 id="plate-alert-title">{title}</h2><p id="plate-alert-description">{description}</p>
   <div className="plate-alert-card"><Ticket size={16}/><strong>{issue.card}</strong></div>
   {mismatch&&<div className="plate-alert-comparison"><div><span>{issue.gate==='EXIT'?'Biển số lúc vào':'Biển số liên kết'}</span><strong>{issue.expected}</strong></div><div><span>{issue.source==='OCR'?'Biển số đọc được':'Biển số xác nhận'}</span><strong>{issue.observed}</strong></div></div>}
   <div className="plate-alert-hold"><LockKeyhole size={15}/><span>Chưa cho phép {issue.gate==='EXIT'?'xe ra':'xe vào'}</span></div>
   <button ref={close} type="button" className="primary plate-alert-action" onClick={onDismiss}>Kiểm tra lại</button>
  </>}
 </dialog>;
}
