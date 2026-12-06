# Wokwi và SmartParking

Hướng dẫn hiện hành nằm trong [USER_GUIDE](../../docs/USER_GUIDE.md). Danh sách GPIO và cơ chế bảo vệ nằm trong [SYSTEM_DESIGN](../../docs/SYSTEM_DESIGN.md).

Mở `SmartParking-v3.code-workspace` trong VS Code. Build và kiểm tra firmware từ gốc repository.

```powershell
& backend/.venv-v3/Scripts/python.exe -B device/v3-support/scripts/prepare_wokwi.py build
& backend/.venv-v3/Scripts/python.exe -B device/v3-support/scripts/prepare_wokwi.py check
```

Chọn **Wokwi: Start Simulator**. Giữ một simulator cho `esp32-01`. Bộ source chuẩn gồm `sketch.ino`, `diagram.json` và `libraries.txt` trong `device/v3`. PlatformIO dùng cùng sketch.

Sơ đồ đặt `cpuFrequency: "2"` để giảm tải thực thi lệnh của ESP32 mô phỏng trên máy demo. Đây là giới hạn CPU của Wokwi, không phải đổi xung nhịp firmware cho phần cứng. Theo [tài liệu Wokwi](https://docs.wokwi.com/guides/esp32#cpu-frequency-limit), giới hạn này không đổi timing ngoại vi. Nếu simulator vẫn chạy chậm, giữ cổng khóa đến khi telemetry ổn định; không tăng freshness hoặc expiry để che mất kết nối.

Public demo dùng `broker.hivemq.com:1883`, namespace `smartparking/group21/v3`, QoS1, không retained. Firmware và backend phải cùng cấu hình public demo. Chỉ dùng dữ liệu mô phỏng. MQTTX dùng để quan sát; backend tạo lệnh vận hành theo phiên.

Dashboard trên 5175. API có thể dùng 48104 với `SPV3_API_PORT` tương ứng. ADMIN quản lý kho thẻ, OPERATOR điều phối xe. Đọc USER_GUIDE để đặt ARRIVAL, presence, safety và các slot đúng từng bước.

Khi dùng broker riêng, cấu hình TLS cùng CA của nhà cung cấp, tài khoản thiết bị/backend riêng và ACL theo hướng pub/sub. Xác minh certificate hostname. Giữ credential trong file local ngoài Git.

Firmware kiểm expiry UTC. Mô phỏng chạy chậm có thể gây lệch đồng hồ và mất deadline. Giữ Wokwi chạy liên tục, quan sát NTP và chỉ thao tác khi dashboard đồng bộ. Sau OPEN ACK, hoàn tất presence trái → phải và safety CLEAR trong 30 giây, tiếp theo là CLOSE ACK. Khi safety BLOCKED, cổng giữ mở; quá hạn phiên giữ RECOVERY để xác minh.

Các suite kiểm thử và giới hạn hiện hành nằm trong [tests/e2e](../../tests/e2e/README.md).
