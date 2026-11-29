Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Hướng kiến trúc/phạm vi đã được chấp thuận; RC2 chưa freeze, P02 chưa được phép.

# Câu hỏi và blockers RC2

|ID|Nội dung|Loại / owner|Tác động|
|---|---|---|---|
|B01|Docker engine/PG test chưa được xác minh hoạt động; P00 pipe không tồn tại|Môi trường / TV2|BLOCKED migration, locks/concurrency, privileges/rollback thực|
|B02|Thiếu SQLAlchemy/psycopg/Alembic trongvenv theoP00, khôngcài P01|Dependencies / TV2|P02 cầnphê duyệtcài vàpin|
|B03|Privatebrokerendpoint/ACL/TLS vàhostreachabilitychưa có|Môi trường / TV1+TV2|MQTT/E2E BLOCKED, không publicfallback|
|B04|Pythonv3simulatorchưa triển khai/integrationtest; Pahocókhôngđồngnghĩasimulatorready|Implementation / TV1|Primarypath làplan, không runtimePASS|
|B05|Wokwiv1mộtservo/PubSubClientQoS0/buffer512, v3chưa compile/run|Firmware / TV1|Wokwiv3NOT_VERIFIED,khônggọisimsuccesslàservoPASS|
|B06|Chưa córecoveryresolutionAPI|Nghiệpvụ / chủdựán|Chỉdemodetect/hold/resync,khôngfullsessionrecovery|
|B07|Cross-tableguards/SQL thực chưaPGvalidate|DB / TV2|P02 bắt buộctrigger/repository boundarytests|
|B08|Sourcev2từngbáocáokhông cótrongworkingtreeP00/P01|Baseline / chủdựán|Đối chiếubảnkhácnếucótrướctạomodulemới|
|B09|QuyềnghiF từngAccessdenied|Filesystem|RC2bàn giaotrênC,khôngclaimđãghiF|
|B10|P01RC2chưaphê duyệtfreeze/P02|Review / chủdựán|NEEDS_REVIEW,khôngtriểnkhaiP02|

Q01: Chủ dự án có đồng ý thay D14 bằng client-generated mock token + hash-only registration/receipt replay không? Đây phương án RC2 giải quyết mâu thuẫnI4, chưa tự phê duyệt.

Q02: Recovery resolution revision nào sẽ được giao tiếp theo? RC2 không để operator tựchỉnhDB/force state, nên môi trường đầyholds sẽ dừng nhậnENTRY mới. Q03: Ai cung cấp broker riêng và bậtDocker? Không gửi mật khẩu/token/certificate private trongchat. Q04: Có cầnWokwi2 servodemobắt buộc hay chấpnhận Python-onlysoftwareE2E theo kit? PrimaryRC2 là Python, Wokwi vẫn track riêng. Q05: Timeout5/30/60 cóphùhợpsauđo integrationkhông? Hiện làpolicy thiết kế.

Không blocker nào được xóa bằng unit PASS. Không dùng dữ liệu giả để chứng minh production, không tự mở rộng scope hoặc thêm force actions.
