# Thao tác QR, RFID và xe vào/ra

Luồng chính dùng kho thẻ luân chuyển. Xem [hướng dẫn vận hành](../USER_GUIDE.md) và [thiết kế](../SYSTEM_DESIGN.md).

QR cá nhân được giữ trong phần **Thẻ cá nhân và mã QR**. QR nhận một lần cần liên kết với lượt đọc RFID thực tế. Thẻ đã BOUND dùng đúng biển số liên kết. Thẻ luân chuyển đăng ký từ reader, được cấp cho biển số theo từng phiên và thu hồi sau khi phiên hoàn tất.

ARRIVAL tạo lượt chờ, TAP chọn thẻ, nhân viên xác nhận biển số. Presence và safety cung cấp bằng chứng qua cổng. Công tắc P01–P04 phản ánh xe tại ô, không tự bật theo reservation.

Sau OPEN ACK, hoàn tất presence trái → phải và safety CLEAR trong 30 giây. Nếu còn vật cản, giữ safety BLOCKED; quá hạn sẽ giữ RECOVERY. Xe đã qua ENTRY nhưng không đỗ có thể xác minh EXIT với cùng thẻ và biển số khi chuỗi ENTRY đã hoàn tất, ô vẫn trống và dữ liệu còn tin cậy.

Xem [bộ kiểm thử browser và Wokwi](../../tests/e2e/README.md) để kiểm chứng luồng và các giới hạn.
