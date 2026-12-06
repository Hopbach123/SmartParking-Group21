# SmartParking Group 21

Mô hình bãi xe bốn ô trên Wokwi với hai cổng ENTRY và EXIT. ESP32 trao đổi bản tin MQTT với FastAPI. Backend lưu thẻ, trạng thái ô và phiên gửi xe trong PostgreSQL. Dashboard React hiển thị trạng thái qua WebSocket và gửi thao tác qua REST.

## Thiết bị

Firmware, sơ đồ mạch và thư viện nằm trong `device/v3`. Khi chạy trên Wokwi Web, dùng `sketch.ino`, `diagram.json` và `libraries.txt` từ cùng thư mục. Với VS Code, mở `SmartParking-v3.code-workspace` và dùng cấu hình PlatformIO/Wokwi tại `device/v3-support`. Script `device/v3-support/scripts/prepare_wokwi.py` đồng bộ sơ đồ từ bản chuẩn.

## Khởi động

Hướng dẫn thao tác đầy đủ nằm trong [USER_GUIDE](docs/USER_GUIDE.md). Kiến trúc, GPIO và cơ chế giữ tài nguyên nằm trong [SYSTEM_DESIGN](docs/SYSTEM_DESIGN.md).

- Cài phụ thuộc Python từ tệp khóa v3 trong `backend/` và chạy `npm ci --prefix frontend`.
- Chuẩn bị PostgreSQL test cô lập và file cấu hình riêng. Dùng `backend/tools/start_wokwi_v3.py --help` để xem tham số khởi động và đường dẫn thông tin xác thực. Mẫu MQTT có trong `backend/.env.v3-mqtt.example` và `backend/.env.v3-public-demo.example`. Broker công cộng chỉ dùng dữ liệu mô phỏng.
- Với API ở cổng 58003, chạy `node frontend/node_modules/vite/bin/vite.js --config frontend/vite-sensors.config.js` rồi mở `http://127.0.0.1:5174`.
- Với API ở cổng 58004, dùng `frontend/vite-public-demo.config.js` và mở `http://127.0.0.1:5175`.

Có thể đặt `SPV3_API_PORT=48104` cho Vite và dùng cùng `--api-port 48104` ở launcher khi Windows dành riêng cổng mặc định. Thêm `--resume` và giữ cùng `--run` để mở lại DB cùng tài khoản đã tạo, đồng thời chọn thư mục evidence mới. Migration head hiện tại là `0012_anpr`; DB cũ cần được sao lưu, kiểm tra và nâng cấp riêng trước khi resume. Không tạo DB mới để thay thế một phiên đang xử lý dở.

Giữ mật khẩu, khóa và file cấu hình cá nhân ngoài source. Dashboard có chế độ DEMO cục bộ để xem giao diện.

## Nhận diện biển số

ANPR bổ sung OCR ảnh một dòng/hai dòng bằng PaddleOCR trên CPU. Worker dùng virtualenv riêng, không có quyền PostgreSQL hay MQTT. Nhân viên kiểm tra kết quả rồi mới xác nhận cho xe vào/ra; RFID, passage, safety và ACK vẫn bắt buộc.

```powershell
& backend/.venv-v3/Scripts/python.exe -B backend/tools/setup_anpr.py
& backend/.venv-v3/Scripts/python.exe -B backend/tools/start_anpr.py
```

Môi trường, model, ảnh và evidence mặc định ở `C:/SmartParking-ANPR/`; không cài OCR vào venv backend. Lần đầu worker tải hai model mobile chính thức và kiểm checksum trong `backend/anpr_worker/models.json`. Dependency đã khóa trong `backend/requirements-anpr-lock.txt`.

Nguồn tích hợp: [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR), [tài liệu OCR](https://www.paddleocr.ai/main/en/version3.x/pipeline_usage/OCR.html) và [giấy phép Apache-2.0 của repository](https://github.com/PaddlePaddle/PaddleOCR/blob/main/LICENSE). Model weights lấy từ registry chính thức; không đưa vào Git.

Thêm `--anpr-config C:/SmartParking-ANPR/worker.secret.json --frontend` vào lệnh launcher hiện hành để dùng OCR và mở frontend cùng backend. Có thể dùng worker đang chạy; launcher chỉ dừng các tiến trình con do chính nó khởi động. Nếu worker không sẵn sàng, vẫn dùng nhập biển số thủ công. Xem [workflow ANPR](docs/USER_GUIDE.md#nhận-diện-biển-số-anpr) trước khi demo.

Ảnh simulator/upload chỉ tham gia workflow khi bật `allow_demo_images` trong cấu hình riêng và backend ở `SIMULATION/test`. Chúng không chứng minh có xe thật tại cổng. Camera chỉ được mở khi đã đăng ký nguồn riêng cho từng gate; không mặc định bật webcam.

## Kiểm thử giao diện và Wokwi

Bộ kiểm thử và phạm vi đã kiểm nằm trong [tests/e2e](tests/e2e/README.md). Browser thực hiện thao tác nghiệp vụ, Wokwi cung cấp dữ liệu thiết bị, MQTT/SQL chỉ quan sát. Kết quả fixture được ghi riêng với Wokwi E2E; toàn bộ ngoại lệ/fault chưa được nghiệm thu.
