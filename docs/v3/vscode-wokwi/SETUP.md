# VS Code, PlatformIO và Wokwi

Mở [SmartParking-v3.code-workspace](../../../SmartParking-v3.code-workspace). Cấu hình Wokwi nằm trong `device/v3-support`; source chuẩn nằm trong `device/v3`. Script `prepare_wokwi.py` kiểm hash source, BIN và ELF trước mô phỏng.

Xem [USER_GUIDE](../../USER_GUIDE.md) để build, khởi động backend và thực hiện kịch bản. [SYSTEM_DESIGN](../../SYSTEM_DESIGN.md) mô tả GPIO hiện tại.

Wokwi extension cần license hợp lệ trên máy. Chạy một simulator cho `esp32-01`. Backend, PostgreSQL và frontend dùng cấu hình cùng run. Thêm `--resume` khi mở lại run đã tạo, giữ cùng `--run` và chọn thư mục evidence mới. Resume giữ DB và tài khoản. Run mới tạo DB cùng tài khoản test riêng; không dùng để thay thế hoặc xóa dữ liệu cũ.
