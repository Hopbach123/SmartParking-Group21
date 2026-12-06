# Thiết kế SmartParking

## Kiến trúc hiện hành

```mermaid
flowchart LR
 W[ESP32 trong Wokwi] <--> M[MQTT broker]
 M <--> B[FastAPI và MQTT owner]
 B <--> P[(PostgreSQL)]
 B <-->|REST và WebSocket| R[React dashboard]
 X[MQTTX quan sát] --- M
 R -->|Ảnh hoặc yêu cầu capture| B
 B <-->|HTTP loopback có khóa, ngoài transaction| O[OCR worker CPU / venv riêng]
 O --- I[Model và ảnh ngoài Git]
```

Danh tính thiết bị là `esp32-01`, bốn ô P01–P04, hai gate ENTRY/EXIT. Hai reader `rfid-entry` và `rfid-exit` được khai báo trước. MQTT không tự tạo thiết bị mới. Bộ `device/v3/sketch.ino`, `diagram.json` và `libraries.txt` là source chuẩn. PlatformIO bao gồm cùng sketch và đồng bộ diagram để chạy trên VS Code.

## Thiết bị và GPIO

| Thành phần | Số lượng | GPIO |
|---|---|---|
| ESP32 | 1 | Board hiện có |
| Slot P01, P02, P03, P04 | 4 switch | 13, 14, 27, 26 |
| ARRIVAL ENTRY, EXIT | 2 switch | 34, 35 |
| Presence ENTRY, EXIT | 2 switch | 32, 21 |
| Safety ENTRY, EXIT | 2 switch | 33, 22 |
| Servo ENTRY, EXIT | 2 | 18, 19 |
| MFRC522 ENTRY, EXIT | 2 | CS 16, 17; SCK 25; MOSI 23; MISO 36; reset chung 4 |

Các switch là mô phỏng tín hiệu số. Firmware đọc và debounce giá trị. Presence xác nhận thứ tự ENTERED rồi CLEARED khi safety đã CLEAR. Snapshot mô tả quan sát hiện tại. Nó không phục dựng passage bị mất.

## Kho thẻ và phiên

UID được băm để liên kết định danh thẻ. Biển số của thẻ luân chuyển nằm trong phiên gửi xe. Mỗi thẻ có tối đa một lần cấp chưa thu hồi.

```mermaid
stateDiagram-v2
 AVAILABLE --> IN_USE: Cấp thẻ tại ENTRY
 IN_USE --> RETURN_PENDING: Phiên COMPLETED
 RETURN_PENDING --> AVAILABLE: Nhân viên thu hồi
 AVAILABLE --> BLOCKED: ADMIN khóa
 BLOCKED --> AVAILABLE: ADMIN mở khóa
 AVAILABLE --> LOST: Báo mất
 IN_USE --> LOST: Xác minh ngoại lệ mất thẻ
```

Trạng thái hiển thị kết hợp trạng thái kho, thẻ và assignment. Tài nguyên được giữ từ khi cấp thẻ đến hết phiên. Một ô, thẻ hoặc biển số chỉ có một phiên chưa kết thúc. Thu hồi thẻ tách khỏi hoàn tất phiên.

```mermaid
stateDiagram-v2
 CREATED --> RESERVED
 RESERVED --> ENTRY_PENDING
 ENTRY_PENDING --> ACTIVE: ENTRY và SLOT_OCCUPIED đủ bằng chứng
 ENTRY_PENDING --> EXIT_PENDING: Xác minh đã vào nhưng không đỗ
 ACTIVE --> EXIT_PENDING: Thẻ và biển số đúng tại EXIT
 EXIT_PENDING --> COMPLETED: EXIT và SLOT_EMPTY đủ bằng chứng
 ENTRY_PENDING --> RECOVERY: Mất tin cậy hoặc timeout
 ACTIVE --> RECOVERY: Mất tin cậy
 EXIT_PENDING --> RECOVERY: Mất tin cậy hoặc timeout
 RECOVERY --> ACTIVE: ADMIN xác minh xe vẫn đỗ và đủ điều kiện
 RECOVERY --> COMPLETED: ADMIN xác minh xe đã ra và CLOSED ACK mới
```

Các giai đoạn như đang qua cổng, đã vào nhưng chưa đỗ và đã rời ô được suy từ bằng chứng đã lưu. EMPTY trước EXIT giữ reservation. Cảm biến không nhận dạng biển số hoặc danh tính xe.

## PostgreSQL

Schema `sp_v3` chứa thiết bị, ô, gate, phiên, lệnh, outbox, device events, session evidence, user, authentication, audit và idempotency. Schema `sp_v3_ext` chứa enrollment QR, reader, arrival, RFID binding, departure, kho thẻ và các xác minh ngoại lệ.

Migration 0008 bổ sung `pool_intakes`, `pool_cards`, `pool_assignments`. Migration 0009 bổ sung `exit_verifications`, `slot_moves`, `recovery_reviews` và guard tương ứng. Migration 0010 bổ sung phục hồi cổng ENTRY; 0011 bổ sung hai hướng xử lý phục hồi EXIT. Các migration trước được giữ nguyên. Downgrade kiểm tra dữ liệu nghiệp vụ trước khi loại bỏ phần mở rộng.

Authoritative transactions chạy trên đúng PostgreSQL session giữ advisory lease. Các luồng HTTP, MQTT và watchdog dùng khóa của cùng writer. Runtime đăng nhập trực tiếp bằng `sp_v3_app`, owner chạy migration riêng. Pooled connections không được ủy quyền ghi. Mất session giữ lease rollback transaction trên chính session đó và runtime latch LOST.

Lệnh và evidence đã kết thúc được bảo vệ bằng trigger. Timeout phải cập nhật đầy đủ command state và dispatch state trong cùng một lần flush, trước mọi truy vấn tiếp theo. Thẻ, ô, gate, session và outbox được cập nhật trong transaction của xác nhận arrival. Idempotency kiểm actor, request ID, operation và payload.

## MQTT và khôi phục

Namespace lõi là `smartparking/group21/v3`. Extension reader dùng `ext/qr-rfid/v1/readers/<reader>/events` và `enroll`. QoS1, non-retained, topic/body khớp, exact schema, sequence, boot ID, connection ID, run ID và epoch được kiểm.

Backend chờ SUBACK QoS1 trước khi báo MQTT CONNECTED. Device cần heartbeat và snapshot hợp lệ trước khi quan sát đáng tin. Gap, conflict, offline và quá hạn làm mất trust. Cảm biến hết freshness chuyển UNKNOWN.

Dispatch ghi ATTEMPTED và vào publish bằng quyền writer hiện tại. Network publish chạy sau transaction. Một publish đã vào mạng có thể mơ hồ khi mất quyền hoặc kết nối. Outbox giữ AMBIGUOUS/TIMEOUT, phiên giữ RECOVERY. Backend mới áp recovery trước khi resync; OPEN không tự phát lại.

Firmware kiểm hạn UTC độc lập. Khi đồng hồ Wokwi lệch ngoài cửa sổ lệnh, firmware giữ tối đa một command mỗi gate để xin NTP độc lập, sau đó kiểm lại mọi context và hạn 5 giây. Pending này bị hủy khi mất trust, hết chờ hoặc đổi kết nối. Timestamp của command không đặt đồng hồ.

Outbound firmware dùng FIFO tối đa 12 gói với dữ liệu cảm biến/evidence thật. Một QoS1 publish chờ PUBACK; gói tiếp theo cách tối thiểu 100 ms sau ACK. Queue hoặc PUBACK quá 5 giây làm mất trust, không chờ vô hạn. Resync bỏ các gói còn trong FIFO của context cũ. PUBACK chỉ điều tiết mạng, không phải gate ACK. Cách này giảm burst trên nhiều topic nhưng không biến broker public thành kênh bảo đảm thứ tự tuyệt đối. Backend vẫn giữ nguyên chính sách gap và resync.

Launcher `--keep-running` có thể tạo một tiến trình backend mới sau lỗi. Tiến trình mới dùng lại DB đã provision và áp restart recovery. Đối tượng writer LOST không tự lấy lại lease. `--resume` kiểm đúng run, schema và broker, giữ tài khoản và chọn evidence mới.

## REST, WebSocket và UI

API lõi dưới `/api/v3`; quản lý RFID dưới `/api/v3-ext/qr-rfid/v1`. Các nhóm endpoint gồm auth, parking snapshot, sessions, alerts, audit, cards, challenges, arrival authorize, lost-card exit và session review.

Hai stream WebSocket có ticket một lần, origin được cho phép và thời hạn authentication. React dùng snapshot từ backend, khóa thao tác khi stream chưa đồng bộ và giữ request ID cho lần thử lại cùng payload. Tab chuyển màn hình không tạo MQTT client mới.

DEMO cục bộ thuộc profile giao diện riêng. Launcher Wokwi chỉ dùng dữ liệu thiết bị qua MQTT. Broker public hiện tại không có producer authentication và ACL riêng, nên triển khai này phục vụ mô phỏng đồ án. Thông tin tài khoản app đặt trong file local ngoài Git.
## Phục hồi cổng bằng extension

Extension phục hồi được chủ dự án duyệt riêng, bổ sung ngoài RC2 frozen. ADMIN đối chiếu đúng xe, thẻ, biển số, vị trí và nhập lý do. Backend khóa phiên/gate, kiểm owner và revision; ESP32 phải trả quan sát presence/safety mới theo challenge trước khi backend tạo CLOSE riêng. CLOSE chỉ được xác nhận bằng ACK CLOSED đúng command/context và còn hạn. Không tạo OPEN, không tự replay, không bổ sung passage RC2 giả.

| Phiên cần xử lý | Điều kiện về xe/ô | Sau CLOSED ACK hợp lệ |
|---|---|---|
| ENTRY RECOVERY từ ENTRY_PENDING, đã có OPEN ACK | Xe đang ở đúng ô, OCCUPIED fresh/trusted | ACTIVE, giữ cùng thẻ/ô/giờ vào |
| EXIT RECOVERY, RETRY_EXIT | ADMIN xác minh xe đã quay về đúng ô, OCCUPIED fresh/trusted | ACTIVE; ra lại bằng ARRIVAL/RFID/biển số mới |
| EXIT RECOVERY, COMPLETE_EXIT | ADMIN xác minh trực tiếp xe đã ra ngoài, ô EMPTY fresh/trusted | COMPLETED; thẻ luân chuyển còn bước thu hồi riêng |

API ADMIN là `/api/v3-ext/gate-recovery/v1/requests` cho ENTRY và `/api/v3-ext/gate-recovery/v2/requests` cho EXIT. EXIT yêu cầu `disposition=RETRY_EXIT|COMPLETE_EXIT` cùng các xác nhận thẻ, vị trí xe và vùng thanh chắn. Request có ID, expected revision, biển số và lý do; idempotency không cho đổi quyết định sau khi tạo.

MQTT dùng namespace `smartparking/group21/v3/ext/gate-recovery/v{1|2}/gates/{gate}/{check|close|observation|ack}` với schema `gate-recovery/1` hoặc `gate-recovery/2`. CHECK có hạn 10 giây, CLOSE 5 giây; kiểm challenge, gate/session, run/epoch/boot/connection. Extension không tiêu thụ sequence RC2. Firmware đọc lại GPIO trước chuyển động; vật cản khi đang đóng khiến chuyển động dừng và giữ RECOVERY.

BLOCKED/UNKNOWN, thiếu phản hồi, mất lease, restart, disconnect, ACK sai/mất/muộn hoặc chưa biết xe ở đâu đều giữ tài nguyên để xác minh. Ô EMPTY và PUBACK không chứng minh xe đã ra hoặc cổng đã đóng. Lệnh terminal cũ giữ nguyên trong lịch sử. Quyền ghi tiếp tục nằm trên session PostgreSQL giữ lease; publish sau COMMIT.

## ANPR và ranh giới transaction

Migration bổ sung `0012_anpr` tạo `sp_v3_ext.anpr_recognitions`. Không đổi wire RC2 hoặc migration cũ. REST extension `/api/v3-ext/anpr/v1` chỉ dành cho ADMIN/OPERATOR, bổ sung nhận diện và xác nhận bằng recognition ID; authorize thủ công hiện có vẫn hoạt động.

```mermaid
sequenceDiagram
 participant UI as React
 participant BE as FastAPI owner
 participant PG as PostgreSQL leased session
 participant OCR as OCR worker
 UI->>BE: Ảnh + request ID, hoặc capture theo gate
 BE->>PG: Kiểm tra arrival, chụp context, tạo PROCESSING
 PG-->>BE: COMMIT
 BE->>OCR: Pixel ảnh, không có đáp án hay session nghiệp vụ
 OCR-->>BE: Raw text, normalized plate, score, timing
 BE->>PG: Kiểm tra lại context và lưu kết quả
 PG-->>BE: READY hoặc STALE/FAILED/REJECTED
 BE-->>UI: Recognition ID và nguồn ảnh
 UI->>BE: Nhân viên xác nhận recognition + RFID + revision
 BE->>PG: Recheck context, authorize FSM và consume atomically
 PG-->>BE: COMMIT intent/outbox
 Note over BE,PG: MQTT dispatch tiếp tục cơ chế lease/outbox hiện hành
```

Context do backend lấy từ arrival hiện hành: gate, generation, boot, connection, run và device mode epoch. Thời hạn job tối đa 30 giây, không vượt hạn arrival. PostgreSQL kiểm lại current context tại INSERT, READY và CONSUMED. Kết quả trễ, resync, offline, gate không tin cậy, sai arrival hoặc revision không được dùng để authorize. Một recognition chỉ dùng cho đúng lượt; ảnh đã READY/CONSUMED không được dùng cho arrival khác. Không suy vị trí xe từ ảnh simulator/upload.

Tất cả authoritative DML đi qua chính session giữ writer lease, kể cả bảng ANPR mới. OCR, lưu file ảnh và HTTP chạy ngoài transaction/lock; worker dùng venv riêng, không được cấp DB credential, không publish MQTT. Lease chết thì transaction chết và runtime fail-closed theo cơ chế hiện hành. Không có transaction PostgreSQL/MQTT/OCR phân tán.

Worker khởi tạo model một lần, kiểm checksum và warm-up. Giới hạn ảnh 2 MiB/8 triệu pixel, chỉ PNG/JPEG, hàng đợi hữu hạn, timeout và health. Backend chỉ cho phép URL worker loopback có khóa riêng. Ảnh cùng hash chưa đủ tin cậy nếu context đã thay đổi. Confidence là điểm model, không phải xác suất xe thuộc đúng chủ.

MVP dùng detector mobile và recognizer tiếng Anh của PaddleOCR; không thay ký tự O/0 hay ép OCR khớp session. Fast Path đọc ảnh gốc; Recovery thử hữu hạn 90/180/270 và lật, từ chối nhiều biển hợp lệ khác nhau. `rotation_applied` mô tả phép sửa đã thực hiện; không giả định có orientation classifier. Nguồn `LIVE_CAMERA`/`VIRTUAL_CAMERA` chỉ đến từ adapter camera đã cấu hình ở worker; frontend không được tự khai báo nguồn camera. Camera, deskew, perspective và consensus phải được đánh giá riêng với OCR ảnh mô phỏng.

Ảnh/evidence/model nằm ngoài Git theo `storage_root`. Chỉ lưu provenance, hash, kết quả và audit cần thiết trong DB. Nhân viên sửa kết quả cần lý do; audit giữ cả OCR gốc và giá trị xác nhận. API capture kiểm context trước chụp, sau chụp và trước authorize; camera rớt hoặc OCR lỗi không được tạo quyền mở cổng.

## Kiểm chứng runtime

Bộ `tests/e2e` phân tách browser ghi nghiệp vụ, thao tác Wokwi thực và recorder MQTT/SQL chỉ đọc. DELIVERED của driver desktop không phải bằng chứng PASS; assertion đối chiếu event, command, phiên và stream thật. Recorder retry có giới hạn khi Windows giữ file snapshot; snapshot quá 3 giây bị từ chối trước bước xác nhận tiếp theo. Firmware prewarm NTP từ lượt đọc RFID thực, không đổi wire contract, expiry hay chính sách fail-closed.
