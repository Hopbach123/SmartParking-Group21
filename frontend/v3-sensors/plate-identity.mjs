import {gateWorkflow} from './rfid-workflow.mjs';

export const normalizePlate=value=>String(value||'').toUpperCase().replace(/[ .-]/g,'');

export function plateIdentity(view,arrival,owner){
 const event=view?.events?.find(e=>e.event_id===arrival?.selected_read_event_id);
 const card=view?.pool_cards?.find(c=>c.card_id===event?.card_id);
 const binding=view?.bindings?.find(b=>b.card_id===event?.card_id);
 const session=owner||view?.sessions?.find(s=>s.session_id===arrival?.session_id||s.card_id===event?.card_id);
 const expected=arrival?.gate_id==='EXIT'?session?.plate:binding?.normalized_plate;
 return {event,card,binding,session,expected};
}

export function identityWarning(view,snapshot,recognitions,now=Date.now()){
 for(const gate of ['ENTRY','EXIT']){
  const {arrival,owner}=gateWorkflow(view,snapshot,gate);
  if(!arrival||arrival.state!=='READY_FOR_REVIEW'||Date.parse(arrival.expires_at)<=now)continue;
  const {event,card,binding,session,expected}=plateIdentity(view,arrival,owner);
  if(!event)continue;
  const base={arrivalId:arrival.arrival_id,gate,card:card?.label||(binding?'Thẻ cá nhân':'Thẻ vừa quẹt')};
  if(!event.card_id)return {...base,key:`${arrival.arrival_id}/${event.event_id}/unknown`,kind:'UNKNOWN_CARD'};
  if(gate==='EXIT'&&!session)return {...base,key:`${arrival.arrival_id}/${event.event_id}/no-session`,kind:'NO_SESSION'};
  const job=recognitions[arrival.arrival_id];
  if(!job?.usable||job.recognition_status!=='READY'||Date.parse(job.expires_at)<=now||!expected)continue;
  if(normalizePlate(job.plate_normalized)!==normalizePlate(expected))return {...base,kind:'PLATE_MISMATCH',expected,observed:job.plate_normalized,source:'OCR',key:`${arrival.arrival_id}/${event.event_id}/${job.recognition_id}/${expected}`};
 }
 return null;
}
