Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Chưa freeze, chưa được phép P02.

# API / MQTT / WS RC2

## API schema và R01 idempotency

Wire schema_version3.0; draft revision3.0-RC2. Strict UTF8 JSON object, reject duplicate JSON keys/NaN/extra fields/type coercion; request≤16KiB, MQTT≤16KiB, WS≤256KiB. UUID lowercase; timestamps UTCZ hợp lệ về lịch. Pydantic validators kiểm shape/cross-field; authorization/freshness/DB/evidence kiểm riêng, không suy đủ chỉ từ JSON schema.

Plate raw ASCII `[A-Za-z0-9 .-]{5,20}` → uppercase ASCII → remove space U+0020/dot/hyphen → `[A-Z0-9]{5,12}`; mọi ký tự khác bị reject, không Unicode normalization/AI/OCR. Card token32bytes base64url43ký tự canonical, khôngpadding; case-sensitive. Client tạo bằng CSPRNG, server validate/re-encode canonical và chỉ hashSHA256. Format validation không chứng minh entropy hoặc NFC thật.

`cards.create` là đăng ký token mô phỏng client giữ, không server-secret issuance. CardCreate={request_id,label,card_token}; label strip ASCIIspace,1..80ký tự, cấm controlchars. CardIssued={request_id,card_id,label,status:ACTIVE} không token. Server không echo token cảở response lỗi; log/audit/idempotency/cache chỉ chứa digest/IDs/redacted fields. Hidesensitiveinput trong validation errors. CardState GET/PATCH không token. Receipt ACTIVE là trạng thái lúcđăng ký, không trạng tháihiện tại; GETcardđể kiểmstatusmới.

**I4 replayable scope**: entry.scan,exit.scan,cards.create,cards.update,alerts.acknowledge,alerts.resolve,simulator.events. Key=(actor_id,operation,request_id), semantic hash canonicalJSONsortkeys từ normalizedplate hoặc label.strip và token_digest, không raw token. Replay đúngpayload trả nguyênHTTP/body commitbanđầu (card201,scan202...), không actuation lại; semantic khác409 IDEMPOTENCY_CONFLICT. Different request_id nhưng token đãđăng ký409 CARD_TOKEN_REGISTERED. Auth/RBAC kiểm lại trước replay; không trảcachechoactor/rolekhôngcònquyền.

Auth.login/logout/ws-ticket không có business request_id và không thuộc replay guarantee: login tạo authsession mới, logout lặp tokenđãrevoke401, ticketrequestmới tạoticketmới. 422validation/401auth/403FORBIDDEN/429limit xảyra trước businessidempotency khôngchiếmkhoá. Businessdeny403CARD_DENIED/CREDENTIAL_MISMATCH,409policy/503health được commit audit+cached result; retry sauđiều kiệnthayđổi cầnIDmới. Cached202khônghứastatushiện tại; GETsession/commandđể tra.

Mất response card201 saucommit: client giữ cùng token+request_id trong memory vàretry; receipt201/card_idgiữ nguyên, mộtcardrow. Mất response trướccommit: retry tạo mộtcard, kếtquả tương đương. Nếu client mất token hoặc tabđóng trước receipt, khôngkhôi phụctoken từserver: ADMIN tra audit theo request_id lấycard_id, blockcardcũ vớiIDmới và đăng kýtokenmới; khôngxóa/nhảphiên đanghold. Không lưu raw token vào log/audit/sessionStorage hoặc server receipt để retry. TOKEN_ALREADY_ISSUED củaRC1 bịretire, không có trongRC2errors.

## REST và role

ALL nghĩa hai deployment runtime_mode LIVE/SIMULATION; **role SIMULATION luôn bị chặn trong LIVE**, kểcảlogin/me/WS. UI DEMO làlocal, khônggọicácAPI. OPERATOR/ADMIN đượcscan trongcả hai mode nhưngkhônginject. SourceSnapshot=SIMULATION choPython, LIVE chỉchoWokwiprivateIoT; LIVE vẫn là môphỏngthiếtbị, khôngphầncứngthật. Mode do cấu hìnhserver cốđịnh lúcstartup; khôngrequest/body/header nàođượctựchọnmode hoặc fallback.

|Method/path|Roles|Mode|Request/response|
|---|---|---|---|
|POST /api/v3/auth/login|ANONYMOUS|ALL|LoginRequest → LoginResult200; SIMULATION user không login trong LIVE|
|POST /api/v3/auth/logout|OPERATOR, ADMIN, SIMULATION|ALL|No body →204, revoke session/WS|
|GET /api/v3/auth/me|OPERATOR, ADMIN, SIMULATION|ALL|AuthMe200|
|POST /api/v3/auth/ws-ticket|OPERATOR, ADMIN, SIMULATION|ALL|Origin allowlist, Ticket200, one-use30s|
|POST /api/v3/entry/scan|OPERATOR, ADMIN|ALL|ScanRequest → ScanAccepted202|
|POST /api/v3/exit/scan|OPERATOR, ADMIN|ALL|ScanRequest → ScanAccepted202|
|GET /api/v3/parking/snapshot|OPERATOR, ADMIN, SIMULATION|ALL|Snapshot200; source do server chọn|
|GET /api/v3/sessions|OPERATOR, ADMIN|ALL|SessionPage200; state/cursor/limit|
|GET /api/v3/sessions/{session_id}|OPERATOR, ADMIN|ALL|SessionView200 /404|
|GET /api/v3/gates/{gate_id}/commands/{command_id}|OPERATOR, ADMIN|ALL|CommandView200 /404|
|GET /api/v3/alerts|OPERATOR, ADMIN|ALL|AlertPage200; status/cursor/limit|
|POST /api/v3/alerts/{alert_id}/acknowledge|OPERATOR, ADMIN|ALL|AlertAction → AlertView200|
|POST /api/v3/alerts/{alert_id}/resolve|ADMIN|ALL|AlertAction → AlertView200, active condition409|
|POST /api/v3/admin/cards|ADMIN|ALL|CardCreate(request_id,label,card_token) → CardIssued201 không token|
|GET /api/v3/admin/cards/{card_id}|ADMIN|ALL|CardState200 chỉ metadata/status/revision|
|PATCH /api/v3/admin/cards/{card_id}|ADMIN|ALL|CardUpdate → CardState200|
|GET /api/v3/audit|ADMIN|ALL|AuditPage200; correlation_id/cursor/limit|
|POST /api/v3/simulator/events|SIMULATION|SIMULATION_TEST_ONLY|SimulatorRequest →202; qua cùng validation/ingestion|
|GET /health|ANONYMOUS, OPERATOR, ADMIN, SIMULATION|ALL|Liveness200, không secret/DB detail|
|GET /api/v3/ready|ADMIN|ALL|Readiness200/503|

GET admin card metadata làbổsungRC2 phục vụreview credential mất; khôngthêmraw secretread. KhônggenericgateOPEN/CLOSE, slotPATCH/reset, sessionforce/cancel/recoveryresolveAPI. Unknownlegacy /api/parking/gate và/ws/parking **404trongv3process**; v1 chỉchạyriêng vớibroker/DB/configriêng, reverseproxykhôngroutelegacyvềv3. ADMINkhông cóbypass.

Cursor base64url(time,id), ordercreated_at/idtăngdần, defaultlimit50/max100, malformedcursor422. Snapshot chứaexact4slots/2 gates, tấtcảnonterminalsession≤4, tốiđa20unresolvedalerts mới nhất vàopen_alert_counttổng; historyphântrang. No-storemọiresponses. CORS/Originallowlistcụthể, Authorization/Content-Typeđượcphép; khôngwildcard.

ErrorResult={schema_version,error:{code,message,correlation_id,request_id:null|uuid,retryable}}. 401 AUTH_REQUIRED/AUTH_INVALID/AUTH_EXPIRED;403 FORBIDDEN/CARD_DENIED/CREDENTIAL_MISMATCH;404 NOT_FOUND;409 IDEMPOTENCY_CONFLICT/CARD_TOKEN_REGISTERED/PARKING_CAPACITY_EXHAUSTED/CARD_ACTIVE_SESSION/PLATE_ACTIVE_SESSION/GATE_BUSY/SESSION_NOT_ACTIVE/REVISION_CONFLICT/ALERT_CONDITION_ACTIVE;422 INVALID_REQUEST/INVALID_PLATE/INVALID_CURSOR/TOPIC_PAYLOAD_MISMATCH;429 RATE_LIMITED vớiRetry-After;503 DATABASE_UNAVAILABLE/DB_RETRY_EXHAUSTED/DEVICE_UNAVAILABLE/BASELINE_UNTRUSTED/GATE_UNTRUSTED/BROKER_UNAVAILABLE. Saucommit202,publishmơ hồ khôngđổi historical202; command/sessionchuyểnrecovery theoState, khôngreturnclaim“chưa gửi”.

## MQTT schemas / R03

Prefixsmartparking/group21/v3 trênprivatebroker; v1wiregiữ nguyên. Deviceidentityesp32-01 chỉmộtproducerđượclease theo mode. Pythonprimary cóhai gate loops độc lập. QoS1/retained=false cho tấtcảtopic dưới; LWTschema riêng khôngseq.

|Topic suffix|Publisher|Model|
|---|---|---|
|devices/{device_id}/heartbeat|Producer|Heartbeat|
|devices/{device_id}/status|LWT hoặcgracefuloffline|Offline|
|devices/{device_id}/slots/{slot_id}/state|Producer|SlotEvent|
|devices/{device_id}/snapshot|Producer|DeviceSnapshot|
|devices/{device_id}/resync_request|BE|ResyncRequest|
|gates/{gate_id}/command|BE|CommandPayload|
|gates/{gate_id}/ack|Producer|GateAck|
|gates/{gate_id}/passage|Producer|Passage|

Exactfields trongcontract_models_draft.py/mqtt-schemas.json vàexamples.json. Mọi sequencedinbound gồm schema_version,event_id,device_id,boot_id,connection_id,seq. Slot/ACK/passage/snapshot thêmrun_id,mode_epoch. Heartbeat trước handshake khôngcầnrun/epoch; chỉonline/uptime_ms. LWT gồm version/event/device/boot/connection/status offline,khôngseq vìcốđịnhlúcCONNECT; servercheckcurrentconnection,khôngadvancewatermark. received_atUTCservergắn,bấtbiến; khôngtin device timestamp.

SlotEvent occupiedbool,slot_id,session_id/command_idcùngnull hoặccùngcó. Khôngcontext vẫncóthểupdateoccupancytrusted nhưng khôngsessioncompletion. OCCUPIEDcontext trỏENTRYOPEN; EMPTYcontext trỏEXITOPEN. GateAckstatus OPENED/CLOSED/ERROR,ERRORcầnerror_code/nonERRORnull; ack phảiđúngtopic/gate/device/context/target/deadline vàsessionkhôngRECOVERY. Passage ENTERED/CLEARED trỏOPENcommand; ACKkhông tựtạoENTERED. CLOSEpayloadclear_event_idbắt buộc,cùngparentOPEN trongDB; OPENclear_event_idnull. Devicecầnrejectexpiredcommand vàdedupcommand_id+hashtrongboot; serverguardkhông thaythiếtbịdedup.

### Thuật toán sequencing đãchốt

1. KiểmACL/topic/bodytype/size/schema/device. Unknownboot không được kíchhoạtbằngsensor/ACK; chỉheartbeatknownproducer khởihandshake; retiredbootreject. Sai currentconnection/run/epochkhông đượcthaybusinessstate.
2. Seq global theo(device_id,boot_id),bắtđầu1,tăngmọiHeartbeat/Slot/ACK/Passage/Snapshot; connectionđổi khôngresetseq nếubootgiữ nguyên. Backendoutboundcommand/resync khôngthuộcseq này.
3. Với basic-valid message đúngcurrentboot/connection, đọc `observed_before=max_observed_seq` trướcmessage, rồi cậpnhật maxobserved=max(old,seq) durable. Eventduplicate theoevent_id hoặc(device,boot,seq):samecanonicalhash/topic no-op,kháchash EVENT_CONFLICT→audit+revoke; khôngoverwriteeventgốc. Payloadhash gồmtopic+canonicalbody; giữauditrejectedattemptsriêng.
4. ONLINE chỉápdụngseq=last_seq+1. Seqlớnhơnexpected làGAP: khôngápdụngpayload, khôngbuffer/reorder, revokeaffectedtrust+sessionRECOVERY, issue mộtchallenge/epochmới. Seqthấphơnexpectednếuchưaseen thìSTALEaudit,khôngapply. Nếubịđảotopic, ưu tiênfailclosed, khôngchờpacketthiếu đểtiếptụccấpgrant.
5. KhiSYNCING, packetskhácsnapshotkhông đượcápdụngstate (heartbeatcóthểcậpnhậtlastseen). Khôngissuechallengechomỗi gap mới; currentresync_id/epoch cốđịnh10s. Maxobserved vẫnghi cácbasic-validseq của currentboot/conn đểsnapshotkhôngrollback.
6. Snapshotacceptchỉnếu currentresync/run/epoch/boot/connectionkhớp, trướcchallenge10s,exact4slots+2 gateskhôngtrùngIDs,seq>observed_before. Nếu mộtheartbeatn+1đếntrướcsnapshotn, snapshotbịSTALEreject; khôngretrofitwatermark. Producer cóthểgửi freshsnapshotechochallenge trướcdeadline; nếu khônghết10s→OFFLINE,operator/dev reconnect đểchallenge mới.
7. Snapshotaccept atomically setobservations,last_seq=seq,maxobserved=seq,baseline/trust theođiều kiện. SnapshotOPEN không grant; CLOSEDclear/noownerbootstrap cóguard. Packetcu seq≤watermark đếnsau bịaudit/no-op, khôngreplaytransition. Subsequentseqgap lạiinvalidate. LWToldconnection khôngảnhhưởng currentlease.

Ví dụcross-topic: đãaccept10;slot12đếntrướcheartbeat11→GAP vàRECOVERY. 11đếnsau khôngreorderđểlàmnhưkhôngmấtliênlạc. Snapshot15đúngchallenge vàseq>mọiobserved cóthểkhôi phụcsensor; **không khôi phục các transition11/12**, không tựACTIVE/COMPLETED. RC2không cóeventreplay,khônghứareconstructcounts.

## WebSocket

WS/ws/v3/parking chỉtypeparking.snapshot full snapshot,version3.0,stream_id/revision/datađồngnhất. Snapshot.source LIVE|SIMULATION do mode BE; roleSIMULATIONkhôngsubscribeLIVE. AuthRESTticket30soneuseboundOrigin/auth, protocols[smartparking.v3,ticket.<opaque>], serverchọnsmartparking.v3,redactheaders; noURLtoken. Authrevoke/expiry→close1008; clientxinnewticket.

Đăngkývàinitialsnapshot cùngcontrol lock; mỗivisiblecommitrevision+1mộtlần, full snapshot consistent. Clientbuffer≤64khiRESTGETsnapshot,samestreamapplyhighestrevision,olderduplicateignore. Newstreamdiscard/resnapshot; khácstreamREST/WSclosevàresubscribe. Queueoverflow1013→RESTresync; malformed/stale/10stimeout→khóascan+reconnect1/2/4/8/16/30s+jitter≤20%. KhôngWScommand/inboundbusinessmessage,khôngresendPOSTkhi reconnect/refresh.

## R08 transport feasibility

PrimarydevtestRC2 chọnPythonPahoMQTTsimulator,publishQoS1,hai gate độc lập. Đây làthiết kếkhảthi vớiPython/Paho đãcótheoP00, **simulatorv3chưa đượctriểnkhai/chạy**. PubSubClientv1publishQoS0,buffers512vàmộtservo khôngđápứngv3; v1giữ nguyên. Wokwiv3chưa chọn/thaythưviện,chưa2 servowiring,chưaUTCexpiryclock/RAM/TLSmeasurement,chưa compile/run. MuốnWokwiv3 phải P03plan/reviewtransport/compile/integration riêng; khônghạQoSngầmhoặcbáoPASS. 16KiB làserverrejectlimit, khôngbằng chứngESP32bufferhoạtđộng.
