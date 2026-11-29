# SmartParking — PlatformIO + Wokwi trong VS Code

## Mở và chạy

1. Mở `SmartParking-v3.code-workspace` ở repository root. Workspace đã được mở trong cửa sổ VS Code riêng khi triển khai.
2. Trong folder **ESP32 Wokwi - PlatformIO**, mở `wokwi.toml` để xác định đúng project đang chạy.
3. Chọn **Terminal → Run Task → SmartParking: Build ESP32**. Task chạy prepare, build, kiểm hash source/firmware. Không dùng Upload lên phần cứng.
4. Sau build thành công, chọn **SmartParking: Check simulator readiness** nếu cần xác minh lại artifact.
5. Đóng/Stop Wokwi Web cũ trước khi start simulator mới; chỉ một simulator dùng client ID `spv3-wokwi-esp32-01`.
6. F1 → **Wokwi: Start Simulator**. Nếu hỏi chọn folder, chọn `ESP32 Wokwi - PlatformIO` (`device/v3-support`). Nếu extension không xử lý multi-root, mở riêng folder `device/v3-support` bằng VS Code rồi chạy lại đúng các task trên.
7. Nếu xuất hiện yêu cầu license, thực hiện quy trình **Wokwi: Request a new License** bằng tài khoản của bạn; agent chưa xác minh license và không mua/đăng ký gói thay bạn. Không bypass yêu cầu license.
8. Giữ simulator hiển thị cạnh dashboard http://127.0.0.1:5175/. Đợi NET Wi-Fi YES, UTC VALID, MQTT UP; backend ONLINE và synchronized=true trước vận hành.

Không cần copy firmware sang web nữa. Với thay đổi code, chạy Build ESP32 trước khi start/reload simulator. Simulator vẫn có thể pause khi view không hiển thị; chuyển VS Code không bảo đảm loại bỏ disconnect.

## Source và artifact

- Source chuẩn: `device/v3/sketch.ino`, `diagram.json`, `libraries.txt`.
- `device/v3-support/src/main.cpp` include sketch chuẩn; không tạo firmware nghiệp vụ thứ hai.
- `scripts/prepare_wokwi.py` kiểm sơ đồ 4 slot, 2 RFID, 2 servo, 10 switch và dây RFID, đối chiếu library versions. Sau đó sinh `v3-support/diagram.json` từ bản chuẩn, giữ nguyên toàn bộ layout/connections.
- Không chỉnh trực tiếp diagram sinh ra. Nếu phát hiện local diagram khác bản chuẩn, prepare sao lưu vào `.wokwi-backups/<sha256>.diagram.json` trước khi đồng bộ. Thư mục backup và file sinh được Git ignore.
- PlatformIO dùng espressif32 6.12.0, esp32dev, Arduino, ArduinoJson6.21.5, MFRC5221.4.12.
- `wokwi.toml` dùng `.pio/build/esp32dev/firmware.bin` và `firmware.elf`. Hiện sketch dùng partition mặc định/4MB; không custom filesystem/OTA. Nếu sau này thay partition/flash, phải xét full merged image theo tài liệu Wokwi.
- `.pio/build/esp32dev/wokwi-source-manifest.json` ghi hash inputs và firmware/ELF. Check thất bại khi source/artifact thay đổi sau build; build lại trước khi mô phỏng.

Lệnh tương đương từ repository root:

```powershell
python device/v3-support/scripts/prepare_wokwi.py prepare
python device/v3-support/scripts/prepare_wokwi.py build
python device/v3-support/scripts/prepare_wokwi.py check
```

Python ở đây chỉ là công cụ build/đồng bộ, **không phải telemetry producer**. Nếu task không tìm Python, cài/chọn Python hiện có đúng PATH rồi chạy lại; không tự tạo simulator thay thế.

## MQTT và backend giữ nguyên

ESP32 Wokwi VS Code ↔ broker.hivemq.com:1883 ↔ FastAPI ↔ PostgreSQL ↔ WebSocket ↔ React.

Giữ public demo opt-in, user/password MQTT rỗng, không TLS, dữ liệu giả. Không dùng credential local cũ hoặc gọi là production security PASS. Không đổi endpoint để ép GREEN và không tự expose PostgreSQL/broker local. Wokwi VS Code phải có network gateway hoạt động; nếu lỗi gateway/DNS/license thì ghi log, không coi build là kết nối thành công. MQTTX chỉ quan sát, không publish OPEN/CLOSE.

Kiểm tra BE/FE/PG hiện có trước khi chạy. Không tự tạo DB/run mới khi run đang hoạt động. Tài khoản app phải khớp backend run; xem private file của run đang dùng, không ghi password vào workspace/log.

## Chứng minh ổn định rồi chạy nghiệp vụ

1. Giữ một simulator hiển thị và chạy ít nhất10 phút **theo giờ máy/backend**, không chỉ đồng hồ mô phỏng. Đối chiếu HEARTBEAT/NET với event received_at, device/slot freshness và connection ID. Không sửa timeout30s để giữ ONLINE giả.
2. Nếu disconnect: lưu Serial từ CONNECTED đến ERROR/DISCONNECTED/LOOP, ghi tab có bị ẩn/Stop hay không. Build/extension có sẵn không chứng minh nguyên nhân mạng đã được sửa.
3. Khi ONLINE liên tục và synchronized=true, chạy [kịch bản QR/RFID](../WOKWI_QR_RFID_DEMO_WORKFLOW.md): QR claim → reader challenge → bind → arrival ENTRY → quẹt thẻ/xác nhận biển số → OPEN/passage/safety/CLOSE → đúng slot OCCUPIED → ACTIVE → slot EMPTY giữ reservation → EXIT cùng thẻ → COMPLETED.
4. Safety BLOCKED không được CLOSE; reconnect/restart không tự replay OPEN. Ghi evidence mới từng lần, không ghi đè log cũ. Wokwi VS Code là runtime mới; không lấy kết quả Wokwi Web hoặc Python fixtures để gán PASS.

Tài liệu chính thức: [PlatformIO](https://docs.wokwi.com/vscode/platformio), [wokwi.toml](https://docs.wokwi.com/vscode/project-config), [license/setup](https://docs.wokwi.com/vscode/getting-started).
