import React,{useEffect,useRef,useState} from 'react';
import {passageGuide} from './passage-guide.mjs';
import {AlertTriangle,ArrowRight,Clock3,LoaderCircle,ShieldCheck} from 'lucide-react';

export function GatePassageGuide({session,gate,intent,api,generatedAt,testIdPrefix='passage-guide'}) {
 const apiRef=useRef(api);apiRef.current=api;
 const [command,setCommand]=useState(null);
 const anchor=useRef(null);
 if(!anchor.current||anchor.current.key!==generatedAt){
  anchor.current={key:generatedAt,utc:Date.parse(generatedAt),local:performance.now()};
 }
 // Derive an advisory clock from the server snapshot, not the PC's wall clock.
 const serverNow=anchor.current.utc+performance.now()-anchor.current.local;
 useEffect(()=>{
  setCommand(null);
  if(!intent?.command_id||!session||!gate||gate.owner_session_id!==session.session_id||session.state==='RECOVERY'||gate.state==='CLOSED')return;
  let cancelled=false,timer;const until=performance.now()+10000;
  async function read(){
   try{
    const value=await apiRef.current('/gates/'+gate.gate_id+'/commands/'+intent.command_id);
    if(cancelled)return;setCommand(value);
    if(value.state==='PENDING'&&performance.now()<until)timer=setTimeout(read,500);
   }catch{ /* No synthetic ACK or countdown when the read fails. */ }
  }
  read();return()=>{cancelled=true;clearTimeout(timer)};
 },[intent?.command_id,session?.session_id,session?.state,gate?.gate_id,gate?.state]);
 const guide=passageGuide({session,gate,intent,command,serverNow});
 if(!guide)return null;
 const messages={
  RECOVERY:session?.recovery_reason==='ACK_TIMEOUT'
   ?'Thiết bị chưa trả ACK trong hạn 5 giây. Chưa xác định được kết quả lệnh; phiên vẫn giữ cổng, ô và thẻ để kiểm tra.'
   :session?.recovery_reason==='SESSION_EVIDENCE_TIMEOUT'||session?.recovery_reason==='CLEAR_TIMEOUT'
   ?'Đã quá hạn nhận bằng chứng qua cổng. Phiên RECOVERY giữ cổng, ô và thẻ để xác minh; gạt thêm công tắc không tự khôi phục lượt này.'
   :'Lượt đã vào RECOVERY. Cổng, ô và thẻ vẫn được giữ để xác minh; gạt thêm công tắc không tự khôi phục lượt này.',
  EXPIRED:'Đã hết hạn 30 giây kể từ OPEN ACK. Chờ trạng thái phục hồi; không tạo lượt xe mới để giải phóng cổng.',
  WAIT_ACK:'Đang chờ xác nhận OPEN từ thiết bị. Chưa coi cổng đã mở chỉ từ yêu cầu trên app.',
  UNAVAILABLE:'Chưa có thời điểm OPEN ACK để hiển thị thời gian còn lại. Kiểm tra trạng thái cổng và phiên hiện hành.',
  FAILED:'Lệnh mở không được xác nhận thành công. Xem lỗi của phiên trước khi thao tác tiếp.',
  CLOSING:'Đã nhận bằng chứng qua cổng. Đang chờ xác nhận đóng cổng.',
 };
 const warning=['RECOVERY','EXPIRED','FAILED'].includes(guide.state);
 const short={RECOVERY:'Cần phục hồi phiên',EXPIRED:'Đã hết thời gian qua cổng',WAIT_ACK:'Đang chờ thiết bị mở cổng',UNAVAILABLE:'Đang kiểm tra lệnh mở',FAILED:'Lệnh mở chưa được xác nhận',CLOSING:'Xe đã qua · đang đóng cổng'};
 return <div className={'gate-passage-guide '+(warning?'form-error':'rfid-help')} role="status" data-testid={testIdPrefix+'-'+gate.gate_id}>
  <div className="passage-state-heading">{warning?<AlertTriangle size={17}/>:guide.state==='PASSAGE'?<Clock3 size={17}/>:<LoaderCircle size={17} className="spin"/>}<strong>{guide.state==='PASSAGE'?`Qua cổng ngay · còn khoảng ${guide.seconds} giây.`:short[guide.state]}</strong></div>
  {guide.state==='PASSAGE'&&<div className="passage-instructions"><span>Presence <ArrowRight size={12}/> trái → phải</span><span><ShieldCheck size={13}/>Safety CLEAR</span></div>}
  <details className="passage-help"><summary>Hướng dẫn an toàn</summary><p>{guide.state==='PASSAGE'?`Gạt ${gate.gate_id} presence trái khi xe qua rồi phải khi xe đã qua hết. Safety phải/CLEAR khi không còn vật cản; còn vật cản thì giữ BLOCKED. Thời gian này chỉ hướng dẫn, backend kiểm tra hạn thực tế.`:messages[guide.state]}</p>
   {guide.state==='RECOVERY'&&<p>Ô {session.slot_id} có xe không xác nhận vùng thanh chắn đã trống. Dừng nhận lượt mới tại cổng này; ADMIN cần kiểm tra phiên và bằng chứng thiết bị.</p>}
  </details>
 </div>;
}
