Ngày hoàn tất 07/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Chưa freeze, chưa được phép P02.

# PHASE REPORT — P01 RC2

## Quyết định và phạm vi

Người dùng đã chấp thuận hướng kiến trúc/phạm vi và yêu cầu sửa R01–R08. RC1 chưa được freeze; P02 chưa được phép. RC2 giữ đúng bốn slot, PostgreSQL, hai gate độc lập, React2D, FastAPI/MQTT/WS, plate/card mô phỏng, RBAC/audit/alerts và recovery hold. Không OCR, phần cứng thật hoặc production.

## Tài liệu và source đối chiếu

Đã đọc đủ tám tài liệu RC1, DDL, Pydantic/OpenAPI/MQTT schemas, examples và validator; đối chiếu P00 và prompt P01 đã đọc trước đó. Hash RC1 lưu trong rc1-baseline-hashes.json; kiểm lại 34 file app/tests/device bằng source-hashes.json. Source hiện có vẫn là v1 SQLite/một servo; không coi các module v2 vắng mặt là đã triển khai. RTK.md đã đọc; rtk không có trong PATH, dùng shell trực tiếp và không cài thêm công cụ.

## Thay đổi R01–R08

|Review|Kết quả thiết kế RC2|
|---|---|
|R01|Client tạo token mô phỏng CSPRNG; server đăng ký hash-only, trả receipt201 không token. Same key/payload replay cùng HTTP/body; khác payload409. Có test mất response và concurrent retries. D14 RC1 được thay, chưa tự coi phương án mới đã được duyệt|
|R02|Bảng ENTRY/EXIT và failure matrix bao phủ mất OPEN ACK, passage, sensor trễ, CLOSE ACK, restart/offline. Chưa đủ evidence thì giữ RECOVERY; không release chỉ vì EMPTY hoặc ACK|
|R03|Seq global theo device/boot; no reorder buffer, gap fail-closed; snapshot challenge và watermark rõ. Không có event replay, không hứa dựng lại transition đã mất|
|R04|Canonical plate ASCII xác định; sáu trạng thái non-terminal trong cả ba partial unique indexes. Offline concurrent model kiểm tranh slot/card/plate và RECOVERY hold|
|R05|Operator runbook detect→hold→review→reconnect/resync→verify hold. Chưa resolution API; demo phục hồi chỉ observation/trust, không tự giải quyết phiên mơ hồ|
|R06|Ma trận 20 API/method, role/mode; SIMULATION không dùng LIVE, ADMIN không tự có quyền inject. Legacy gate/WS không mount trong v3 process; app route tests thực tế vẫn chờ triển khai|
|R07|Crash checkpoints C0–C6 phân biệt trước/sau intent commit, publish, ACK nhận và ACK commit. Không replay OPEN; ACK đã commit giữ CONFIRMED, không downgrade khi restart|
|R08|Chọn Python MQTT simulator làm primary dev/test. Wokwi v3 chưa compile/run, v1 PubSubClient/QoS0/buffer512/một servo không đáp ứng v3 nguyên trạng|

## Artifacts

Hoàn thiện 12 tài liệu yêu cầu, đồng bộ SQL/model/OpenAPI/MQTT/examples, thêm rules/RBAC và hai validator suites cùng log/manifest. RC1 giữ nguyên trong new-scope-p01; RC2 lưu riêng tại new-scope-p01-rc2 trên workspace C. Không sửa source ứng dụng, firmware, `.env` hoặc database; không cài dependencies, commit/push hoặc publish MQTT. Không claim đã ghi vào repository ổ F.

## Kết quả thực chạy

**22 schema/fixture tests + 30 RC2 design-model tests = 52 PASS**, cả hai exit0. Exact argv/cwd/exit/elapsed và log ở validation-results.json. Các test bao phủ retry cùng/khác payload, mất response, secret-free receipt, strict schema, canonical plate, concurrency model, gap/snapshot, passage order, evidence thiếu, role/mode, crash và checksum RC1/source.

Concurrency dùng in-memory threading.Lock để kiểm mô hình transaction; crash tests dùng oracle trạng thái, không kill process thật. Không gọi app/main.py, PostgreSQL, broker hoặc Wokwi. Không coi 52 PASS này là app integration/E2E hoặc PostgreSQL row-lock proof. Không chạy lại regression ứng dụng vì source ứng dụng không thay đổi.

|Tiêu chí|Trạng thái|Giới hạn|
|---|---|---|
|R01–R08, 12 tài liệu và machine-readable drafts|PASS offline / NEEDS_REVIEW|Phần thiết kế chờ duyệt|
|RC1 và 34 file source giữ nguyên|PASS hash|Không thay app hoặc firmware|
|PostgreSQL constraints/concurrency/migration|BLOCKED|P00 Docker engine unavailable, PG libraries thiếu; chưa chạy PG trong RC2|
|Auth/legacy route isolation thực tế|BLOCKED|Pure policy/OpenAPI chưa là v3 app runtime|
|Private MQTT/simulator E2E|BLOCKED|Producer chính đã chọn nhưng chưa triển khai/chạy|
|Wokwi hai servo/QoS1/compile|BLOCKED / NOT VERIFIED|Track riêng, không lấy simulator làm bằng chứng servo|
|Full operator session recovery|BLOCKED|Chưa resolution API; chỉ detect/hold/resync|
|Freeze RC2/P02 authorization|NEEDS_REVIEW|Chờ người dùng duyệt tiếp|

## Rủi ro và việc P02 sau duyệt

Seq global có thể gây nhiều conservative resync khi bản tin khác topic đảo thứ tự; không giấu bằng cách bỏ qua gap. Không resolution API nghĩa là bốn hold có thể chiếm hết capacity; không force-complete để demo. Client mất hẳn token thì ADMIN block/re-register có audit, không khôi phục raw token từ server. Một Backend writer, không HA/multi-worker. Cross-table guards và privileges phải kiểm bằng PG thật.

Chỉ sau khi người dùng freeze RC2 và cho phép P02: chuẩn bị PG test isolated/dependencies được duyệt; triển khai models/Alembic/partial unique/transaction/idempotency/outbox persistence; kiểm SQLite copy archive/rollback; chạy PG concurrency và fault injection có log thật. Không tự tiến P03 firmware/P05 auth/P06 UI hoặc E2E toàn bộ.

## Bàn giao và rollback

Không có migration/code ứng dụng mới nên không cần downgrade dữ liệu. RC1 và source v1 giữ nguyên; RC2 có manifest để đối chiếu. **Trạng thái cuối: NEEDS_REVIEW. Không freeze, không P02.**
