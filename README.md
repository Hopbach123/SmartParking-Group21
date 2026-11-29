# SmartParking Group 21

Mô hình bãi xe bốn ô trên Wokwi với hai cổng ENTRY và EXIT. ESP32 trao đổi bản tin MQTT với FastAPI. Backend lưu thẻ, trạng thái ô và phiên gửi xe trong PostgreSQL. Dashboard React hiển thị trạng thái qua WebSocket và gửi thao tác qua REST.

## Thiết bị

Firmware, sơ đồ mạch và thư viện nằm trong `device/v3`. Khi chạy trên Wokwi Web, dùng `sketch.ino`, `diagram.json` và `libraries.txt` từ cùng thư mục. Với VS Code, mở `SmartParking-v3.code-workspace` và dùng cấu hình PlatformIO/Wokwi tại `device/v3-support`. Script `device/v3-support/scripts/prepare_wokwi.py` đồng bộ sơ đồ từ bản chuẩn.

## Khởi động

- Cài phụ thuộc Python từ tệp khóa v3 trong `backend/` và chạy `npm ci --prefix frontend`.
- Chuẩn bị PostgreSQL test cô lập và file cấu hình riêng. Dùng `backend/tools/start_wokwi_v3.py --help` để xem tham số khởi động và đường dẫn thông tin xác thực. Mẫu MQTT có trong `backend/.env.v3-mqtt.example` và `backend/.env.v3-public-demo.example`. Broker công cộng chỉ dùng dữ liệu mô phỏng.
- Với API ở cổng 58003, chạy `node frontend/node_modules/vite/bin/vite.js --config frontend/vite-sensors.config.js` rồi mở `http://127.0.0.1:5174`.
- Với API ở cổng 58004, dùng `frontend/vite-public-demo.config.js` và mở `http://127.0.0.1:5175`.

Giữ mật khẩu, khóa và file cấu hình cá nhân ngoài source. Dashboard có chế độ DEMO cục bộ để xem giao diện.
