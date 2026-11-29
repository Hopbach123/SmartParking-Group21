# Kịch bản thao tác SmartParking — QR, RFID, xe vào/ra

## Mở app

- App: http://127.0.0.1:5175/
- API health: http://127.0.0.1:58004/health
- Tài khoản của backend r05: mở file local `%TEMP%/spv3-demo-extension20261117r05/demo-users.secret.json`. Chọn ADMIN để làm toàn bộ demo; không đưa giá trị tài khoản vào báo cáo/chat.
- Dùng chế độ kết nối backend, không chọn DEMO dữ liệu local. Wokwi là nguồn telemetry, không chạy Python producer.

Kịch bản dưới đây là hướng dẫn và kết quả mong đợi, chưa phải bằng chứng E2E đã chạy đạt.

## Hiểu đúng các tín hiệu

| Thành phần | Ý nghĩa | Ai thao tác trong demo |
|---|---|---|
| QR | Nhận yêu cầu cấp thẻ một lần; chưa được mở cổng | Khách nhận, ADMIN liên kết |
| RFID ENTRY/EXIT | Đọc cùng UID đã liên kết với card | Tap cùng Blue Card tại đúng reader |
| ENTRY/EXIT ARRIVAL | Xe đang chờ xác minh tại cổng đó | Gạt switch thủ công |
| ENTRY/EXIT presence | Xe đi qua vùng passage sau OPEN | Gạt switch thủ công |
| ENTRY/EXIT safety | Vùng thanh chắn có vật cản | Trái BLOCKED, phải CLEAR |
| P01–P04 | Có xe tại từng ô | Gạt đúng ô được cấp thủ công |
| Servo | Trạng thái thanh chắn | Firmware nhận lệnh backend |

Switch trái là active: arrival có xe, presence phát hiện xe, safety BLOCKED, slot OCCUPIED. Switch phải là clear/OFF/EMPTY. Arrival và presence là hai switch khác nhau. App không tự gạt sensor và không suy ra xe đã đi qua từ ACK.

## 0. Chuẩn bị

1. Mở một project Wokwi với ba file device/v3 hiện tại; giữ tất cả switch bên phải. Chỉ một simulator dùng esp32-01.
2. Play liên tục, giữ tab hoạt động. Serial cần MQTT ready; UTC valid; snapshot. App phải hiển thị device ONLINE/đã đồng bộ, 4 ô EMPTY, ENTRY/EXIT CLOSED.
3. Nếu UNKNOWN/OFFLINE hoặc cổng đang RECOVERY, dừng kịch bản và xem log. Không force-release, không gửi OPEN/CLOSE bằng MQTTX.
4. Đăng nhập ADMIN. Chuẩn bị biển số giả `51A12345`, nhãn thẻ `DEMO-01`.

## 1. Cấp thẻ — làm một lần

1. Trên app, tìm khối RFID · Xe chờ xác minh, phần QR nhận một lần → quẹt RFID → liên kết thẻ.
2. Nhập nhãn và biển số giả; nhập địa chỉ app khách có thể truy cập; bấm Tạo QR nhận thẻ.
3. Khách quét QR, mở trang Nhận thẻ SmartParking và bấm Xác nhận nhận thẻ trong thời hạn. App ADMIN cần chuyển trạng thái CLAIMED.
4. Giữ cả hai arrival OFF. Chọn RFID ENTRY và bấm Chờ quẹt thẻ.
5. Trong Wokwi, mở đầu đọc rfid_entry, thực hiện Tap Blue Card. Serial cần RFID rfid-entry enrollment armed và EXT rfid-entry RFID_READ; app hiện fingerprint.
6. ADMIN bấm Xác nhận liên kết. Chỉ tiếp tục khi thẻ BOUND/ACTIVE.

**Giới hạn địa chỉ hiện tại:** localhost/127.0.0.1 trên điện thoại là điện thoại, không phải PC. Phiên app hiện bind loopback; nếu dùng điện thoại cần cấu hình frontend LAN/HTTPS test trước. Không chỉ đổi ô URL sang IP LAN rồi coi là đủ. Có thể mở đúng URL claim bằng một tab trình duyệt trên cùng PC để demo claim desktop; đó không phải kiểm thử quét bằng điện thoại. Không chia sẻ URL/QR claim ra public và không tạo card bằng UID nhập tay thay cho lần đọc RFID.

QR chỉ dùng cho enrollment; không phải vé quét mỗi lần vào/ra. Sau bind, cùng UID RFID được dùng tại hai reader.

## 2. Xe đến ENTRY — chờ xác minh

1. Gạt ENTRY_ARRIVAL sang trái. Giữ ENTRY presence và safety bên phải.
2. App cần xuất hiện một lượt WAITING_CREDENTIAL ở ENTRY.
3. Tap cùng Blue Card tại rfid_entry. App cần READY_FOR_REVIEW, đúng biển số/thẻ; không tự mở cổng.
4. ADMIN hoặc OPERATOR kiểm biển số rồi bấm Xác nhận xe vào trong TTL60s. Ghi lại ô thực sự được cấp, ví dụ P02; không mặc định mọi lượt đều P02.
5. Backend tạo session ENTRY_PENDING và OPEN command; ENTRY servo mở. EXIT không chuyển động theo ENTRY.

## 3. Xe qua ENTRY và đỗ đúng ô

1. Sau ENTRY OPEN/ACK, gạt ENTRY presence trái để mô phỏng xe đi vào vùng passage. Gạt ENTRY safety trái để mô phỏng xe dưới thanh chắn.
2. Gạt ENTRY presence phải nhưng giữ safety trái: thanh chắn chưa được đóng.
3. Gạt safety phải: backend mới đủ điều kiện passage CLEARED và yêu cầu CLOSE; chờ ENTRY đóng/ACK.
4. Gạt ENTRY_ARRIVAL phải vì xe đã rời chỗ chờ. Không dùng arrival OFF thay cho passage.
5. Gạt đúng ô được cấp sang trái/OCCUPIED. App cần session ACTIVE, ô có xe và reservation thuộc phiên này. Các ô khác vẫn EMPTY.

Nếu gạt nhầm ô, không coi xe đã đỗ đúng; không sửa trạng thái app thủ công. Nếu hết deadline dẫn tới RECOVERY, dừng và giữ bằng chứng, không bấm lại để che lỗi.

## 4. Xe rời ô trước khi đến EXIT

1. Gạt ô đang đỗ về phải/EMPTY.
2. App cần vẫn giữ session ACTIVE và reservation/card/plate của phiên. Extension hiện LEFT_SLOT_WAITING_EXIT.
3. EMPTY là xe rời chỗ, chưa phải đã rời bãi. Không cấp lại ô đang reservation cho phiên khác chỉ vì sensor EMPTY.

## 5. Xe đến EXIT — xác minh cùng thẻ

1. Gạt EXIT_ARRIVAL trái. Giữ EXIT presence/safety phải.
2. Tap cùng Blue Card tại rfid_exit; không quét lại QR, không dùng thẻ khác.
3. App cần một lượt READY_FOR_REVIEW ở EXIT gắn đúng card/session/biển số. Nhân viên kiểm biển số và bấm Xác nhận xe ra.
4. Backend tạo EXIT_PENDING, kiểm evidence rời ô và phát OPEN cho EXIT; ENTRY độc lập.
5. Sau EXIT OPEN/ACK, gạt EXIT presence trái và safety trái.
6. Gạt presence phải, vẫn giữ safety trái: không được CLOSE. Sau đó gạt safety phải; chờ EXIT CLOSE/ACK.
7. Gạt EXIT_ARRIVAL phải. Session chỉ được COMPLETED khi đủ evidence; reservation/card/plate được giải phóng. Bốn ô EMPTY và hai gate CLOSED, không pending owner/command của lượt này.

## 6. Kiểm reconnect sau lượt hoàn tất

Chỉ thử sau khi hai gate đã đóng, không có xe đang qua. Stop → Play Wokwi là kiểm device restart, không phải chỉ reconnect mạng. Backend phải UNKNOWN/OFFLINE khi mất dữ liệu, sau đó challenge/snapshot mới để đồng bộ lại. Không servo OPEN tự động và không tạo command/session mới. Kiểm reconnect không reboot cần fault mạng riêng và evidence riêng; không gọi hai bài kiểm này tương đương.

## Khi nào dừng

- OFFLINE/UNKNOWN, hết TTL arrival, thiếu fingerprint, sai thẻ/biển số, command timeout hoặc RECOVERY: dừng thao tác và gửi Serial/app state; không bỏ qua guard.
- Giữ evidence từng bước: arrival ID, session ID, assigned slot, command/ACK, sensor state và trạng thái cuối. Không chụp thông tin đăng nhập hoặc URL claim vào báo cáo công khai.
- Chỉ đánh dấu bước thực sự chạy đạt. Hiện mới có bằng chứng Wokwi telemetry được chấp nhận; enrollment/RFID/servo/full ENTRY–EXIT vẫn cần chạy thực tế.
