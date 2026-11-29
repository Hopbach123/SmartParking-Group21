import React from 'react';
import {sensorStatus,sensorWarnings} from './sensor-status.js';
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
 return <section className="sensor-health" aria-label="Kết nối và cảm biến">
  <div><strong>{demo?'DEMO LOCAL — không có kết nối thiết bị':'Giám sát sensor'}</strong>
   <span>MQTT backend: {demo?'Không sử dụng':snapshot?.connection?.mqtt||'UNKNOWN'}</span>
   <span>WebSocket UI: {demo?'Không sử dụng':wsConnected?'Đồng bộ':'Mất đồng bộ / đang lấy snapshot'}</span>
   <span>Device: {demo?'Minh họa':snapshot?.connection?.device||'UNKNOWN'}</span>
  </div>
  {warnings.length>0&&<ul aria-label="Cảnh báo sensor">{warnings.map(w=><li key={w.id}>{w.slot}: {w.code==='OCCUPIED_WITHOUT_SESSION'?'Có xe nhưng không có phiên giữ chỗ':w.code==='STALE'?'Telemetry quá hạn hoặc chưa đủ tin cậy':w.code}</li>)}</ul>}
  <p>Trạng thái cảm biến và phiên gửi xe được theo dõi riêng. UNKNOWN không phải EMPTY. Presence/safety zone riêng chưa có field trong RC2; không suy ra CLEAR từ ACK.</p>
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
