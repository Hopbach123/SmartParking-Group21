export function sensorStatus(slot,connection,now=Date.now(),demo=false){
 if(demo)return 'DEMO';
 if(connection?.device==='OFFLINE')return 'OFFLINE';
 const seen=Date.parse(slot.received_at);
 if(!slot.trusted||!Number.isFinite(seen)||now-seen>=30000)return 'STALE';
 return connection?.device==='ONLINE'?'ONLINE':'UNKNOWN';
}
export function sensorWarnings(snapshot,now=Date.now(),demo=false){
 if(!snapshot||demo)return [];
 return snapshot.slots.flatMap(slot=>{
  const state=sensorStatus(slot,snapshot.connection,now);
  const warnings=[];
  if(state!=='ONLINE')warnings.push({id:slot.slot_id+'-freshness',slot:slot.slot_id,code:state});
  if(slot.trusted&&slot.occupancy==='OCCUPIED'&&!snapshot.sessions.some(s=>s.slot_id===slot.slot_id))warnings.push({id:slot.slot_id+'-unassigned',slot:slot.slot_id,code:'OCCUPIED_WITHOUT_SESSION'});
  return warnings;
 });
}
