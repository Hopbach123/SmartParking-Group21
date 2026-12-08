import React,{useEffect,useRef,useState} from 'react';
import {Camera,CameraOff,Dices,Download,ImagePlus,Keyboard,ScanLine,Settings2} from 'lucide-react';

const sources={SIMULATED_IMAGE:'Ảnh mô phỏng',IMAGE_UPLOAD:'Ảnh tải lên',LIVE_CAMERA:'Camera trực tiếp',VIRTUAL_CAMERA:'Camera ảo'};
const errors={WORKER_UNAVAILABLE:'Bộ nhận diện chưa kết nối.',OCR_TIMEOUT:'Nhận diện quá thời gian. Thử lại hoặc nhập thủ công.',OCR_BUSY:'Đang nhận diện ảnh khác.',IMAGE_ALREADY_USED_FOR_OTHER_ARRIVAL:'Ảnh đã dùng cho lượt khác. Hãy chụp hoặc tạo ảnh mới.',CAMERA_UNAVAILABLE:'Không lấy được ảnh camera. Kiểm tra kết nối hoặc nhập biển số thủ công.'};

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

export function ANPRPanel({api,gate,arrival,online,onStart,onResult,onManual,onModeChange,comparisonPlate}){
 const [health,setHealth]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [method,setMethod]=useState('UPLOAD');
 const [plate,setPlate]=useState('51A12345'),[twoLines,setTwoLines]=useState(false),[rotation,setRotation]=useState(0),[flip,setFlip]=useState(false),[recover,setRecover]=useState(false);
 const [image,setImage]=useState(null),[source,setSource]=useState('SIMULATED_IMAGE'),[job,setJob]=useState(null);
 const [fileName,setFileName]=useState('');
 const [corrected,setCorrected]=useState(null);
 const canvas=useRef(null),panelRef=useRef(null),settingsRef=useRef(null),current=useRef({}),generation=useRef(0);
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
 useEffect(()=>{generation.current++;setMethod('UPLOAD');setJob(null);setImage(null);setFileName('');setCorrected(null);setError('');if(settingsRef.current)settingsRef.current.open=false;if(arrival?.arrival_id&&panelRef.current)panelRef.current.open=true},[arrival?.arrival_id]);
 useEffect(()=>{
  const outside=event=>{const menu=settingsRef.current;if(menu?.open&&!menu.contains(event.target))menu.open=false};
  const escape=event=>{const menu=settingsRef.current;if(event.key==='Escape'&&menu?.open){menu.open=false;menu.querySelector('summary')?.focus();event.stopPropagation()}};
  document.addEventListener('pointerdown',outside);document.addEventListener('keydown',escape);
  return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape)};
 },[]);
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
 const invalidateImage=()=>{setJob(null);setCorrected(null);if(arrival?.arrival_id)onResult?.({arrival_id:arrival.arrival_id,usable:false,recognition_status:'IMAGE_CHANGED'})};
 const changeMethod=value=>{generation.current++;setMethod(value);setImage(null);setFileName('');setJob(null);setCorrected(null);setError('');if(settingsRef.current)settingsRef.current.open=false;if(value==='MANUAL')onManual?.();else onModeChange?.(value)};
 const create=()=>{invalidateImage();setImage(renderPlate(canvas.current,plate,twoLines,rotation,flip));setFileName('');setSource('SIMULATED_IMAGE');setError('')};
 const upload=event=>{
  const file=event.target.files?.[0];event.target.value='';if(!file)return;
  invalidateImage();setImage(null);setFileName('');
  if(!['image/png','image/jpeg'].includes(file.type)){setError('Chọn ảnh PNG hoặc JPEG.');return}
  if(file.size>2097152){setError('Ảnh tối đa 2 MiB.');return}
  const version=generation.current,reader=new FileReader();
  reader.onload=()=>{if(version!==generation.current)return;setImage(reader.result);setFileName(file.name);setSource('IMAGE_UPLOAD');setJob(null);setError('')};
  reader.onerror=()=>{if(version===generation.current)setError('Không đọc được ảnh. Vui lòng chọn lại.')};reader.readAsDataURL(file);
 };
 const capture=async()=>{
  const aid=arrival?.arrival_id;if(!aid)return;const version=generation.current;setBusy(true);setError('');onStart?.();
  try{
   const value=await api('/anpr/arrivals/'+aid+'/capture',{method:'POST',body:JSON.stringify({request_id:crypto.randomUUID(),recover})});
   if(version!==generation.current||aid!==current.current.arrival?.arrival_id)return;
   const frame=await api('/anpr/recognitions/'+value.recognition_id+'/image');
   if(version!==generation.current||aid!==current.current.arrival?.arrival_id)return;
   setImage(`data:${frame.content_type};base64,${frame.image_base64}`);setSource(value.image_source);setJob(value);onResult(value);
  }catch(e){setError(errors[e.message]||e.message);onResult({arrival_id:aid,usable:false,recognition_status:'FAILED'})}
  finally{setBusy(false)}
 };
 const mismatch=job?.plate_normalized&&comparisonPlate&&job.plate_normalized!==comparisonPlate.toUpperCase().replace(/[ .-]/g,'');
 const cameraConfigured=!!health?.camera_sources?.[gate]?.configured;
 const uploadAllowed=health?.allow_demo_images===true;
 const cameraHint=!cameraConfigured?'Camera chưa được cấu hình.':health?.status!=='READY'?'Bộ nhận diện chưa sẵn sàng.':!arrival?'Chờ xe đến cổng.':!online?'Chờ thiết bị đồng bộ.':'Đưa biển số trước camera rồi nhấn quét.';
 return <details className="anpr-panel" data-testid={'anpr-'+gate} ref={panelRef}>
  <summary><span className="anpr-summary-title"><ScanLine size={17}/>Nhận diện biển số</span><span className={'badge '+(health?.status==='READY'?'ok':'warn')}>{health?.status==='READY'?'Nhận diện sẵn sàng':'Chờ bộ nhận diện'}</span></summary>
  <div className="anpr-mode-bar"><select aria-label="Cách nhập biển số" value={method} disabled={busy} onChange={event=>changeMethod(event.target.value)}><option value="UPLOAD">Tải ảnh lên</option><option value="MANUAL">Nhập thủ công</option>{health?.allow_demo_images!==false&&<option value="SAMPLE">Sinh ảnh mẫu</option>}</select>
   <details className="anpr-settings" ref={settingsRef}><summary aria-label="Thiết lập nhận diện" title="Thiết lập nhận diện"><Settings2 size={18}/></summary><div className="anpr-settings-menu" aria-label="Thiết lập nhận diện">
    <strong>Thiết lập nhận diện</strong><label className="anpr-check"><input type="checkbox" checked={recover} onChange={event=>setRecover(event.target.checked)}/>Tự hiệu chỉnh xoay / lật</label>
    {method==='SAMPLE'&&<div className="sample-settings"><label>Bố cục<select aria-label="Bố cục" value={twoLines?'MOTORCYCLE':'CAR'} onChange={event=>setTwoLines(event.target.value==='MOTORCYCLE')}><option value="CAR">Ô tô · một dòng</option><option value="MOTORCYCLE">Xe máy · hai dòng</option></select></label><label>Góc xoay<select aria-label="Góc xoay" value={rotation} onChange={event=>setRotation(Number(event.target.value))}>{[0,90,180,270].map(value=><option key={value} value={value}>{value}°</option>)}</select></label><label className="anpr-check"><input type="checkbox" checked={flip} onChange={event=>setFlip(event.target.checked)}/>Lật ngang ảnh mẫu</label></div>}
    <details className="anpr-camera-options"><summary><Camera size={14}/>Camera</summary><div className={'camera-source-state '+(cameraConfigured?'configured':'')}>{cameraConfigured?<Camera size={22}/>:<CameraOff size={22}/>}<div><strong>Camera {gate==='ENTRY'?'cổng vào':'cổng ra'}</strong><span>{cameraHint}</span></div></div><button type="button" className="secondary" disabled={busy||health?.status!=='READY'||!arrival||!online||!cameraConfigured} onClick={capture}>Quét biển số</button></details>
    <p>PNG/JPEG · tối đa 2 MiB. Ảnh demo không thay thế bằng chứng xe từ Wokwi.</p>{image&&<a className="text-btn" href={image} download={`plate-${gate}.png`}><Download size={13}/>Tải ảnh</a>}
   </div></details>
  </div>
  {method==='UPLOAD'&&<div className="plate-upload-actions"><label className={'plate-upload-control '+(!uploadAllowed?'disabled':'')}><ImagePlus size={18}/><span>Chọn ảnh biển số</span><input aria-label="Ảnh biển số (PNG hoặc JPEG)" className="sr-only" type="file" accept="image/png,image/jpeg" disabled={busy||!uploadAllowed} onChange={upload}/></label></div>}
  {method==='SAMPLE'&&<div className="sample-generator"><label>Biển số tạo ảnh<input value={plate} onChange={event=>setPlate(event.target.value)} maxLength={20}/></label><div className="sample-actions"><button type="button" className="secondary" onClick={create} disabled={busy||!uploadAllowed||plate.trim().length<5}>Tạo ảnh mẫu</button><button type="button" className="icon-button" aria-label="Biển số ngẫu nhiên" title="Biển số ngẫu nhiên" disabled={busy} onClick={()=>setPlate(`${10+Math.floor(Math.random()*89)}A${10000+Math.floor(Math.random()*89999)}`)}><Dices size={17}/></button></div></div>}
  {method==='MANUAL'&&<p className="manual-mode-note"><Keyboard size={17}/>{arrival?'Nhập biển số tại ô xác nhận bên dưới.':'Chờ xe đến để nhập biển số.'}</p>}
  {fileName&&<p className="uploaded-file-name">{fileName}</p>}
  {method!=='MANUAL'&&health?.allow_demo_images===false&&<p className="anpr-note">Ảnh tải lên chỉ dùng trong chế độ mô phỏng được cho phép.</p>}
  {image&&<div className="anpr-preview"><span className="image-source-chip">{sources[source]}</span><img src={image} alt={`Ảnh đầu vào nhận diện tại ${gate}`}/>{corrected&&<img src={corrected} alt={`Ảnh đã hiệu chỉnh tại ${gate}`}/>}</div>}
  {method!=='MANUAL'&&<div className="anpr-read-action"><button type="button" className="primary" disabled={busy||!uploadAllowed||!image||health?.status!=='READY'||(!!arrival&&!online)} onClick={recognize}><ScanLine size={16}/>{busy?'Đang đọc…':'Đọc biển số'}</button>{!arrival&&<span>Chưa có lượt xe · chỉ đọc thử</span>}</div>}
  <canvas ref={canvas} hidden/>
  {error&&<p className="form-error" role="alert">{error}</p>}
  {job&&<div className="anpr-result" role="status">
   <strong>{job.plate_normalized||'Chưa nhận diện được biển số'}</strong><span>{job.recognition_status} · {sources[job.image_source||source]}</span>
   {(job.ocr_confidence??job.confidence)!=null&&<span>Điểm OCR: {((job.ocr_confidence??job.confidence)*100).toFixed(1)}%</span>}
   {job.processing_time_ms!=null&&<span>Xử lý: {job.processing_time_ms.toFixed(0)} ms</span>}
   {job.failure_reason&&<span>{job.failure_reason}</span>}
   {!arrival&&<span>Ảnh thử riêng, chưa liên kết lượt xe.</span>}
   {job.recognition_status==='STALE'&&<span>Kết quả hết hiệu lực. Nhận diện lại hoặc chọn nhập thủ công.</span>}
   {mismatch&&<span className="anpr-mismatch">Không khớp biển số liên kết: {comparisonPlate}. Chưa đủ điều kiện cho xe {gate==='EXIT'?'ra':'vào'}.</span>}
  </div>}
 </details>;
}
