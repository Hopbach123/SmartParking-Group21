# Browser và Wokwi E2E

Các thao tác nghiệp vụ chạy qua giao diện React trong Edge. Bộ ghi MQTT chỉ subscribe; kết nối SQL chỉ đọc. Thao tác thiết bị phải được thực hiện trên Wokwi đang chạy firmware của repository. Không có producer tạo telemetry trong bộ test này.

## Chuẩn bị

- Khởi động đúng một backend bằng launcher hiện hành, một frontend public-demo và Wokwi; giữ DB/evidence cũ.
- `npm install --prefix tests/e2e` cài phiên bản `playwright-core` được khai báo. Edge và bộ mã hóa video của Playwright phải có sẵn. Có thể đặt `SPV3_PLAYWRIGHT_MODULE` đến module đã cài.
- Chạy `observe.py --help` để cấu hình recorder. Recorder kiểm tra DB test và dùng transaction chỉ đọc; file cấu hình chứa secret nằm ngoài Git.
- Xác minh bốn ô EMPTY, hai gate CLOSED, không giữ owner, thẻ Blue/Green AVAILABLE trước khi chạy main. Nếu có phiên dở, giữ DB đó và dùng một run test mới hoặc quy trình recovery hợp lệ.

## Chạy

Từ repository root, chọn đường dẫn output mới cho mỗi lần chạy:

```powershell
& backend/.venv-v3/Scripts/python.exe -B tests/e2e/run_logged.py artifacts/verification/<run>/main node tests/e2e/runner.cjs --run <backend-run> --out artifacts/verification/<run>/main --observer artifacts/verification/<run>/observe --suite main --rounds 3
```

Các suite hiện có: `smoke`, `pool`, `main`, `security`, `qr`, `recovery`, `recovery-resume`, `nopark-safety`, `gate-sensors`, `held-inspect`, `pause-idle`, `wrong-slot`. `recovery` kiểm tra giữ nguyên một phiên ENTRY_PENDING đang RECOVERY; `recovery-resume` cần phiên bị gián đoạn từ ACTIVE và kiểm cả thiếu/đủ sensor evidence. QR claim dùng một browser context riêng, không chứng minh camera điện thoại quét được QR.

`gate-sensors --check-passage-guide` kiểm hai lượt xe: ENTRY presence với safety CLEAR, EXIT có vật cản rồi CLEAR; sau đó đảo vai trò safety giữa hai gate. Bộ test kiểm OPEN ACK thật, UI đếm ngược, giữ mở khi BLOCKED, tự CLOSE khi đủ passage/CLEAR, COMPLETED và thu hồi. `held-inspect` chỉ đọc một gate có owner RECOVERY, kiểm thông báo ở 1440/768/320 px và bảo toàn owner/số command.

`wrong-slot --double-click-entry` kiểm double click rồi đỗ sai ô/đổi ô. Các lựa chọn `--resume-first-entry <checkpoint>` và `--resume-wrong-slot <checkpoint>` chỉ nhận đúng các checkpoint và trạng thái SQL được kiểm trong runner; không ép DB về trạng thái yêu cầu. Đọc log và kiểm tra phiên trước khi dùng. Không tính một vòng có phục hồi checkpoint thành một vòng liên tục không gián đoạn.

`pending-action.json` là yêu cầu thao tác Wokwi. Người chạy hoặc agent desktop phải quan sát cửa sổ thực, thực hiện đúng thao tác rồi mới tạo `acks/<id>.json` với `id`, `status: DELIVERED`, thời điểm và tên driver. DELIVERED chỉ xác nhận đã thao tác; PASS còn phụ thuộc telemetry, SQL và WebSocket thực tế. Không tự ACK khi chưa bấm/gạt trên Wokwi.

`*_SELECT_CARD` yêu cầu chọn màu thẻ rồi đóng popup **không TAP**. Sau đó bộ test bật arrival và yêu cầu `*_RFID` mới TAP. Cách này tránh tiêu hao thời gian chờ arrival khi đang chọn thẻ. Challenge/arrival hết hạn phải tạo lượt đọc mới đúng quy trình.

Sau OPEN ACK, thực hiện presence ON rồi OFF trong giới hạn 30 giây và giữ safety CLEAR. Không chèn thao tác chụp ảnh/đọc log dài vào khoảng này. Công tắc ô chỉ bật sau khi xe tới đúng ô backend cấp.

## Phục hồi cổng vào

`--suite gate-recovery` cần phiên RECOVERY từ ENTRY_PENDING, OPEN gốc CONFIRMED và xe đang đỗ đúng ô. Bộ test thao tác UI ADMIN và Wokwi để kiểm BLOCKED từ chối CLOSE, sau đó CLEAR → CLOSED ACK → ACTIVE giữ thẻ/ô; cuối cùng thử EXIT/thu hồi. Mỗi case có kết quả riêng: hai case phục hồi PASS không làm cả suite PASS nếu bước EXIT thất bại.

`--suite gate-recovery-exit` tiếp tục đúng phiên vừa phục hồi. Nếu bị gián đoạn từ ACTIVE, chỉ resume qua UI khi sensor OCCUPIED fresh/trusted. Departure, ARRIVAL và TAP tiếp tục là thao tác Wokwi thật. Không dùng suite này cho RECOVERY từ EXIT_PENDING hoặc OPEN đã TIMEOUT; giữ DB đó để xử lý theo quy trình tương ứng.

Evidence của bản sửa ngày 06/12 ở `artifacts/verification/20261206-gate-recovery-r01/` và `C:/Users/Admin/Documents/SmartParking-Evidence/20261206-gate-recovery-r02/`. Ổ F thiếu chỗ nên output mới đặt trên C; không ghi đè log FAIL.

## Phục hồi lượt EXIT

`--suite exit-recovery` cần đúng phiên RECOVERY từ EXIT_PENDING đang được giữ. Bộ test đưa xe về đúng ô bằng công tắc Wokwi, kiểm BLOCKED từ chối CLOSE, CLEAR → CLOSED ACK → ACTIVE giữ cùng thẻ/ô/giờ vào, rồi tạo lượt ARRIVAL/RFID/biển số mới để ra, đóng cổng và thu hồi. Suite này kiểm RETRY_EXIT, không kiểm nhánh ADMIN xác minh xe đã ra ngoài COMPLETE_EXIT. Không chạy trên DB trống hoặc ép tạo RECOVERY bằng SQL.

Sau authorize, runner lấy chính `command_id` API trả về, chờ command đó xuất hiện trong snapshot SQL rồi đối chiếu OPEN_ACK/ENTERED đúng ID. Không lấy lệnh lịch sử từ snapshot chưa cập nhật. Lượt `C:/Users/Admin/Documents/SmartParking-Evidence/20261206-exit-recovery-r02/wokwi-exit-r04/` có 3 PASS, exit 0. Các lượt trước giữ nguyên FAIL, gồm lỗi locator và chờ nhầm ACK cũ; không đổi TTL để làm test qua.

## Evidence và giới hạn

ANPR có hai lượt chạy riêng. `node tests/e2e/anpr.cjs --run <backend-run> --out C:/SmartParking-ANPR/evidence/<new-ui-run>` thử ảnh qua OCR thật trên browser ADMIN/OPERATOR, responsive và bàn phím; không tạo telemetry, arrival hay command. Bộ main thêm `--anpr` để dùng ảnh ENTRY/EXIT mới và recognition ID với Wokwi thật. Cần worker READY, bốn ô khả dụng, hai thẻ AVAILABLE và không có phiên giữ chỗ trước khi chạy. Không dùng checkpoint nhập biển thủ công cho main ANPR. Nếu không thao tác được Wokwi, giữ trạng thái BLOCKED, không tự xác nhận `pending-action`.

`backend/tests_v3/test_anpr_runtime.py` kiểm hai thẻ với PostgreSQL và OCR HTTP thật nhưng dùng **device fixture có nhãn**, không publish broker. Test cần `SPV3_ANPR_REAL_CONFIG`, `SPV3_ANPR_FLOW_IMAGES` cùng owner/runtime test fixture; không được gọi kết quả này là Wokwi E2E. Ảnh cần do `anpr_worker.samples` sinh riêng, EXIT có pixel/hash khác ENTRY. Các test API/context không cần Paddle trong venv backend.

`--suite active-exit --session <id>` chỉ tiếp tục đúng một phiên ACTIVE đã tồn tại, qua UI/Wokwi và thu hồi thẻ. Thêm `--anpr` để nhận diện ảnh EXIT mới. Không dùng với RECOVERY. `exit-recovery` bảo toàn các xe ACTIVE khác khi phục hồi một xe, không coi ô của xe khác là khả dụng.

Driver ghi ACK bằng cách ghi tệp tạm rồi rename sang `acks/<id>.json` sau khi thao tác thật hoàn tất. Không ghi trực tiếp vào tên đích đang được runner theo dõi: reader có thể đọc JSON mới ghi một phần. UTF-8 BOM được chấp nhận cho ACK từ PowerShell. Mỗi thao tác đã ở đúng vị trí có thể được xác nhận sau khi quan sát state thực, không gạt ngược chỉ để tạo cạnh giả.

Mỗi suite lưu steps, network metadata, screenshot đã che QR, JUnit, kết quả và video nếu phù hợp. `run_logged.py` lưu command, stdout/stderr và exit code thực; RUNNING/null không phải PASS. Recorder bị khóa file lâu hoặc snapshot quá 3 giây khiến test dừng trước xác nhận OPEN tiếp theo.

Hiện adapter Wokwi là thao tác desktop có giám sát bằng công cụ computer-use; chưa có chương trình standalone tự điều khiển toàn bộ sơ đồ. Chưa hỗ trợ mọi case ID, mọi ngoại lệ và fault injection của master matrix. Không gọi các suite hiện có là toàn bộ nghiệm thu.

Các regression nhỏ cho recorder:

```powershell
& backend/.venv-v3/Scripts/python.exe -B -m pytest tests/e2e/test_observation_io.py -q
node --test tests/e2e/sql-reader.test.cjs
node --check tests/e2e/runner.cjs
```

Không commit secret, raw token hoặc thay đổi source v1, frozen contract và migration cũ để chạy test.
