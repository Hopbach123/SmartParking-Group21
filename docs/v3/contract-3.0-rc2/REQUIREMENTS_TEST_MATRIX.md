Ngày 07/11/2026 · Contract 3.0 RC2 · **DESIGN_RESOLVED / NEEDS_REVIEW**, chưa USER_APPROVED/FROZEN. Chỉ thiết kế P01; không chuyển P02.

# Ma trận yêu cầu → contract → kiểm thử

Các mã DB/G/IOT/SEC/UI/AL/E2E gốc được giữ từ kit. PASS của draft không thay cho PostgreSQL, broker, browser hoặc Wokwi. Tất cả runtime tests dưới đây là kế hoạch cho phase sau.

|Requirement|API/DB/MQTT/WS liên quan|Test cases|Trạng thái|
|---|---|---|---|
|FR01|parking_slots/session unique indexes; snapshot/KPI; SlotEvent/DeviceSnapshot|DB01 DB06 IOT01 IOT04 UI01 DRAFT02|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR02|entry/exit scan; cards/parking_sessions/idempotency; CommandPayload/session evidence|SEC01 SEC02 SEC03 SEC07 DB02 DB03|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR03|gate_devices/commands/outbox; command/ack/passage topics; CommandView|G01 G04 G05 G06 DRAFT03|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR04|scan policies; trusted available/session+gate health; no manual bypass|G02 G03 SEC04 IOT01|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR05|PG locks, partial unique slot/card/plate; idempotency actor/op/id|DB01 DB02 DB03 DB06 DB07 E2E02|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR06|devices/device_boots/events; seq/challenge/watermark; heartbeat/LWT/snapshot|IOT01 IOT02 IOT03 IOT04 IOT05 IOT06|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR07|Snapshot + WS parking.snapshot; separate v3/UI2D and DEMO|UI01 UI02 UI03 SEC06 DRAFT02 DRAFT03|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR08|auth users/sessions/tickets/RBAC/rate buckets/audit; private MQTT ACL|SEC04 SEC05 SEC06 SEC07 DB07|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR09|alerts + audit; acknowledge/resolve revision checks|AL01 SEC02 IOT03 G04 G05|NEEDS_REVIEW thiết kế; runtime BLOCKED|
|FR10|private broker/PG/browser/simulator/Wokwi; correlated evidence/logs|E2E01 E2E02 E2E03 E2E04 DB04 DB05|NEEDS_REVIEW thiết kế; runtime BLOCKED|

|Test ID|Phase|Scenario|Layer|Trạng thái P01|
|---|---|---|---|---|
|DB01|P02|Two concurrent ENTRY requests, one free slot|PostgreSQL integration|BLOCKED / NOT_RUN|
|DB02|P02|Repeat same request_id and same payload|PostgreSQL integration|BLOCKED / NOT_RUN|
|DB03|P02|Same request_id, different payload|API integration|BLOCKED / NOT_RUN|
|DB04|P02|Restart between commit and publish|Fault injection|BLOCKED / NOT_RUN|
|DB05|P02|Migrate copied SQLite database|Migration|BLOCKED / NOT_RUN|
|G01|P03|ENTRY and EXIT commands simultaneously|Wokwi/MQTT|BLOCKED / NOT_RUN|
|G02|P03|FULL parking and EXIT request|API/MQTT|BLOCKED / NOT_RUN|
|G03|P03|FULL parking and ENTRY request|API/MQTT|BLOCKED / NOT_RUN|
|G04|P03|Wrong gate_id or late ACK|MQTT integration|BLOCKED / NOT_RUN|
|G05|P03|No passage-clear event|Gate simulation|BLOCKED / NOT_RUN|
|IOT01|P04|Device heartbeat timeout|MQTT integration|BLOCKED / NOT_RUN|
|IOT02|P04|Duplicate/reordered sequence|MQTT integration|BLOCKED / NOT_RUN|
|IOT03|P04|Gap in sequence|MQTT integration|BLOCKED / NOT_RUN|
|IOT04|P04|Reconnect and 4 slot snapshot|MQTT integration|BLOCKED / NOT_RUN|
|SEC01|P05|EXIT matching plate + card|API integration|BLOCKED / NOT_RUN|
|SEC02|P05|EXIT mismatched plate or card|API integration|BLOCKED / NOT_RUN|
|SEC03|P05|Unknown/blocked card|API integration|BLOCKED / NOT_RUN|
|SEC04|P05|Unauthenticated/unauthorized gate API|Security|BLOCKED / NOT_RUN|
|SEC05|P05|Repeated invalid scans|Security|BLOCKED / NOT_RUN|
|UI01|P06|Render P01-P04 2D|Browser E2E|BLOCKED / NOT_RUN|
|UI02|P06|WebSocket reconnect and refresh|Browser E2E|BLOCKED / NOT_RUN|
|UI03|P06|Gate pending vs confirmed|Browser E2E|BLOCKED / NOT_RUN|
|AL01|P07|Offline/mismatch/timeout alert|Integration|BLOCKED / NOT_RUN|
|E2E01|P08|Full entry -> park -> exit flow|Browser+MQTT+PG+Wokwi/simulator|BLOCKED / NOT_RUN|
|E2E02|P08|Two vehicles concurrent when one slot free|Load+DB|BLOCKED / NOT_RUN|
|E2E03|P08|MQTT failure mid-session and restart|Fault injection|BLOCKED / NOT_RUN|
|DRAFT01|P01|Strict request/schema/boolean/time/id tests|Offline Pydantic draft|PASS offline draft only|
|DRAFT02|P01|Exact four slots, two gates and KPI/reservation consistency|Offline Pydantic draft|PASS offline draft only|
|DRAFT03|P01|Topic-slot/gate and WS revision mismatch|Offline fixture validation|PASS offline draft only|
|DRAFT04|P01|OpenAPI references resolve; production source hashes unchanged|Offline static validation|PASS offline draft only|
|DB06|P02|Active plate uniqueness; cross-table CLOSE-parent/clear constraints|Real PostgreSQL|BLOCKED / NOT_RUN|
|DB07|P02|Idempotency denied result commit and audit rollback safety|Real PostgreSQL|BLOCKED / NOT_RUN|
|IOT05|P04|Old boot/connection/run/epoch and stale snapshot challenge rejected|MQTT integration|BLOCKED / NOT_RUN|
|IOT06|P04|LWT without seq; old connection cannot revoke new trust|MQTT integration|BLOCKED / NOT_RUN|
|SEC06|P05|WS ticket one-use/expiry/Origin/role revocation|REST/WS integration|BLOCKED / NOT_RUN|
|SEC07|P05|Card token once-only issuance and safe retry|Security integration|BLOCKED / NOT_RUN|
|G06|P03|Publish ambiguous after crash: no auto replay of READY/ATTEMPTED|Fault injection|BLOCKED / NOT_RUN|
|E2E04|P08|Out-of-order sensor vs CLOSE ACK; sensor cannot replace passage|PG+MQTT+browser|BLOCKED / NOT_RUN|

I1→DRAFT02/UI01; I2/I3→DB01/DB06; I4→DB02/DB03/DB07; I5→G04/IOT05; I6→DB04/G06/E2E03; I7→SEC02; I8→IOT01/G03; I9→UI01/UI02/E2E04; I10→DB05/isolated test setup; I11→G05; I12→E2E03. Chưa thực hiện các case runtime trong P01.

Evidence P01: contract-validation.log, validation-results.json, source-integrity.json. DRAFT01–04 là nhóm assertions của cùng suite offline, không tính thành thêm các test ngoài số unittest thực chạy. E2E phải lưu request/session/command/event/boot/connection/run/epoch/stream/revision, Backend/broker/serial logs, DB queries và video thực; simulator-only phải ghi rõ không Wokwi.


## RC2 review traceability (offline model ≠ runtime)

|Review|API / DB / MQTT / state|Offline evidence|Runtime gate|
|---|---|---|---|
|R01|cards.create receipt replay; token_hash/registration key/idempotency|test_R01_*: same/changed payload, lost response, concurrent retry, no secret receipt|Real PG API transaction + response-loss test P02/P05|
|R02|ENTRY/EXIT evidence aggregation, deadlines, RECOVERY holds|test_R02_*: missing each evidence, sensor/close arrival order, late after recovery|PG+broker failure injection P03/P08|
|R03|Global device/boot seq, fail-closed no buffer, snapshot challenge/watermark|test_R03_*: cross-topic gap, stale/wrong epoch/partial snapshot|MQTT reorder/LWT/reboot integration P04|
|R04|canonical_plate; explicit6 nonterminal indexes slot/card/plate|test_R04_*: concurrent last slot/card/plate and all held states|PostgreSQL partial unique/row locks concurrent P02|
|R05|No resolution API, operator incident runbook, hold after resync|test_R05_no_recovery_action_endpoint|Demo detect/hold/resync only; full session recovery BLOCKED|
|R06|20 API/method permission table; SIMULATION/LIVE; legacy absent in v3|test_R06_*: role/mode denies, OpenAPI permission coverage|Actual v3 route inventory/HTTP/WS negatives P05|
|R07|C0–C6 outbox crash/ACK transaction boundary|test_R07_*: no auto publish, committed ACK preserved|Kill process hooks with real PG/private broker P02/P08|
|R08|Python MQTT simulator primary; Wokwi v3 unverified|test_R08_firmware_not_claimed_verified|Simulator implementation/MQTT E2E and separate Wokwi compile/run|

RC2 offline suite mới không phải production service tests. ReservationModel dùng threading.Lock mô tả serialization, không chứng minh PostgreSQL isolation. SequenceModel/aggregate/restart_model là oracle/policy sketches, không thực thi firmware hoặc queue/network thật. R02 arrival-order aggregation test chỉ đổi thứ tự bộ evidence hợp lệ; passage ACK→ENTERED→CLEARED vẫn có guard riêng trong contract.
