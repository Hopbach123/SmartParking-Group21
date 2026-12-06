import React,{useEffect,useRef,useState} from 'react';

export function SystemStatus({api,role,snapshot}) {
 const apiRef=useRef(api);
 apiRef.current=api;
 const [data,setData]=useState(null);
 const [error,setError]=useState('');
 const [loading,setLoading]=useState(false);
 const [refresh,setRefresh]=useState(0);
 useEffect(()=>{
  if(role!=='ADMIN')return;
  let cancelled=false;
  setLoading(true);setError('');
  apiRef.current('/admin/overview').then(value=>{
   if(!cancelled)setData(value);
  }).catch(reason=>{
   if(!cancelled)setError(reason.message);
  }).finally(()=>{if(!cancelled)setLoading(false)});
  return()=>{cancelled=true};
 },[role,refresh]);
 return <section className="panel extension-panel system-status" aria-busy={loading}>
  <h2>Thông tin vận hành</h2>
  <p>MQTT {snapshot?.connection?.mqtt||'UNKNOWN'} · Thiết bị {snapshot?.connection?.device||'UNKNOWN'}</p>
  <p>ADMIN đăng ký, khóa thẻ và xử lý phục hồi. OPERATOR tiếp nhận, xác minh xe ra và thu hồi thẻ.</p>
  {role==='ADMIN'&&<>
   <button className="secondary" disabled={loading} onClick={()=>setRefresh(value=>value+1)}>{loading?'Đang tải…':'Cập nhật thông tin'}</button>
   {error&&<p className="form-error" role="alert">{error}</p>}
   {data&&<>
    <h3>Tài khoản đã cấp</h3>
    <div className="table-scroll"><table><thead><tr><th>Tài khoản</th><th>Quyền</th><th>Trạng thái</th></tr></thead>
     <tbody>{data.users.map(user=><tr key={user.user_id}><td>{user.username}</td><td>{user.role}</td><td>{user.active?'Đang hoạt động':'Đã khóa'}</td></tr>)}</tbody>
    </table></div>
    <h3>Thiết bị đã khai báo</h3>
    <ul>{data.devices.map(device=><li key={device.device_id}>{device.device_id} · {device.state} · Lần nhận {device.last_seen?new Date(device.last_seen).toLocaleString('vi-VN'):'Chưa có'}</li>)}</ul>
    <h3>Nhật ký gần đây</h3>
    <div className="table-scroll audit-scroll" tabIndex={0} role="region" aria-label="Nhật ký gần đây"><table><thead><tr><th scope="col">Thời gian</th><th scope="col">Thao tác</th><th scope="col">Kết quả</th></tr></thead>
     <tbody>{data.audit.map(event=><tr key={event.id}><td>{new Date(event.received_at).toLocaleString('vi-VN')}</td><td>{event.action}</td><td>{event.outcome}</td></tr>)}</tbody>
    </table></div>
   </>}
  </>}
 </section>;
}
