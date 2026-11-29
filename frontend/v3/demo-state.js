// Local illustration only. Connected mode never uses these state transitions.
const ids=['P01','P02','P03','P04'];
const canonical=plate=>plate.toUpperCase().replace(/[\s.-]/g,'');
const counts=slots=>{
 const available=slots.filter(s=>s.occupancy==='EMPTY'&&!s.reserved_by).length;
 const occupied=slots.filter(s=>s.occupancy==='OCCUPIED').length;
 return {available,occupied,empty:slots.filter(s=>s.occupancy==='EMPTY').length,unknown:0,full:occupied===4,capacity_exhausted:available===0};
};
export function demoSnapshot(){
 const slots=ids.map(slot_id=>({slot_id,occupancy:'EMPTY',trusted:true,reserved_by:null}));
 return {schema_version:'3.0',source:'DEMO',stream_id:'demo',revision:1,slots,gates:['ENTRY','EXIT'].map(gate_id=>({gate_id,state:'CLOSED',trusted:true,confirmed:true,pending_command_id:null,owner_session_id:null})),connection:{device:'ONLINE',synchronized:true,mqtt:'DISCONNECTED'},sessions:[],alerts:[],...counts(slots),open_alert_count:0};
}
export function demoEntry(snapshot,plate){
 const normalized=canonical(plate);
 if(snapshot.sessions.some(s=>s.plate===normalized))throw new Error('DEMO: biển số này đang có phiên gửi xe.');
 const free=snapshot.slots.find(s=>s.occupancy==='EMPTY'&&!s.reserved_by);
 if(!free)throw new Error('Không còn chỗ trống');
 const session={session_id:crypto.randomUUID(),slot_id:free.slot_id,plate:normalized,state:'ACTIVE',created_at:new Date().toISOString(),entry_at:new Date().toISOString()};
 const slots=snapshot.slots.map(s=>s===free?{...s,occupancy:'OCCUPIED',reserved_by:session.session_id}:s);
 return {session,snapshot:{...snapshot,revision:snapshot.revision+1,slots,sessions:[...snapshot.sessions,session],...counts(slots)}};
}
export function demoExit(snapshot,plate){
 const active=snapshot.sessions.find(s=>s.plate===canonical(plate));
 if(!active)throw new Error('DEMO: không tìm thấy phiên xe');
 const session={...active,state:'COMPLETED',exit_at:new Date().toISOString()};
 const slots=snapshot.slots.map(s=>s.slot_id===active.slot_id?{...s,occupancy:'EMPTY',reserved_by:null}:s);
 return {session,snapshot:{...snapshot,revision:snapshot.revision+1,slots,sessions:snapshot.sessions.filter(s=>s.session_id!==active.session_id),...counts(slots)}};
}
