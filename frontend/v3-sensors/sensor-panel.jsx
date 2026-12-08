import React from 'react';
import {sensorStatus,sensorWarnings} from './sensor-status.js';
import {AlertTriangle,ChevronDown,Cpu,Info,Radio,Wifi} from 'lucide-react';
export function SensorDetails({slot,snapshot,now,demo}){
 const status=sensorStatus(slot,snapshot?.connection,now,demo);
 const session=snapshot?.sessions?.find(s=>s.slot_id===slot.slot_id);
 return <div className="sensor-detail">
  <span>Sensor: esp32-01 / {slot.slot_id}</span>
  <strong className={'sensor-status '+status.toLowerCase()}>{status}</strong>
  <span>Quan sát: {slot.occupancy}</span>
  <span>Cập nhật: {slot.received_at?new Date(slot.received_at).toLocaleTimeString('vi-VN'):'Chưa có telemetry'}</span>
  <span>Phiên: {session?.state||'Không có phiên'}</span>
 </div>;
}
export function SensorHealth({snapshot,wsConnected,demo,now}){
 const warnings=sensorWarnings(snapshot,now,demo);
 const chips=[[Radio,'MQTT',snapshot?.connection?.mqtt==='CONNECTED'],[Wifi,'Dashboard',wsConnected],[Cpu,'ESP32',snapshot?.connection?.device==='ONLINE']];
 return <section className="sensor-health health-rail" aria-label="Kết nối và cảm biến">
  <div className="health-chips">{chips.map(([Icon,label,good])=><span className={'health-chip '+(demo?'demo':good?'connected':'disconnected')} key={label} title={demo?label+' không kết nối trong DEMO':label+(good?' đã kết nối':' chưa kết nối')}><Icon size={15}/><strong>{label}</strong><span className="health-dot"/><span className="sr-only">{demo?'Minh họa':good?'Đã kết nối':'Chưa kết nối'}</span></span>)}</div>
  <details className={'health-details '+(warnings.length?'has-warning':'')}><summary>{warnings.length?<AlertTriangle size={14}/>:<Info size={14}/>}<span>{warnings.length?`${new Set(warnings.map(w=>w.slot)).size} ô cần kiểm tra`:'Chi tiết kết nối'}</span><ChevronDown size={13}/></summary>
   <div className="health-popover"><h3>Kết nối và cảm biến</h3><dl className="data-pairs"><dt>MQTT</dt><dd>{demo?'Không sử dụng':snapshot?.connection?.mqtt||'UNKNOWN'}</dd><dt>WebSocket</dt><dd>{demo?'Không sử dụng':wsConnected?'Đồng bộ':'Đang đồng bộ'}</dd><dt>Thiết bị</dt><dd>{demo?'Minh họa':snapshot?.connection?.device||'UNKNOWN'}</dd></dl>
   {warnings.length>0&&<ul aria-label="Cảnh báo sensor">{warnings.map(w=><li key={w.id}>{w.slot}: {w.code==='OCCUPIED_WITHOUT_SESSION'?'Có xe, chưa có phiên':w.code==='STALE'?'Dữ liệu quá hạn hoặc chưa tin cậy':w.code}</li>)}</ul>}
   <p>UNKNOWN không phải EMPTY. Trạng thái ô đỗ không thay thế bằng chứng qua cổng; không suy safety CLEAR từ ACK.</p></div>
  </details>
 </section>;
}
export function GateSensorDetails({gate,demo}){
 return <div className="sensor-detail">
  <span>Servo observation: {gate?.state||'UNKNOWN'}</span>
  <span>Vehicle presence: UNKNOWN</span>
  <span>Safety zone: UNKNOWN</span>
  <span>{demo?'DEMO không đo safety sensor.':'RC2 chưa truyền hai tín hiệu riêng; không suy diễn từ ACK hoặc trạng thái cổng.'}</span>
 </div>;
}
