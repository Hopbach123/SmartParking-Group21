Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Hướng kiến trúc/phạm vi đã được chấp thuận; RC2 chưa freeze, P02 chưa được phép.

# State machines RC2 — transitions và failure matrix

## Non-terminal và evidence

Non-terminal: CREATED, RESERVED, ENTRY_PENDING, ACTIVE, EXIT_PENDING, RECOVERY. Terminal: COMPLETED, CANCELLED. CREATED/RESERVED là bước transaction, không public API. ENTRY_PENDING→ACTIVE cần OPEN_ACK+ENTERED+CLEARED+CLOSE_ACK+SLOT_OCCUPIED. EXIT_PENDING→COMPLETED cần OPEN_ACK+ENTERED+CLEARED+CLOSE_ACK+SLOT_EMPTY. Mọi evidence phải khớp session/slot/gate/OPEN-chain/device/boot/connection/run/epoch và thứ tự passage. ACK không thay passage; snapshot không thay transition.

```mermaid
stateDiagram-v2
 [*] --> CREATED
 CREATED --> RESERVED: atomic reservation
 RESERVED --> ENTRY_PENDING: OPEN intent committed
 ENTRY_PENDING --> ACTIVE: all entry evidence committed
 ACTIVE --> EXIT_PENDING: matching scan and safe EXIT
 EXIT_PENDING --> COMPLETED: all exit evidence committed
 CREATED --> CANCELLED: provably no dispatch
 RESERVED --> CANCELLED: provably no dispatch
 ENTRY_PENDING --> RECOVERY: uncertainty
 ACTIVE --> RECOVERY: uncertainty
 EXIT_PENDING --> RECOVERY: uncertainty
 RECOVERY --> RECOVERY: operator hold only
```

## ENTRY transition table

|Current|Event|Guard|Next / side effect|
|---|---|---|---|
|None|ENTRY scan|Auth+card ACTIVE+canonical plate/card unique, baseline4,available>0,ENTRY closed/clear/trusted/noowner|Atomic CREATED→RESERVED→ENTRY_PENDING,OPENPENDING/outboxREADY; receipt202|
|ENTRY_PENDING|OPENED ACK|Matching OPEN before deadline,currenttrust,notRECOVERY|GateOPEN confirmed; lưu OPEN_ACK; giữ slot|
|ENTRY_PENDING|ENTERED|Đã có OPEN_ACK đúngchain|Lưu passage; chưa CLOSE|
|ENTRY_PENDING|CLEARED|Có ENTERED,trust/grant còn hiệu lực|Lưu clear và tạo CLOSE một lần,parent OPEN,clear_event_id|
|ENTRY_PENDING|CLOSED ACK|Đúng CLOSE trước deadline|GateCLOSED confirmed,release gate owner; giữ slot|
|ENTRY_PENDING|OCCUPIED transition|TrustedEMPTY→OCCUPIED,matching slot/session/ENTRYOPEN|Lưu SLOT_OCCUPIED,không suy passage|
|ENTRY_PENDING|Evidence set complete|Đủ5 evidence,currentvalidcontext,khôngRECOVERY|ACTIVE,entry_atUTC; vẫn giữ slot/card/plate|
|ENTRY_PENDING/ACTIVE|Timeout/offline/restart/conflict|Affected scope|RECOVERY,hold và alert; không release|

## EXIT transition table

|Current|Event|Guard|Next / side effect|
|---|---|---|---|
|ACTIVE|EXIT scan|Exact canonical plate+card,slotOCCUPIEDtrusted,EXITclosed/clear/trusted/noowner,deviceONLINE|EXIT_PENDING+OPENintent; không checkFULL|
|EXIT_PENDING|OPENED ACK|Đúng EXITOPEN/currentcontext/deadline|Lưu OPEN_ACK,gateOPEN; chưaCOMPLETED|
|EXIT_PENDING|EMPTY transition|TrustedOCCUPIED→EMPTY,matching slot/session/EXITOPEN|Lưu SLOT_EMPTY; vẫn giữ reservation|
|EXIT_PENDING|ENTERED→CLEARED|ACKOPEN hiện hành,cùng lượt,đúng thứ tự|Lưu passage, tạo CLOSEonce|
|EXIT_PENDING|CLOSED ACK|Đúng CLOSE/parent/clear/deadline|Lưu CLOSE_ACK,gate CLOSED,releasegate owner|
|EXIT_PENDING|Evidence set complete|Đủ5 evidence và currentcontext|COMPLETED,exit_atUTC,release slot/card/plate|
|EXIT_PENDING|Timeout/offline/restart/conflict|Bất kỳ evidence bắt buộc mơ hồ|RECOVERY; EMPTYđãthấy cũng không nhảslot|

OCCUPIED/EMPTY có thể tới trước hoặc sau CLOSE_ACK trong deadline; sensor muộn trước deadline được gom, sau khiRECOVERY chỉ audit/observation, không hoàn tất tự động. Passage phải có ENTERED trướcCLEARED và sauOPEN_ACK; passage tới trước ACK hoặc đảo thứ tự gây conservative RECOVERY, không reorder/replay để bịa evidence.

## R02 — failure/timeout matrix

|Fault|ENTRY|EXIT|Hold/điều khiển|
|---|---|---|---|
|OPEN ACK mất|Sau5s commandTIMEOUT; không grant passage|Tương tự|RECOVERY; không coi publish/PUBACK làOPEN; không resend|
|ENTERED mất|Không coi CLEARED đơn lẻ làpassage|Tương tự|Không tạoCLOSE; RECOVERY khi trái thứ tự hoặc clear deadline|
|CLEARED mất|Sau30s từOPEN_ACK alert/RECOVERY|Tương tự|Không timer-close, giữ last-knownpose và revoke trust|
|Sensor trễ trước60s|GomOCCUPIED khi5evidenceđủ→ACTIVE|GomEMPTY khiđủ→COMPLETED|Không release chỉ do gateclose|
|Sensor thiếu/sau60s|RECOVERY|RECOVERY dùsensorEMPTYtới sau|Hold; late event không tự chạy tiếp|
|CLOSE ACK mất|Sau5s CLOSE TIMEOUT|Tương tự|Không giảCLOSED/release; giữ gate owner/slot vàRECOVERY|
|Device offline/brokerlost|AffectedslotsUNKNOWN,gateuntrusted,sessionRECOVERY|Tương tự|KhôngautoOPEN/CLOSE/resume|
|Backend restart|Lệnh chưa terminalTIMEOUT;trustUNKNOWN;sessionRECOVERY|Tương tự|Terminalcommand/evidence giữ, không replay;terminalsession giữ|
|Late ACK sauTIMEOUT|Chỉaudit,không CONFIRMED|Tương tự|Khônggrant/release|

Timeout policy RC2: ACK5s từ commandcreation; heartbeat10s,offline30s; clear30s từOPEN_ACK; tổngentry/exit60s từscancommit; resync10s; watchdog≤1s. received_at>=deadline làlate. Đây policy môphỏngchưa đo, khôngcamkết latencyWokwi.

## Gate command và dispatch

CommandPENDING→CONFIRMED/ERROR/TIMEOUT, terminal immutable. PoseCLOSED→OPENING→OPEN→CLOSING→CLOSED; lỗi/timeout/mấttrust→ERROR/UNKNOWN,confirmed=false. Owner tồn tại từOPENintent đếnCLOSE ACK; pendingunique theo gate. OutboxREADY→ATTEMPTED→ACKED hoặcSUPPRESSED/AMBIGUOUS. Explicit preflight lỗi trước ATTEMPTED có thểERROR/PRECONDITION_FAILED; sauATTEMPTED bất kỳ kếtquảdeliverymơ hồ giữAMBIGUOUS+RECOVERY và terminalTIMEOUT khiACKdeadline (hoặcrestart). ACK sau khi grant đãrevoke/RECOVERY chỉaudit; khôngkhôi phụcquyền. Worker nhận PUBACK muộn không ghiđè ACKED/CONFIRMED.

## Connectivity và sequencing

UNKNOWN→SYNCING từheartbeatACLhợp lệ; matchingfull snapshot→ONLINE; gap/conflict→DESYNCED/SYNCING; LWT/timeout→OFFLINE. MỗiMQTTconnect đổiconnection_id,bootđổi khi reboot; cùngbootkhôngresetseq. Handshake tăngmode_epoch bềnvững,run_id/stream_id đổimỗi lầnBackendstartup. Mộtchallenge hiệnhành trong10s; không tăngepoch cho mỗi packet đếnkhi đangSYNCING. Snapshotbịstale/partial không thaytrust; hết deadlineOFFLINE và operator/dev khởilạikết nối để bắtđầuchallenge mới. Khôngresync-loop vôhạn.

Chi tiết seq/watermark trong API_MQTT_WS_SPEC. Snapshot full chỉthay observation/trust, không dựng lại các lượt đãmất. GateCLOSED+passageCLEAR+noactivecmd chỉbootstrap khi khôngowner/sessionmơ hồ; snapshotOPEN không grant. PhiênRECOVERY không đượcbootstrapthànhACTIVEhoặcCOMPLETED.

## R05 — quy trình người vận hành và demo phục hồi giới hạn

1. OPERATOR nhận alert, dừngscanảnhhưởng; xem session,command,slot/gate trust vàcorrelationIDs. KhôngnhấnOPEN/CLOSE thủcông hoặc sửaDB.
2. OPERATOR acknowledge alert và lưu log Backend/MQTT/simulator, evidence hiệncó/thiếu, UTC/run/epoch/boot/seq. ACKalert khôngresolvephiên.
3. Khôi phục broker/device kết nối; handshake full snapshot khôi phụcsensor observation. KiểmtraRECOVERY vẫngiữ slot/card/plate vàUIkhóa đườngbypass.
4. ADMIN review evidence và incident; cóthể resolve alert conditionđãclear (trừRECOVERY_REQUIRED), không resolveSession. Thiếuevidence thìescalate đểduyệt recoveryrevisionriêng.
5. DemoRC2 chứng minh “detect→hold→reconnect/resync→hold vẫngiữ”, **không** chứng minh phiên tựhồi phục hoànchỉnh. Muốn demo happy-path mới: tạo **môi trườngtestmới** vớiDB/brokernamespace/run/evidence riêng và fixture mới; giữ nguyênDB/logs incidentcũ, khôngxóa/forcecomplete cho đẹp sốliệu.

Giới hạn: RC2 chưa có đường vận hành giải phóngphiênRECOVERY; sau4phiênhold có thể không nhậnxe mới. Đây blocker cho nghiệmthu recovery toàntrình, không được ghi E2ErecoveryPASS. Khôngforce-open/force-complete/cancelAPI trongRC2.
