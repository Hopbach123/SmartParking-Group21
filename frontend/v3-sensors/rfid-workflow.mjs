export function gateWorkflow(view, snapshot, gateId) {
 const gate = snapshot?.gates?.find(g => g.gate_id === gateId);
 const sessions = view?.sessions || [];
 const arrivals = (view?.arrivals || []).filter(a => a.gate_id === gateId);
 const owner = sessions.find(s => s.session_id === gate?.owner_session_id);
 const arrival = arrivals.find(a => (a.present && ['WAITING_CREDENTIAL','READY_FOR_REVIEW'].includes(a.state)) ||
   (a.state === 'BOUND_TO_SESSION' && sessions.some(s => s.session_id === a.session_id && ['ENTRY_PENDING','EXIT_PENDING'].includes(s.state))));
 const expired = arrivals.find(a => a.present && a.state === 'EXPIRED');
 const blocked = !!gate?.owner_session_id || view?.device_state !== 'ONLINE' || !gate?.trusted || gate?.state !== 'CLOSED';
 let hint = '';
 if (owner?.state === 'RECOVERY') hint = 'Cổng đang giữ phiên RECOVERY ' + owner.session_id.slice(0,8) + '. Cần xử lý phục hồi; tạo QR mới không giải phóng cổng.';
 else if (gate?.owner_session_id) hint = 'Cổng đang giữ một phiên. Chưa nhận lượt mới; không tự giải phóng bằng ACK hoặc đổi công tắc.';
 else if (view?.device_state !== 'ONLINE') hint = 'Thiết bị chưa ONLINE. Chờ đồng bộ trước khi xác nhận.';
 else if (!gate?.trusted || gate?.state !== 'CLOSED') hint = 'Cổng chưa được xác nhận CLOSED/trusted. Chờ evidence hợp lệ.';
 else if (arrival?.state === 'WAITING_CREDENTIAL') hint = 'Đã có xe chờ. Tap thẻ đã BOUND tại reader của cổng này.';
 else if (!arrival && expired) hint = 'Lượt chờ đã hết 60 giây. Gạt ARRIVAL phải, đợi 2 giây rồi trái; quẹt lại thẻ đã BOUND.';
 else if (!arrival) hint = 'Sau khi thẻ BOUND: bật ARRIVAL tại Wokwi, quẹt lại thẻ rồi xác nhận tại đây.';
 return {arrival, owner, hint, blocked};
}

export function selectEnrollment(view, selectedId, createdId) {
 const rows = view?.enrollments || [];
 const explicit = selectedId || createdId;
 if (explicit) return rows.find(e => e.enrollment_id === explicit);
 return rows.find(e => e.state === 'CLAIMED') || rows.find(e => e.state === 'BOUND') || rows[0];
}
