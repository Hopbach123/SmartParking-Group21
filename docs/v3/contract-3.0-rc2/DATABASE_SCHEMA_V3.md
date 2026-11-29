Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Hướng kiến trúc/phạm vi đã được chấp thuận; RC2 chưa freeze, P02 chưa được phép.

# PostgreSQL schema RC2 và transaction

## DDL và bằng chứng

`schema_v3.review.sql` là draft cập nhật, chưa apply hoặc kiểm cú pháp trên PostgreSQL. UUID sinh bởi app, UTC timestamptz, revision/seq bigint không vượt2^53−1. SQL dùng CHECK enum và FK ON DELETE RESTRICT. P02 phải tạo Alembic/roles/constraint guards và kiểm thử PG thật; offline string checks không chứng minh SQL chạy đúng.

```mermaid
erDiagram
 operator_users ||--o{ auth_sessions : authenticates
 auth_sessions ||--o{ ws_tickets : tickets
 operator_users ||--o{ cards : registers
 cards ||--o{ parking_sessions : uses
 parking_slots ||--o{ parking_sessions : holds
 devices ||--o{ device_boots : history
 devices ||--|{ parking_slots : reads
 devices ||--|{ gate_devices : controls
 parking_sessions ||--o{ gate_commands : authorizes
 gate_devices ||--o{ gate_commands : executes
 gate_commands ||--|| outbox : dispatches
 device_events ||--o| session_evidence : supports
 parking_sessions ||--o{ session_evidence : aggregates
```

|Table|Khóa, dữ liệu và constraints|
|---|---|
|runtime_state|singleton=1, run/stream/revision; control lock cho mọi visible mutation|
|operator_users|user UUID, username UNIQUE, password hash, role OPERATOR/ADMIN/SIMULATION, active|
|auth_sessions / ws_tickets|hash token/ticket UNIQUE, FK user/auth, expiry/revoke/one-use; không raw secret|
|devices / device_boots|device esp32-01; boot/connection/run handshake; last_seq/max_observed_seq, mode_epoch; retired boot registry|
|parking_slots|PK CHECK P01–P04, FK device, occupancy/trusted; not trusted⇒UNKNOWN|
|cards|token_hash UNIQUE; registration_actor_id FK + registration_request_id UNIQUE theo actor; label,status,revision; không raw token|
|parking_sessions|FK card/slot/actor, plate_raw/canonical,state,timestamps/recovery; ba partial unique indexes|
|gate_devices|PK CHECK ENTRY/EXIT, FK device/owner_session; trusted/confirmed/pose/revision; owner riêng|
|gate_commands|command UUID, FK gate/session, action, state, dispatch_state, run/epoch/boot/conn, deadline/ack/terminal_at; CLOSE cần parent OPEN+clear_event_id|
|device_events|event_id UNIQUE, UNIQUE(device,boot,seq); LWT seqNULL, topic/payload hash/time/outcome; không overwrite event gốc khi duplicate|
|session_evidence|FK event và composite FK(command,gate,session), kind,run/epoch/time; UNIQUE(session,command,kind)|
|outbox|command UNIQUE, payload immutable, run,state,attempted_at; một application attempt, không auto replay|
|idempotency_records|PK(actor,operation,request_id), request_hash,HTTP/body,created_at; replayable body luôn redacted/không token|
|alerts / audit_logs|Một unresolved code/entity; audit append-only, correlation và redacted details|
|rate_limit_buckets|Atomic counter theo hash key/operation/window|
|legacy_events|PK(source_hash,table,id), archive JSON; không tạo phiên xe từ trust marker v1|

App role không INSERT/DELETE identity rows devices/slots/gates; migration seed chính xác1device/4slot/2 gate UNKNOWN trong transaction. Readiness503 nếu thiếu hàng hoặc sai names. CHECK giới hạn tên hợp lệ không tự chứng minh đủ4rows; seed+privileges+readiness là bắt buộc.

## R04 — plate và active uniqueness

Canonicalization cố định: kiểm raw ASCII `[A-Za-z0-9 .-]{5,20}` trước; uppercase ASCII; bỏ duy nhất space U+0020, dot và hyphen ASCII; kết quả phải `[A-Z0-9]{5,12}`. Không chấp nhận tab/newline/Unicode-lookalike hoặc silently bỏ ký tự khác. `51a-123.45` và ` 51A 12345 ` đều thành `51A12345`. Raw input hợp lệ có thể lưu riêng để hiển thị, canonical dùng đối chiếu, fingerprint và unique index.

Tập non-terminal tường minh trong cả ba partial indexes: `('CREATED','RESERVED','ENTRY_PENDING','ACTIVE','EXIT_PENDING','RECOVERY')`. Terminal `COMPLETED/CANCELLED` không thuộc predicate. Chuyển ACTIVE/pending→RECOVERY không rơi khỏi index, vì vậy vẫn khóa slot/card/plate. Chỉ transition terminal hợp lệ mới nhả uniqueness. Không release khi EMPTY snapshot mà session còn RECOVERY. Offline concurrency tests chỉ kiểm mô hình lock/constraints đã thiết kế; thực thi PG concurrent requests vẫn BLOCKED.

## Transaction order và idempotency

READ COMMITTED mutation: control-row FOR UPDATE → current device context → idempotency key → card → gates ENTRY/EXIT theo thứ tự → slots P01..P04 → session UUID. Một writer cho4 ô, serialize transaction ngắn; không giữ DB transaction khi chờ mạng. Read snapshot REPEATABLE READ read-only. Không dùng nhiều MQTT owner/multiworker.

Auth/RBAC/strict validation/rate limit trước business transaction; trong transaction recheck current credentials/health khi intent mới. Lookup idempotency sau auth/RBAC nhưng trước policy mới: cùng hash trả cachedHTTP/body không gửi MQTT, khác hash409. Authentication401/403FORBIDDEN, schema422 và rate429 không tạo replay record. Business deny403CARD_DENIED/CREDENTIAL_MISMATCH,409policy,503health được commit cùng audit/cache; muốn thử lại sau thay điều kiện phải request_id mới.

Entry transaction khóa card, chọn trusted EMPTY chưa non-terminal session bằng FOR UPDATE SKIP LOCKED, insert RESERVED→ENTRY_PENDING + gate owner + OPEN PENDING + outboxREADY + cached202 + audit + revision, commit rồi worker mới dispatch. EXIT khóa matching ACTIVE pair và EXIT gate, không checkFULL nhưng cần device/gate/slot trust, giữ reservation tới COMPLETED. DB unique violations rollback và retry transaction tối đa3, sau đó503 DB_RETRY_EXHAUSTED; không publish trong retry.

Card registration: client gửi token CSPRNG; canonical fingerprint từ label.strip và SHA256(token). Token chỉ tồn tại ở request memory, DB lưu hash. Cards row + receipt201 idempotency + audit được commit nguyên tử. Samekey/token/label trả cùng receipt201; khác payload409. registration actor/request UNIQUE bảo vệ thêm, token_hash UNIQUE ngăn cùng token đăng ký dưới ID mới (409 CARD_TOKEN_REGISTERED). Label trống sau strip hoặc control chars422. Logout/login/ticket là auth exchange, không có business request_id replay.

## R07 — crash boundary

Mark ATTEMPTED durable dưới control lock trước gọi publish một lần; READY/ATTEMPTED và commandPENDING chưa có effect confirmation. Outbox dispatch_state và command state độc lập. `terminal_at` NULL chỉ khi PENDING, nonNULL khiCONFIRMED/ERROR/TIMEOUT. ACK confirmation và evidence/pose/revision/cache không đổi phải commit cùng transaction; worker không được ghi đè ACKED bằng kết quả publish trả chậm.

Crash rollback trước intent commit: không durable reservation/command, không publish; retry có thể tạo mới với cùng request_id. Crash sau commit nhưng trước ATTEMPTED: run cũREADY→SUPPRESSED, commandTIMEOUT, sessionRECOVERY khi restart; không tự gửi lại. Crash sau ATTEMPTED (trước hoặc sau bytes publish): AMBIGUOUS/TIMEOUT, giữ hold. Sau ACK đã tới memory nhưng chưa DBcommit: như mất ACK. Sau ACK đã commit: giữCONFIRMED/ACKED terminal, không publish lại; restart chỉ revoke trust và đưa phiên chưa terminal vàoRECOVERY. COMPLETED/CANCELLED vẫnterminal.

Cross-table guard P02 phải kiểm CLOSE parent là OPEN cùng gate/session/current epoch, clear_event làCLEARED của parent, gate owner đúngsession, context device hiện hành. Composite FK/CHECK trong draft không đủ tự xác minh các điều kiện này: thực thi bằng constraint trigger hoặc DB-role/repository boundary có integration tests, không tuyên bố đã PASS.

## Migration / rollback

SQLite gốc giữ nguyên. Dùng backup API trên bản copy consistent, lưu hash/version/row counts; import idempotent vào legacy_events, không dựng ACTIVE/card/plate giả. DB test/schema/volumes riêng; rollback stopv3, quay code/configv1 và SQLite không sửa. Không drop DB thật hoặc tự chạy migration trongP01. PostgreSQL locks/constraints/rollback cònBLOCKED đếnP02 sauphê duyệt.


## R07 — fault injection checkpoints bắt buộc cho P02/P08

|Checkpoint crash|Durable state|Restart outcome|Fault test|
|---|---|---|---|
|C0 trước intent COMMIT|Không reservation/command/outbox mới|Rollback, same request_id có thể tạo một intent mới|Kill trướcCOMMIT, assert0rows/no publish|
|C1 sauCOMMIT trước ATTEMPTED|Sessionpending,commandPENDING,outboxREADY|TIMEOUT/BACKEND_RESTART,SUPPRESSED,RECOVERYhold|Restart,assert0newpublish vàsameidcached202|
|C2 sauATTEMPTED trước publish|OutboxATTEMPTED,commandPENDING|AMBIGUOUS/TIMEOUT,RECOVERY|Kill tại hook,khôngclaimchưađếngate|
|C3 sau publish/PUBACK trướcapplicationACK|CóthểservođãOPEN,DBchưaACK|AMBIGUOUS/TIMEOUT,UNKNOWN,hold|DropACK+restart,no autoOPEN/CLOSE|
|C4 ACKreceived trước ACKtransactionCOMMIT|ACKchỉmemory,DBPENDING|NhưlostACK,TIMEOUT/recovery|Kill trướcACK commit;lateACKaudit|
|C5 sauACK COMMIT trướcHTTP/WSnotify|CONFIRMED/ACKED+evidence/pose durable|Giữterminalcommand,trustinvalidate;nonterminalsessionRECOVERY|Restart,notdowngradeCONFIRMED,no republish|
|C6 sauCOMPLETEDcommit|Terminalsession,holdsđãreleasehợp lệ|GiữCOMPLETED,khôngtáitạophiên|Replayrequest/events khôngdoublecount|

Cáccheckpoint làthiết kếhooktest, chưakillứngdụngthậtP01. Offlinecrashmodel chỉkiểmruleđích; realPG+privatebrokerintegration vẫnBLOCKED. ACKvàterminal_at/evidence/outboxstate/revisionphảicùngtransaction; observerkhôngnhậnCONFIRMEDtrướccommit.
