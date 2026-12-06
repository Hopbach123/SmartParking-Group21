// Display guidance only. PostgreSQL/firmware remain the authority for closing.
export function passageGuide({session,gate,intent,command,serverNow}) {
 if(!session||gate?.owner_session_id!==session.session_id)return null;
 if(session.state==='RECOVERY')return {state:'RECOVERY',reason:session.recovery_reason};
 if(gate.state==='CLOSED')return null;
 if(gate.state==='CLOSING')return {state:'CLOSING'};
 if(!intent||intent.session_id!==session.session_id)return {state:'UNAVAILABLE'};
 if(!command||command.command_id!==intent.command_id||command.session_id!==session.session_id||
    command.gate_id!==gate.gate_id||command.action!=='OPEN')return {state:'WAIT_ACK'};
 if(['ERROR','TIMEOUT'].includes(command.state))return {state:'FAILED'};
 const ack=Date.parse(command.ack_at);
 if(command.state!=='CONFIRMED'||!Number.isFinite(ack))return {state:'WAIT_ACK'};
 if(!Number.isFinite(serverNow))return {state:'UNAVAILABLE'};
 const left=ack+30000-serverNow;
 return left>0?{state:'PASSAGE',seconds:Math.ceil(left/1000)}:{state:'EXPIRED'};
}
