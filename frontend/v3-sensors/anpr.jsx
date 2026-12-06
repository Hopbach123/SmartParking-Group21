import React,{useEffect,useRef,useState} from 'react';

const sources={SIMULATED_IMAGE:'Ảnh mô phỏng',IMAGE_UPLOAD:'Ảnh tải lên',LIVE_CAMERA:'Camera trực tiếp',VIRTUAL_CAMERA:'Camera ảo'};
const errors={WORKER_UNAVAILABLE:'Worker OCR chưa kết nối.',OCR_TIMEOUT:'Nhận diện quá thời gian. Thử lại hoặc nhập thủ công.',OCR_BUSY:'Worker đang xử lý ảnh khác.',IMAGE_ALREADY_USED_FOR_OTHER_ARRIVAL:'Ảnh đã dùng cho lượt khác. Hãy chụp hoặc tạo ảnh mới.'};

export function renderPlate(canvas,plate,twoLines=false,rotation=0,flip=false){
 const raw=document.createElement('canvas');raw.width=1000;raw.height=twoLines?520:280;
 const c=raw.getContext('2d');c.fillStyle='#fff';c.fillRect(0,0,raw.width,raw.height);
 c.strokeStyle='#111';c.lineWidth=6;c.strokeRect(12,12,raw.width-24,raw.height-24);
 c.fillStyle='#111';c.font=`bold ${twoLines?150:130}px Arial`;c.textAlign='center';c.textBaseline='top';
 const text=plate.toUpperCase().replace(/[ .-]/g,'');
 (twoLines?[text.slice(0,4),text.slice(4)]:[text]).forEach((v,i)=>c.fillText(v,raw.width/2,55+i*210));
 const nonce=crypto.getRandomValues(new Uint8Array(3));c.fillStyle=`rgb(${nonce[0]},${nonce[1]},${nonce[2]})`;c.fillRect(26,26,10,10);
 canvas.width=rotation%180?raw.height:raw.width;canvas.height=rotation%180?raw.width:raw.height;
 const ctx=canvas.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,canvas.width,canvas.height);
 ctx.translate(canvas.width/2,canvas.height/2);ctx.rotate(rotation*Math.PI/180);if(flip)ctx.scale(-1,1);
 ctx.drawImage(raw,-raw.width/2,-raw.height/2);return canvas.toDataURL('image/png');
}

export function ANPRPanel({api,gate,arrival,online,onStart,onResult,onManual,comparisonPlate}){
 const [health,setHealth]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [plate,setPlate]=useState('51A12345'),[twoLines,setTwoLines]=useState(false),[rotation,setRotation]=useState(0),[flip,setFlip]=useState(false),[recover,setRecover]=useState(false);
 const [image,setImage]=useState(null),[source,setSource]=useState('SIMULATED_IMAGE'),[job,setJob]=useState(null);
 const [corrected,setCorrected]=useState(null);
 const canvas=useRef(null),current=useRef({}),generation=useRef(0);
 current.current={api,onResult,arrival};
 useEffect(()=>{
  setCorrected(null);const meta=job?.result_json||job;
  if(!image||!meta||(!(meta.rotation_applied??meta.detected_rotation)&&!meta.horizontal_flip_applied&&!meta.vertical_flip_applied))return;
  let active=true;const img=new Image();img.onload=()=>{
   const rotation=meta.rotation_applied??meta.detected_rotation??0,out=document.createElement('canvas');out.width=rotation%180?img.height:img.width;out.height=rotation%180?img.width:img.height;
   const ctx=out.getContext('2d');ctx.translate(out.width/2,out.height/2);ctx.rotate(rotation*Math.PI/180);ctx.scale(meta.horizontal_flip_applied?-1:1,meta.vertical_flip_applied?-1:1);ctx.drawImage(img,-img.width/2,-img.height/2);
   if(active)setCorrected(out.toDataURL('image/png'));
  };img.src=image;return()=>{active=false};
 },[image,job?.recognition_id,job?.recognition_status,job?.rotation_applied,job?.detected_rotation,job?.horizontal_flip_applied,job?.vertical_flip_applied,job?.result_json?.rotation_applied,job?.result_json?.horizontal_flip_applied,job?.result_json?.vertical_flip_applied]);
 useEffect(()=>{let active=true;const check=()=>current.current.api('/anpr/health').then(v=>{if(active)setHealth(v)}).catch(()=>{if(active)setHealth({status:'OFFLINE'})});check();const timer=setInterval(check,15000);return()=>{active=false;clearInterval(timer)}},[]);
 useEffect(()=>{generation.current++;setJob(null);setError('')},[arrival?.arrival_id]);
 useEffect(()=>{
  if(!job?.recognition_id||!['READY','PROCESSING'].includes(job.recognition_status))return;
  let active=true;const aid=job.arrival_id;
  const timer=setInterval(()=>current.current.api('/anpr/recognitions/'+job.recognition_id).then(v=>{
   if(active&&aid===current.current.arrival?.arrival_id){setJob(v);current.current.onResult(v)}
  }).catch(()=>{if(active){const v={...job,usable:false,recognition_status:'STALE'};setJob(v);current.current.onResult(v)}}),1500);
  return()=>{active=false;clearInterval(timer)};
 },[job?.recognition_id,job?.recognition_status]);
 const recognize=async()=>{
  const aid=arrival?.arrival_id,version=generation.current;setBusy(true);setError('');onStart?.();
  try{
   const body={request_id:crypto.randomUUID(),image_source:source,image_base64:image.split(',')[1],recover};
   const value=await api(aid?'/anpr/arrivals/'+aid+'/recognitions':'/anpr/preview',{method:'POST',body:JSON.stringify(body)});
   if(version!==generation.current||aid!==current.current.arrival?.arrival_id)return;
   setJob(value);if(aid)onResult(value);
  }catch(e){setError(errors[e.message]||e.message);if(aid)onResult({arrival_id:aid,usable:false,recognition_status:'FAILED'})}
  finally{setBusy(false)}
 };
 const create=()=>{setImage(renderPlate(canvas.current,plate,twoLines,rotation,flip));setSource('SIMULATED_IMAGE');setJob(null);setError('')};
 const capture=async()=>{
  const aid=arrival?.arrival_id;if(!aid)return;const version=generation.current;setBusy(true);setError('');onStart?.();
  try{
   const value=await api('/anpr/arrivals/'+aid+'/capture',{method:'POST',body:JSON.stringify({request_id:crypto.randomUUID(),recover})});
   if(version!==generation.current||aid!==current.current.arrival?.arrival_id)return;
   const frame=await api('/anpr/recognitions/'+value.recognition_id+'/image');
   setImage(`data:${frame.content_type};base64,${frame.image_base64}`);setSource(value.image_source);setJob(value);onResult(value);
  }catch(e){setError(errors[e.message]||e.message);onResult({arrival_id:aid,usable:false,recognition_status:'FAILED'})}
  finally{setBusy(false)}
 };
 const mismatch=job?.plate_normalized&&comparisonPlate&&job.plate_normalized!==comparisonPlate.toUpperCase().replace(/[ .-]/g,'');
 return <details className="anpr-panel" data-testid={'anpr-'+gate}>
  <summary>Nhận diện biển số · {gate}<span className={'badge '+(health?.status==='READY'?'ok':'warn')}>{health?.status==='READY'?'OCR sẵn sàng':health?.status==='NOT_CONFIGURED'?'Chưa cấu hình':'OCR chưa sẵn sàng'}</span></summary>
  <p className="anpr-note">Ảnh mô phỏng/tải lên kiểm thử OCR. Vị trí xe lấy từ Wokwi; nhân viên kiểm tra trước khi xác nhận.</p>
  <div className="anpr-tools">
   <label>Biển số tạo ảnh<input value={plate} onChange={e=>setPlate(e.target.value)} maxLength={20}/></label>
   <label>Bố cục<select aria-label="Bố cục" value={twoLines?'MOTORCYCLE':'CAR'} onChange={e=>setTwoLines(e.target.value==='MOTORCYCLE')}><option value="CAR">Ô tô · một dòng</option><option value="MOTORCYCLE">Xe máy · hai dòng</option></select></label>
   <label>Góc xoay<select aria-label="Góc xoay" value={rotation} onChange={e=>setRotation(Number(e.target.value))}>{[0,90,180,270].map(v=><option key={v} value={v}>{v}°</option>)}</select></label>
   <label className="anpr-check"><input type="checkbox" checked={flip} onChange={e=>setFlip(e.target.checked)}/>Lật ngang ảnh</label>
  </div>
  <div className="rfid-actions">
   <button type="button" className="secondary" onClick={create} disabled={busy||plate.trim().length<5}>Tạo ảnh biển số</button>
   <button type="button" className="text-btn" disabled={busy} onClick={()=>setPlate(`${10+Math.floor(Math.random()*89)}A${10000+Math.floor(Math.random()*89999)}`)}>Biển số ngẫu nhiên</button>
   <label className="anpr-upload">Tải ảnh PNG/JPEG<input type="file" accept="image/png,image/jpeg" disabled={busy} onChange={e=>{
    const file=e.target.files?.[0];if(!file)return;if(file.size>2097152){setError('Ảnh tối đa 2 MiB.');return}
    const reader=new FileReader();reader.onload=()=>{setImage(reader.result);setSource('IMAGE_UPLOAD');setJob(null)};reader.readAsDataURL(file);
   }}/></label>
  </div>
  <canvas ref={canvas} hidden/>
  {image&&<div className="anpr-preview"><img src={image} alt={`Ảnh đầu vào nhận diện tại ${gate}`}/>{corrected&&<img src={corrected} alt={`Ảnh đã hiệu chỉnh tại ${gate}`}/>}<a href={image} download={`plate-${gate}.png`}>Tải PNG</a></div>}
  <label className="anpr-check"><input type="checkbox" checked={recover} onChange={e=>setRecover(e.target.checked)}/>Thử hiệu chỉnh xoay/lật khi ảnh gốc không đọc được</label>
  <div className="rfid-actions"><button type="button" className="secondary" disabled={busy||!image||health?.status!=='READY'||(!!arrival&&!online)} onClick={recognize}>{busy?'Đang nhận diện…':arrival?'Nhận diện cho lượt xe':'Thử OCR ảnh'}</button>
   <button type="button" className="secondary" disabled={busy||!arrival||!online||!health?.camera_sources?.[gate]?.configured} onClick={capture}>Chụp camera cổng</button>
   {arrival&&<button type="button" className="text-btn" onClick={onManual}>Nhập biển số thủ công</button>}</div>
  {!health?.camera_sources?.[gate]?.configured&&<p className="anpr-note">Camera cổng chưa được cấu hình. Dùng ảnh mô phỏng hoặc tải ảnh để thử OCR.</p>}
  {error&&<p className="form-error" role="alert">{error}</p>}
  {job&&<div className="anpr-result" role="status">
   <strong>{job.plate_normalized||'Chưa nhận diện được biển số'}</strong><span>{job.recognition_status} · {sources[job.image_source||source]}</span>
   {(job.ocr_confidence??job.confidence)!=null&&<span>Điểm OCR: {((job.ocr_confidence??job.confidence)*100).toFixed(1)}%</span>}
   {job.processing_time_ms!=null&&<span>Xử lý: {job.processing_time_ms.toFixed(0)} ms</span>}
   {job.failure_reason&&<span>{job.failure_reason}</span>}
   {!arrival&&<span>Ảnh thử riêng, chưa liên kết lượt xe.</span>}
   {job.recognition_status==='STALE'&&<span>Kết quả hết hiệu lực. Nhận diện lại hoặc chọn nhập thủ công.</span>}
   {mismatch&&<span className="anpr-mismatch">Không khớp biển số phiên RFID: {comparisonPlate}. Chưa đủ điều kiện cho xe ra.</span>}
  </div>}
 </details>;
}
