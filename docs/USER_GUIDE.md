# Vận hành SmartParking

## Khởi động và mở dashboard

Mở repository trên nhánh đang phát triển. PostgreSQL test dùng cổng 55432, thư mục cluster và file owner đã được cấu hình riêng. Chạy lại cluster hiện có bằng `backend/tools/start_pg_v3_test.ps1 -WorkRoot <thư-mục-cluster>`.

Run mới được cấp DB riêng mang tiền tố `spv3_test_wokwi_`. Lệnh launcher nhận đường dẫn file owner, runtime, MQTT và evidence. Xem các tham số bằng lệnh sau từ repository root.

```powershell
& backend/.venv-v3/Scripts/python.exe -B backend/tools/start_wokwi_v3.py --help
```

Để tiếp tục run đã tạo, dùng cùng `--run`, thêm `--resume`, chọn thư mục `--evidence` mới. Launcher kiểm tra cluster, tài khoản runtime, đúng tên DB và migration hiện tại. Mật khẩu ADMIN và OPERATOR được giữ trong cùng file `%TEMP%/spv3-demo-<run>/demo-users.secret.json`. Mỗi run mới có tài khoản riêng. Thao tác resume giữ tài khoản của run đó.

Frontend public-demo dùng cổng 5175. API có thể chọn cổng khác qua biến `SPV3_API_PORT`.

```powershell
$env:SPV3_API_PORT='48104'
node frontend/node_modules/vite/bin/vite.js --config frontend/vite-public-demo.config.js --strictPort
```

Mở http://127.0.0.1:5175/. Kiểm tra `/health` qua cùng địa chỉ để biết frontend đang trỏ đúng backend. Windows có thể dành riêng một số dải cổng. Khi launcher báo lỗi bind, xem `netsh interface ipv4 show excludedportrange protocol=tcp` rồi chọn một cổng cho phép cho cả launcher và proxy.

## Wokwi

Mở `SmartParking-v3.code-workspace`. Thư mục firmware chuẩn là `device/v3`; thư mục PlatformIO là `device/v3-support`. Biên dịch và kiểm tra bộ file bằng các lệnh sau.

```powershell
& backend/.venv-v3/Scripts/python.exe -B device/v3-support/scripts/prepare_wokwi.py build
& backend/.venv-v3/Scripts/python.exe -B device/v3-support/scripts/prepare_wokwi.py check
```

Trong VS Code chọn `Wokwi: Start Simulator`. Giữ một simulator chạy cho `esp32-01`. Firmware kết nối Wi-Fi, đồng bộ UTC, MQTT rồi trả snapshot theo challenge. Chờ dashboard báo thiết bị ONLINE và đồng bộ. Khi kết nối lại, chờ snapshot mới trước thao tác cổng.

Broker public demo hiện dùng `broker.hivemq.com:1883`. Chỉ dùng biển số và dữ liệu mô phỏng trên broker này. MQTTX có thể subscribe `smartparking/group21/v3/#` ở QoS1 để quan sát. Lệnh cổng đi qua backend.

## Ý nghĩa công tắc

| Công tắc | Trái | Phải | Thời điểm dùng |
|---|---|---|---|
| P01–P04 | Có xe ở ô | Ô trống | Sau khi xe tới ô hoặc rời ô thực tế |
| ENTRY ARRIVAL | Có xe chờ vào | Xe rời vùng chờ | Trước TAP thẻ vào |
| EXIT ARRIVAL | Có xe chờ ra | Xe rời vùng chờ | Trước TAP thẻ ra |
| ENTRY/EXIT presence | Xe trong vùng qua cổng | Xe đã qua vùng này | Sau khi servo mở |
| ENTRY/EXIT safety | Vật cản dưới thanh chắn | Vùng đóng an toàn | Khi xe qua và khi đã ra khỏi thanh chắn |

Arrival, passage và cảm biến ô là các bằng chứng riêng. Khi đỗ tại ô được cấp, người demo gạt đúng công tắc ô đó. Việc cấp chỗ trên app giữ quyền sử dụng ô. Nó không tự gạt cảm biến.

## Phục hồi cổng vào đã quá hạn

Chỉ áp dụng khi ENTRY đã có OPEN ACK, phiên RECOVERY từ ENTRY_PENDING và đúng xe đang đỗ trong ô được giữ. Đây là extension đã được chủ dự án duyệt, không phải tự bỏ qua timeout RC2.

Nếu OPEN thiếu ACK, app khóa nhánh phục hồi xe đang đỗ và giải thích bằng chứng còn thiếu. Xe vẫn ngoài cổng không thuộc nhánh này; không bật cảm biến ô để giả xác nhận xe đã vào. **Ghi nhận và giữ phiên** chỉ lưu ghi chú xác minh, vẫn giữ cổng, ô và thẻ; thao tác này không phục hồi hoặc hủy phiên.

1. Đăng nhập ADMIN. Mở **Điều chỉnh ô và phục hồi phiên**, chọn đúng phiên RECOVERY.
2. Kiểm tra trực tiếp đúng xe, biển số và ô. Trong Wokwi, công tắc ô tương ứng phải phản ánh xe thực sự đang đỗ; chờ telemetry fresh/trusted.
3. Kiểm tra vùng thanh chắn. Đưa presence/safety của ENTRY về phải/CLEAR chỉ khi vùng đó thực sự trống. BLOCKED hoặc UNKNOWN đều không đủ điều kiện đóng.
4. Nhập biển số và lý do, đánh dấu hai ô xác nhận đã kiểm xe và thanh chắn.
5. Bấm **Kiểm tra an toàn và đóng ENTRY**. ESP32 đọc lại GPIO, backend mới cho phép một CLOSE riêng. Đợi thông báo đã nhận ACK đóng và phục hồi ACTIVE.

Không bấm lại liên tục. TIMEOUT/AMBIGUOUS vẫn giữ phiên; kết nối lại không tự gửi lại CLOSE. Thẻ, ô và lịch sử cũ được giữ. Khi đã ACTIVE, xe ra theo luồng EXIT bình thường, vẫn cần đúng thẻ/biển số, passage và ACK đóng.

## Phục hồi lượt EXIT bị gián đoạn

Phục hồi EXIT có hai hướng tùy vị trí xe đã được xác minh. Nhánh đưa xe về ACTIVE rồi thực hiện lượt EXIT mới đã kiểm trên Wokwi; nhánh ADMIN xác minh xe đã ra ngoài mới được kiểm bằng fixture PostgreSQL. Xem [phạm vi kiểm thử](../tests/e2e/README.md).

ADMIN mở **Điều chỉnh ô và phục hồi phiên**, chọn phiên RECOVERY từ EXIT_PENDING, nhập đúng biển số và lý do. Trong **Xử lý lượt xe ra bị gián đoạn**, chọn một hướng:

- **Xe còn trong bãi:** kiểm tra xe đã quay về đúng ô đang giữ, sensor OCCUPIED fresh/trusted. Đối chiếu thẻ/xe, kiểm tra vùng đóng EXIT trống, đánh dấu ba xác nhận rồi bấm **Kiểm tra an toàn và xử lý EXIT**. Sau ACK đóng mới, phiên trở lại ACTIVE và giữ cùng thẻ/ô/giờ vào. Khi ra lại: ô EMPTY → ARRIVAL EXIT phải rồi trái → TAP cùng thẻ → đối chiếu biển số → xác nhận xe ra → passage/CLOSE như bình thường. Không tự gửi lại OPEN cũ.
- **Xe đã thực sự ra ngoài:** ADMIN phải kiểm tra trực tiếp đúng xe và thẻ; ô được giữ phải EMPTY fresh/trusted. Đây là xác minh thủ công, không suy xe đã ra từ ô trống. Sau kiểm tra CLEAR và CLOSED ACK mới, backend mới hoàn tất phiên; thẻ luân chuyển vẫn cần được thu hồi qua thao tác hiện hành.

Nếu chưa biết xe ở đâu, giữ phiên để kiểm tra. BLOCKED, UNKNOWN, mất kết nối, mất lease, ACK sai/muộn hoặc thiếu bằng chứng đều không giải phóng phiên. Một yêu cầu phục hồi có hạn; mở lại app không tự gửi lại CLOSE hoặc OPEN. Lượt chờ chưa xác nhận và chưa tạo lệnh có thể hết hạn bình thường: ARRIVAL phải → trái → TAP mới, không cần tạo lại thẻ.

## Đăng ký kho thẻ

1. Đăng nhập ADMIN, chọn **Thẻ & QR** ở menu → **Kho thẻ luân chuyển** → **Đăng ký thẻ từ đầu đọc**.
2. Giữ ARRIVAL của đầu đọc ở phải/OFF. Nhập nhãn và chọn đúng RFID ENTRY hoặc RFID EXIT.
3. Bấm Chờ quẹt thẻ. Đợi app báo đầu đọc đã xác nhận sẵn sàng.
4. Trong Wokwi bấm đúng reader, chọn một thẻ có sẵn và TAP.
5. App hiện mã nhận diện ngắn. Bấm Đăng ký thẻ. Thẻ vào kho ở trạng thái Khả dụng.

Thực hiện tương tự với Green Card để demo xe thứ hai. UID đã đăng ký chỉ dùng lại cho các phiên kế tiếp, không đăng ký lại cùng UID thành thẻ khác.

## Xe vào và đỗ

Khi kiểm thử tự động, chọn sẵn màu thẻ trên reader rồi đóng popup trước khi bật ARRIVAL. Chỉ TAP sau khi app hiện đúng lượt xe chờ. Điều này tránh để thời hạn arrival hết trong lúc chọn thẻ; nếu hết hạn, OFF → ON rồi TAP mới, không dùng lại lượt đọc cũ. Hướng dẫn chạy bộ test ở `tests/e2e/README.md`.

1. Gạt ENTRY ARRIVAL sang trái. App hiện xe chờ ENTRY.
2. TAP một thẻ Khả dụng tại reader ENTRY.
3. Nhân viên nhập biển số đã đối chiếu, bấm Cấp thẻ & cho vào.
4. Chờ servo ENTRY mở và ACK được backend chấp nhận.
5. Gạt ENTRY presence sang trái khi xe bắt đầu đi qua. Có thể gạt safety sang trái để mô phỏng vật cản dưới thanh chắn.
6. Khi xe đã qua, đưa presence và safety sang phải. Backend nhận passage CLEAR, gửi CLOSE và chờ ACK đóng.
7. Đưa ENTRY ARRIVAL về phải. Gạt công tắc đúng ô được cấp sang trái khi xe đã đỗ. Đợi phiên ACTIVE.

Mỗi gate xử lý một lượt chờ. Lượt chờ hoặc lượt TAP đã hết hạn cần đưa ARRIVAL về phải, bật lại rồi TAP lại. Cảnh báo hoặc RECOVERY giữ tài nguyên cho đến khi có đủ bằng chứng.

Sau OPEN ACK, chuỗi presence trái → phải và safety về CLEAR phải hoàn tất trong 30 giây. Thao tác liên tục theo chuyển động xe. Khi còn vật cản, giữ safety BLOCKED; quá hạn sẽ giữ RECOVERY, không ép đóng và không tự trả ô/thẻ. Chỉ gạt ARRIVAL không tạo passage và không làm cổng đóng.

App hiển thị **Qua cổng ngay · còn khoảng N giây** sau khi đọc được OPEN ACK đúng lệnh, gate và phiên. Đây là đếm ngược hướng dẫn; backend vẫn kiểm hạn thực tế. Khi chỉ thử xe qua bình thường, giữ safety bên phải, gạt presence trái khoảng 1–2 giây rồi phải. Không cần bật safety để cổng đóng. Khi thử vật cản, bật safety trái trước khi đưa presence về phải: cổng phải giữ mở; chỉ đưa safety về phải khi vật cản đã rời. Thực hiện tương tự cho ENTRY và EXIT.

Presence không xác minh thẻ và không tự mở cổng. Quyền mở đến từ bước nhân viên xác nhận thẻ/biển số trên app. Nếu app đã báo RECOVERY, tiếp tục gạt không làm lượt cũ trở lại bình thường. Sau khi tải lại trang, nếu chưa có lệnh được đối chiếu thì app thông báo thiếu thời điểm ACK, không dựng lại thời gian giả.

## Xe ra và thu hồi

1. Gạt công tắc ô đang đỗ sang phải khi xe rời ô. Phiên vẫn giữ ô.
2. Gạt EXIT ARRIVAL sang trái, TAP cùng thẻ tại reader EXIT.
3. Đối chiếu biển số và bấm Xác nhận xe ra.
4. Chờ EXIT mở. Gạt EXIT presence trái rồi đưa về phải sau khi xe qua. Giữ safety BLOCKED khi còn vật cản, đưa về phải khi vùng đóng đã trống.
5. Đợi CLOSE được xác nhận và phiên COMPLETED. Đưa EXIT ARRIVAL về phải.
6. Nhận lại thẻ và bấm Xác nhận đã nhận thẻ trong Kho thẻ. Thẻ trở về Khả dụng để cấp cho biển số khác.

ACK mở cổng là một bước trong chuỗi. Phiên hoàn tất sau bằng chứng xe qua, đóng cổng và ô đã trống. Thẻ Chờ thu hồi chỉ được cấp lại sau khi nhân viên nhận lại thẻ.

## Ngoại lệ

- Xe đã qua ENTRY nhưng không đỗ có thể đến EXIT, TAP đúng thẻ và xác minh biển số. Backend kiểm chuỗi qua ENTRY và ô vẫn trống trước khi cho ra.
- Xe đỗ sai ô hoặc đổi ô cần nhân viên kiểm tra ô cũ trống, ô mới có xe và chưa bị giữ. Mở Điều chỉnh ô và phục hồi phiên, nhập biển số, ô đích và lý do.
- Xe mất thẻ cần ADMIN chọn đúng phiên tại lượt chờ EXIT, đối chiếu phương tiện, nhập lý do rồi xác nhận. Thẻ bị khóa và chuỗi passage/safety vẫn phải hoàn tất.
- Mất ACK, mất kết nối hoặc thiếu bằng chứng đưa phiên vào RECOVERY. ADMIN có thể ghi nhận Giữ phiên. Chỉ dùng Xác nhận xe vẫn đỗ khi phiên trước đó ACTIVE và ô đang có quan sát OCCUPIED đáng tin.
- Nếu gate đang UNKNOWN hoặc còn chủ phiên RECOVERY, kiểm tra lịch sử lệnh và Serial trước. Tạo QR hoặc quẹt một thẻ khác không giải phóng gate.
- Thẻ cá nhân QR được giữ ở phần riêng. QR đã BOUND dùng cùng thẻ và biển số đã liên kết. Kho thẻ luân chuyển dùng biển số theo từng phiên.

## Phân quyền

ADMIN đăng ký, khóa, báo mất thẻ và xử lý phục hồi. OPERATOR xác nhận xe vào/ra, thu hồi và điều chỉnh vị trí được cho phép. Các nút chỉ được mở khi app có trạng thái đồng bộ từ backend. Mất WebSocket khóa xác nhận đến khi nhận snapshot mới.

Mở Thông tin dự án để xem tình trạng kết nối và phân quyền. ADMIN xem thêm tài khoản đã cấp, thiết bị có sẵn và audit gần nhất. Đây là màn hình chỉ đọc, không tạo hoặc chỉnh tài khoản và thiết bị.

Nếu resync xảy ra trong lúc đang chờ tại cổng, đưa ARRIVAL phải/OFF rồi trái/ON để tạo lượt mới và quẹt lại. Không dùng lần quẹt cũ cho context mới. Firmware gửi lần lượt qua FIFO giới hạn, chờ PUBACK để điều tiết mạng; Serial QUEUED chưa phải backend đã chấp nhận. Kiểm tra ONLINE và dữ liệu trên app trước khi thao tác.

## Kịch bản thuyết trình toàn bộ demo

Luồng trình bày chính khoảng 8–10 phút: giới thiệu hệ thống, hai xe vào, một xe rời ô và ra trước, thu hồi/tái sử dụng thẻ, rồi xe thứ hai ra. Các thử nghiệm mất mạng và ngoại lệ thực hiện sau khi hoàn tất luồng chính.

### Những điểm đã cải tiến

| Phần | Cơ chế hiện hành | Ý nghĩa khi demo |
|---|---|---|
| Cấp thẻ | Kho RFID luân chuyển, biển số theo từng phiên | Không cần tạo QR và liên kết lại thẻ ở mỗi lượt gửi xe |
| Xe chờ | ARRIVAL và reader riêng ở ENTRY/EXIT | Quẹt đúng đầu đọc, gắn với đúng lượt chờ |
| Xác minh | Nhân viên đối chiếu biển số, backend kiểm trạng thái thẻ/phiên | Thẻ đang sử dụng không tạo thêm phiên thứ hai |
| Cấp ô | Backend giữ một ô đủ điều kiện trong transaction | Không cấp trùng ô, thẻ hoặc biển số đang có phiên |
| Qua cổng | OPEN ACK, presence ENTERED/CLEARED và CLOSE ACK là các bằng chứng riêng | ACK mở cổng chưa được coi là xe đã đi qua |
| Đỗ xe | Sensor đúng ô xác nhận OCCUPIED | Reservation không tự bật sensor hoặc tự tạo trạng thái đã đỗ |
| Rời ô | Ô EMPTY nhưng phiên/reservation vẫn giữ đến khi ra đúng quy trình | Xe khác chưa được cấp lại ô khi xe cũ chưa hoàn tất EXIT |
| Thu hồi | COMPLETED trước, nhân viên nhận lại thẻ sau | Thẻ chỉ khả dụng lại sau khi ghi nhận thu hồi |
| Kết nối | Heartbeat, snapshot/resync và WebSocket | Dữ liệu quá hạn thành UNKNOWN; không tự replay OPEN |
| Khởi động lại | Resume cùng run/DB/tài khoản | Không cần tạo DB mới mỗi lần mở demo |

Phần tự động gồm nhận UID, cập nhật lượt chờ, kiểm điều kiện cấp ô/thẻ, gửi lệnh cổng, đóng cổng khi đủ bằng chứng, cập nhật phiên và dashboard. Nhân viên vẫn đối chiếu biển số, xác nhận vào/ra và nhận lại thẻ. Trong Wokwi, người demo gạt công tắc để biểu diễn xe/vật cản; không có xe mô phỏng tự chạy hoặc OCR.

### Chuẩn bị và giới thiệu

1. Mở dashboard và chọn **Kết nối hệ thống**, không chọn DEMO cục bộ nếu trình bày dữ liệu Wokwi thật.
2. Dùng đúng tài khoản của run đang phục vụ dashboard. Run được ghi trong `artifacts/runtime/ACTIVE_RUN.json`. Không dùng mật khẩu của một run khác.
3. Mở `device/v3-support/wokwi.toml`, chạy Wokwi. Chỉ giữ một simulator cho thiết bị này.
4. Đưa cả 10 công tắc sang phải: bốn slot EMPTY, hai ARRIVAL OFF, hai presence CLEAR, hai safety CLEAR. Chờ thiết bị ONLINE, đồng bộ, hai gate CLOSED và không giữ phiên.
5. Dùng run và file tài khoản được ghi trong `artifacts/runtime/ACTIVE_RUN.json`. Nếu Blue và Green đã có trong kho, kiểm tra cả hai hiển thị Khả dụng trước khi bắt đầu; không tạo QR hoặc đăng ký lại hai UID này. OPERATOR có thể thực hiện luồng vào/ra và thu hồi. Không trộn tài khoản của các run.
6. Trình bày: ESP32/Wokwi trao đổi MQTT với FastAPI; PostgreSQL giữ dữ liệu; React nhận cập nhật qua WebSocket. MQTTX chỉ quan sát, không bắt buộc mở để hệ thống hoạt động.

Nếu ô/gate đang UNKNOWN, còn phiên RECOVERY hoặc số lượng tài nguyên không khớp, kiểm tra run và dữ liệu trước. Không xóa phiên để lấy màn hình trống hoặc trộn dữ liệu giữa các run.

### Xe A dùng Blue Card vào và đỗ

Ví dụ biển số `DEMO601`. Giả sử app cấp P01; luôn làm theo ô app thực tế cấp.

| Bước | Thao tác | Kết quả cần nhìn thấy |
|---|---|---|
| 1 | Gạt ENTRY ARRIVAL sang trái | Khu Tiếp nhận và trả xe có lượt chờ ENTRY, Chờ quẹt thẻ |
| 2 | Bấm reader ENTRY trong Wokwi, chọn Blue Card, bấm TAP rồi đóng popup reader bằng dấu X | App nhận thẻ Blue, lượt chờ chuyển Chờ xác nhận |
| 3 | Nhập DEMO601 tại Biển số xe, bấm Cấp thẻ & cho vào | App cấp ô, thẻ Đang sử dụng, phiên ENTRY_PENDING; servo ENTRY mở |
| 4 | Sau OPEN ACK, gạt ENTRY presence trái khi xe qua, rồi phải khi xe đã qua; safety giữ phải/CLEAR nếu không có vật cản | Backend nhận ENTERED rồi CLEARED, tự yêu cầu CLOSE; servo ENTRY đóng |
| 5 | Đưa ENTRY ARRIVAL về phải | Kết thúc vùng xe chờ; bước này không thay thế passage |
| 6 | Gạt P01 sang trái khi xe tới ô | Ô OCCUPIED, phiên ACTIVE/Đang đỗ |

Thực hiện bước qua thanh chắn liên tục trong 30 giây sau OPEN ACK. Có thể nói phần giải thích chi tiết sau khi cổng đã đóng để tránh thao tác demo quá hạn.

Trên **Tổng quan**, sơ đồ hiển thị bốn ô và khung **Tiếp nhận và trả xe** chứa hai cổng ENTRY/EXIT. Tiến trình icon tại mỗi cổng là **Xe đến → Quẹt thẻ → Xác nhận → Qua cổng**. Nhập hoặc nhận diện biển số rồi xác nhận tại chính cổng đó. Sau khi cổng mở, gạt presence trái, giữ khoảng 1–2 giây để biểu diễn xe qua, rồi gạt phải; safety giữ phải nếu không có vật cản. ARRIVAL và bốn công tắc ô đỗ không thay thế presence. Mở **Chi tiết cổng** khi cần hướng dẫn; bấm một ô đỗ để xem telemetry và phiên đang giữ.

### Xe B dùng Green Card vào

Giữ P01 bên trái. Lặp lại đúng chuỗi trên với Green Card và biển số `DEMO602`. Backend chọn ô khả dụng khác, ví dụ P02. Sau khi ENTRY đóng, gạt đúng ô đó sang trái.

Lúc này có hai phiên ACTIVE, Blue và Green đều Đang sử dụng. Mỗi xe có thẻ, biển số và ô riêng. Hai xe vẫn lần lượt qua một gate ENTRY; hệ thống không nhận hai lượt chờ đồng thời tại cùng gate.

### Cho xe A ra trong khi xe B vẫn đỗ

| Bước | Thao tác | Kết quả cần nhìn thấy |
|---|---|---|
| 1 | Gạt P01 sang phải | P01 EMPTY, nhưng DEMO601 vẫn ACTIVE và chỗ vẫn được giữ |
| 2 | Gạt EXIT ARRIVAL sang trái | Có lượt chờ tại EXIT |
| 3 | Bấm reader EXIT, chọn đúng Blue Card, TAP rồi đóng popup reader | App nhận thẻ của phiên DEMO601 |
| 4 | Nhập DEMO601 ở Biển số đã đối chiếu, bấm Xác nhận xe ra | Backend kiểm đúng thẻ, biển số, phiên và evidence rời ô; servo EXIT mở |
| 5 | Sau OPEN ACK, gạt EXIT presence trái rồi phải khi xe qua hết, safety phải/CLEAR | Backend tự gửi CLOSE; EXIT đóng; phiên COMPLETED |
| 6 | Đưa EXIT ARRIVAL về phải | Kết thúc lượt chờ EXIT |
| 7 | Nhận lại Blue Card, bấm Xác nhận đã nhận thẻ trong Kho thẻ | Blue từ Chờ thu hồi về Khả dụng |

DEMO602 và Green vẫn ACTIVE tại P02. Xe A ra không làm kết thúc phiên xe B. Khi COMPLETED, ô A được giải phóng; thẻ A có bước thu hồi riêng trước lần cấp kế tiếp.

Các chỉ số minh họa nếu ô được cấp lần lượt là P01/P02:

| Mốc | Có thể cấp chỗ | Đang có xe theo sensor | Đang giữ chỗ |
|---|---:|---:|---:|
| Ban đầu | 4 | 0 | 0 |
| Xe A ACTIVE | 3 | 1 | 1 |
| Hai xe ACTIVE | 2 | 2 | 2 |
| Xe A rời P01, chưa hoàn tất EXIT | 2 | 1 | 2 |
| Xe A COMPLETED, xe B vẫn đỗ | 3 | 1 | 1 |
| Cả hai xe COMPLETED | 4 | 0 | 0 |

### Tái sử dụng Blue và kết thúc xe B

Sau khi thu hồi Blue, có thể nhận một xe mới với biển số khác, ví dụ `DEMO603`, bằng cùng Blue Card. Không đăng ký lại UID, không tạo QR mới. Phiên cũ vẫn được giữ trong lịch sử. Một thẻ không được dùng cho hai xe chưa kết thúc cùng lúc.

Để kết thúc xe B, gạt đúng ô của DEMO602 sang phải; bật EXIT ARRIVAL; TAP Green tại reader EXIT; nhập DEMO602; xác nhận ra; thực hiện presence/safety; chờ CLOSE và COMPLETED; tắt ARRIVAL rồi thu hồi Green. Kết thúc toàn bộ demo khi các xe mới phát sinh cũng đã ra, hai gate CLOSED, bốn ô EMPTY và các thẻ đã thu hồi.

### Luồng QR cá nhân, trình bày riêng nếu cần

Luồng này dành cho thẻ cá nhân gắn biển số. Nó không phải bước bắt buộc của kho thẻ luân chuyển.

1. ADMIN chọn **Thẻ & QR** → **Thẻ cá nhân và mã QR**. Dùng một thẻ mô phỏng chưa được đăng ký vào kho hoặc liên kết với thẻ khác.
2. Nhập nhãn, biển số và địa chỉ app mà điện thoại thực sự truy cập được, bấm Tạo QR nhận thẻ. Địa chỉ 127.0.0.1 của máy tính không dùng để điện thoại truy cập máy tính.
3. Điện thoại quét QR, bấm Xác nhận nhận thẻ. App hiện CLAIMED; lúc này chưa được mở cổng.
4. Giữ ARRIVAL của đầu đọc ở OFF, chọn reader, bấm Chờ quẹt thẻ. Đợi đầu đọc xác nhận sẵn sàng.
5. TAP thẻ chưa liên kết tại đúng reader. ADMIN kiểm fingerprint, bấm Xác nhận liên kết. Enrollment chuyển BOUND, thẻ ACTIVE.
6. Xe tới cổng vẫn cần ARRIVAL và một lần quẹt thẻ cho đúng lượt chờ. ENTRY/EXIT dùng cùng thẻ và biển số đã liên kết.

Không dùng Blue/Green đã ở kho cho bước bind QR. RFID_ALREADY_BOUND là từ chối UID đã thuộc một thẻ, không phải yêu cầu tạo QR thêm. BOUND chỉ cần một lần cho thẻ cá nhân; các lượt gửi xe sau dùng lại liên kết đó. Điện thoại cần địa chỉ truy cập đang hoạt động; không giả định một URL tunnel cũ còn dùng được.

### Ngoại lệ và mức kiểm chứng

| Kịch bản | Cách trình bày và hành vi đúng | Bằng chứng hiện có |
|---|---|---|
| Vào nhưng không đỗ | Hoàn tất ENTRY, giữ các slot EMPTY, đến EXIT với cùng thẻ/biển số, hoàn tất ra và thu hồi | Đã PASS Wokwi + browser, gồm lượt trên firmware reconnect cuối |
| Rời ô trước EXIT | Sensor EMPTY nhưng phiên và reservation còn giữ | Đã PASS Wokwi |
| Safety BLOCKED | Khi có vật cản sau lúc mở, cổng không tự đóng; chỉ đưa safety CLEAR khi vật cản đã rời | BLOCKED→CLEAR trong hạn đã PASS Wokwi + browser trên firmware reconnect cuối; chưa nghiệm thu mọi fault giữa passage |
| Mất telemetry | Sau khi kết thúc các xe, pause Wokwi; app OFFLINE, slot UNKNOWN, khóa xác nhận. Resume và đợi resync | Đã PASS Wokwi + browser; không thêm OPEN |
| Đỗ sai/đổi ô | Không tự nhận đúng vị trí. Nhân viên kiểm tra ô cũ trống, ô đích có xe và chưa bị giữ; chọn Điều chỉnh ô và phục hồi phiên, nhập biển số, ô mới và lý do | Đã PASS Wokwi + browser trước sửa reconnect cuối; giữ cùng phiên và thẻ |
| Mất thẻ | ADMIN mở Xác minh xe mất thẻ tại lượt chờ EXIT, chọn phiên, đối chiếu biển số, nhập bằng chứng/lý do; thẻ bị khóa, passage/CLOSE vẫn bắt buộc | Có code/UI, đã kiểm fixture; chưa xác minh đầy đủ Wokwi |
| RECOVERY | Giữ tài nguyên để kiểm tra. Ghi nhận và giữ phiên không giải phóng cổng. Xác nhận xe vẫn đỗ chỉ áp dụng cho phiên trước đó ACTIVE và đủ điều kiện hiện hành | Chưa có luồng giải phóng chung cho mọi phiên lỡ dở |

Không kéo dài ca safety trong phần demo chính nếu muốn tiếp tục luồng bình thường. Khi vượt hạn và vào RECOVERY, không dùng dữ liệu giả, đổi công tắc hoặc SQL để ép trả ô/thẻ.

### Phần giải thích ngắn khi bảo vệ

“Nhóm tách lượt xe chờ, xác minh RFID, xe đi qua cổng và xe chiếm ô đỗ thành các bằng chứng riêng. Backend cấp thẻ và ô theo phiên, kiểm tra đúng thẻ/biển số tại EXIT và chỉ hoàn tất khi đủ evidence. Cảm biến EMPTY chưa đồng nghĩa xe đã rời bãi. Thẻ được thu hồi để dùng lại cho xe khác; khi dữ liệu mất tin cậy, hệ thống giữ trạng thái để xác minh.”

Đây là mô phỏng phần mềm với công tắc logic, hai MFRC522 và hai servo trong Wokwi. Biển số có thể nhập thủ công hoặc nhận diện bằng OCR ảnh rồi được nhân viên đối chiếu. Broker public hiện tại phục vụ dữ liệu demo; kết quả không phải nghiệm thu bãi xe phần cứng thật hoặc toàn bộ fault matrix.

## Nhận diện biển số ANPR

Khởi động worker theo README hoặc thêm `--anpr-config C:/SmartParking-ANPR/worker.secret.json --frontend` vào launcher. Các tài khoản ADMIN/OPERATOR hiện có tiếp tục sử dụng; không sinh tài khoản mới khi `--resume` cùng run.

1. Demo hiện tại dùng **ảnh tải lên**, không cần camera: tại **Tổng quan → Nhận diện biển số**, bấm **Chọn ảnh biển số → Đọc biển số**. Bộ nhận diện đọc pixel ảnh và trả chuỗi biển số; không nhập sẵn đáp án cho bộ đọc. Khi chưa có xe chờ, kết quả chỉ là xem thử, chưa gắn với phiên.
2. Wokwi bật ENTRY ARRIVAL rồi TAP thẻ tại reader ENTRY. Tại ENTRY, chọn ảnh cho lượt xe hiện tại và bấm **Đọc biển số**. Hệ thống xóa ảnh/kết quả cũ khi đổi lượt xe.
3. App điền biển số đọc được vào ô xác nhận. Kiểm tra đúng xe/thẻ rồi bấm **Cấp thẻ & cho vào**. Có thể quét trước hoặc sau RFID, miễn cả hai còn hiệu lực cho đúng lượt chờ.
4. Nếu sửa kết quả OCR, nhập lý do hiệu chỉnh. App gửi recognition ID cùng revision, thẻ RFID và biển số đã xác nhận. Đọc sai/timeout/hết hạn thì nhận diện lại hoặc chọn **Nhập thủ công** trong dropdown rồi điền ô xác nhận bên dưới; không tự mở cổng.
5. Sau OPEN ACK, thực hiện presence trái → phải, safety CLEAR; đợi CLOSE ACK rồi bật đúng slot OCCUPIED để đạt ACTIVE như luồng thường.
6. EXIT: đưa slot EMPTY, bật EXIT ARRIVAL, TAP cùng thẻ rồi chọn ảnh có **đúng biển số lúc vào** và bấm **Đọc biển số** tại EXIT. Demo upload cho phép dùng lại cùng file ảnh ENTRY; mỗi lượt vẫn tạo recognition mới, không dùng lại recognition ID cũ. Camera giữ kiểm tra ảnh lặp. Sai biển số hoặc quẹt thẻ không có phiên sẽ hiện popup; hệ thống giữ cổng, không tự sửa biển số cho khớp phiên.
7. Hoàn tất passage/safety/CLOSE để đạt COMPLETED, rồi xác nhận đã thu hồi thẻ. OCR không thay thế bước trả thẻ.

Mỗi ảnh hiện nhãn nguồn: ảnh mô phỏng, ảnh tải lên, camera thực hoặc camera ảo. Tệp cấu hình riêng có thể khai báo `camera_sources.ENTRY` hoặc `EXIT` với `enabled`, `index` (0–9), `kind` (`LIVE_CAMERA`/`VIRTUAL_CAMERA`) và `roi` tùy chọn `[x,y,width,height]`. Chỉ bật sau khi xác định đúng camera được phép sử dụng, rồi khởi động lại worker. Ảnh upload không được gắn nhãn camera.

Dropdown ở đầu khung nhận diện có ba lựa chọn: **Tải ảnh lên** (mặc định), **Nhập thủ công**, **Sinh ảnh mẫu**. Mỗi chế độ chỉ hiện công cụ tương ứng. Khi đổi chế độ hoặc lượt xe, ảnh và kết quả OCR cũ được xóa để tránh dùng nhầm. Trong **Sinh ảnh mẫu**, nhập chuỗi rồi bấm **Tạo ảnh mẫu → Đọc biển số**; nút xúc xắc đổi chuỗi ngẫu nhiên. Kết quả vẫn phải do OCR đọc từ pixel ảnh.

Nút bánh răng ở góc phải gom hiệu chỉnh xoay/lật, bố cục ảnh mẫu một/hai dòng, camera và tải ảnh. Camera chưa cấu hình không ảnh hưởng demo upload. Ảnh tải lên chỉ được phép trong môi trường mô phỏng/test đã bật cấu hình tương ứng; không coi ảnh đó là bằng chứng xe thực sự có mặt tại cổng.

Khi OCR không sẵn sàng, luồng nhập thủ công vẫn dùng được. READY của worker khác ONLINE/synchronized của ESP32. Nếu ESP32 offline, gate UNKNOWN, arrival hết hạn hoặc phiên RECOVERY, không nhận lượt mới để né giữ chỗ; xử lý theo mục phục hồi. Biển số đặc biệt ngoài định dạng OCR hiện hỗ trợ cần đối chiếu thủ công. Ảnh rõ, đã crop biển số cho kết quả ổn định hơn ảnh toàn cảnh.

Kiểm tra nhanh OCR thật, không tác động cổng:

```powershell
& C:/SmartParking-ANPR/venv/Scripts/python.exe -B backend/tools/benchmark_anpr.py --quick --out C:/SmartParking-ANPR/benchmarks/my-smoke-01
```

Mỗi lần chọn thư mục output mới. OCR ảnh, fixture API/SQL và Wokwi E2E là các lớp bằng chứng riêng. Kết quả OCR trên ảnh rõ không chứng minh webcam hoặc hai xe trên Wokwi đã hoàn tất.
