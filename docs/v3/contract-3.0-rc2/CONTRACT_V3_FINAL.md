> **Trạng thái hiện hành 07/11/2026: USER_APPROVED/FROZEN. P02_DATABASE được phép; xem APPROVAL_RECORD.md. Phần review bên dưới được giữ làm lịch sử.**

Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Hướng kiến trúc/phạm vi đã được chấp thuận; RC2 chưa freeze, P02 chưa được phép.

# Contract v3 RC2 — bàn giao P01 để review

“FINAL” là tên file bàn giao, không phải trạng thái phê duyệt. RC1 được bảo toàn trong thư mục new-scope-p01; mọi sửa RC2 nằm ở new-scope-p01-rc2. Phê duyệt hướng kiến trúc không đồng nghĩa phê duyệt freeze, không cho phép P02.

## Phạm vi bất biến

Đúng bốn slot P01/P02/P03/P04; PostgreSQL; hai gate ENTRY/EXIT độc lập; FastAPI, MQTT, WebSocket; React2D; plate nhập tay và card RFID/NFC mô phỏng; auth/RBAC, audit, alerts và recovery hold. Không OCR/camera, không mở rộng số ô, không phần cứng thật hoặc production deployment. Python MQTT simulator là producer v3 chính cho dev/test theo R08; Wokwi v3 hai servo là track tùy chọn chưa compile/run, không gọi simulator là Wokwi.

```mermaid
flowchart LR
 UI[React 2D] <-->|REST /api/v3 + WS /ws/v3/parking| BE[FastAPI authority]
 BE <--> DB[(PostgreSQL sp_v3)]
 BE <-->|MQTT v3 / ACL riêng| MQ[Private broker]
 MQ <--> SIM[Python simulator v3]
 SIM --> ENTRY[ENTRY gate + passage model]
 SIM --> EXIT[EXIT gate + passage model]
```

Một Backend writer/MQTT owner, giành ownership lock trước ingestion/dispatch. Hai gate có owner/pending/state/ACK riêng, dù giao dịch revision được serialize bằng control-row lock. Hai gate có thể cùng PENDING; không dùng direction của một servo để gọi là hai gate.

## Bất biến I1–I12

|ID|Quy định RC2|
|---|---|
|I1|occupied + empty + unknown =4. UNKNOWN không là EMPTY|
|I2|Mỗi slot tối đa một session non-terminal giữ chỗ|
|I3|Mỗi card và canonical plate tối đa một session non-terminal|
|I4a|Các operation idempotent có cùng actor+operation+request_id+semantic hash tạo tối đa một tác dụng; khác hash409|
|I4b|Với operation replayable liệt kê trong API spec, cùng key/hash trả nguyên HTTP/body đã commit. Auth login/logout/ticket không thuộc giao thức replay này; không có ngoại lệ card secret response trong RC2|
|I5|OPEN confirmed chỉ từ ACK đúng gate/command/session/device/boot/connection/run/epoch/target, trước deadline và session không RECOVERY|
|I6|Restart/offline không tự OPEN/resume. Không tự replay outbox actuator|
|I7|Sai plate/card không mở gate, có deny/audit/alert|
|I8|ENTRY cần baseline đủ4 đáng tin, gate sẵn sàng và còn trusted EMPTY chưa reserved|
|I9|UI LIVE/SIMULATION Backend không tự ghi occupancy/passage/ACTIVE/COMPLETED; DEMO local tách riêng|
|I10|Test database/broker/credential tách bản vận hành, không public broker|
|I11|CLOSE chỉ tạo sau ENTERED rồi CLEARED hợp lệ cùng OPEN đã ACK|
|I12|Bằng chứng chưa đủ hoặc mơ hồ: RECOVERY giữ slot/card/plate, không release bằng timeout|

Non-terminal chính xác: CREATED, RESERVED, ENTRY_PENDING, ACTIVE, EXIT_PENDING, RECOVERY. Terminal: COMPLETED, CANCELLED. CREATED/RESERVED là bước transaction nội bộ, không public reserve/cancel API RC2. `full=(occupied==4)`, `available=count(trusted && EMPTY && no non-terminal reservation)`, `capacity_exhausted=(available==0)`; UI phân biệt FULL với hết khả năng cấp chỗ/UNKNOWN.

## R01 — card registration thay secret issuance

Client ADMIN tạo card token mô phỏng bằng CSPRNG32bytes và giữ trong memory cho tới khi biết receipt. POST card chứa request_id,label,card_token. Server chỉ lưu SHA256(token), trả receipt201 {request_id,card_id,label,status}; **không bao giờ trả raw token**. Retry cùng semantic payload trả cùng201/body, khác token/label409 IDEMPOTENCY_CONFLICT. Mất response nhưng client còn intent: retry không tạo thẻ thứ hai. Client mất cả token: không có API recover token; ADMIN tìm card qua audit receipt theo request_id, block card cũ và đăng ký token mới với request_id mới. Không xóa card đang có phiên hoặc release hold. D14 RC1/TOKEN_ALREADY_ISSUED được thay hoàn toàn, không còn exception ngầm với I4.

## Luồng xác nhận

ENTRY: scan → atomic reservation+OPEN intent → OPEN ACK → ENTERED → CLEARED → CLOSE ACK; matching OCCUPIED có thể tới khác thứ tự với CLOSE ACK. Chỉ đủ cả năm evidence mới ACTIVE. EXIT: matching ACTIVE scan → EXIT_PENDING+OPEN intent; đủ OPEN ACK+ENTERED+CLEARED+CLOSE ACK+matching EMPTY mới COMPLETED/release. Thiếu bất kỳ evidence nào sau deadline đều giữ RECOVERY.

Heartbeat/baseline chỉ khôi phục observation/trust, không replay mất transition hoặc tự giải quyết RECOVERY. Không recovery action API trong RC2. Demo recovery được giới hạn rõ trong STATE_MACHINES; không demo “tự phục hồi phiên hoàn chỉnh”.

## Tài liệu nguồn chuẩn RC2

[Database](DATABASE_SCHEMA_V3.md), [API/MQTT/WS](API_MQTT_WS_SPEC.md), [State machines](STATE_MACHINES.md), [Security](SECURITY_AND_FAILURE_RULES.md), [Traceability](REQUIREMENTS_TEST_MATRIX.md), [Decisions](DECISIONS_RESOLVED.md), [Report](PHASE_REPORT.md). [Changelog](RC1_TO_RC2_CHANGELOG.md), [Consistency](CONTRACT_CONSISTENCY_CHECK.md), [Blockers](OPEN_QUESTIONS_AND_BLOCKERS.md), [P02 gate](P02_READINESS_CHECKLIST.md).

SQL/model/OpenAPI/MQTT/example artifacts cùng RC2; schema_version wire vẫn3.0 vì đây là pre-freeze review revision. `contract-rules.json` ghi states/evidence/operation scope; `rbac-rules.json` ghi permission từng API. Nếu có mâu thuẫn, ghi erratum, giữ NEEDS_REVIEW và không freeze. Không sửa source v1, không migration hoặc publish trong P01.
