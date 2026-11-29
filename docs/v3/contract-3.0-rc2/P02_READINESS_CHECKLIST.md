Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Hướng kiến trúc/phạm vi đã được chấp thuận; RC2 chưa freeze, P02 chưa được phép.

# P02 readiness gate — chưa được phép bắt đầu

|Gate|Điều kiện|RC2|
|---|---|---|
|G0|Chủ dự án duyệt freeze RC2 và cho phép P02 bằng tin nhắn rõ|NEEDS_REVIEW / NOT AUTHORIZED|
|G1|R01–R08 được đối chiếu, docs/schema/examples nhất quán, errata reviewed|Xem consistency report; chưa thay review người dùng|
|G2|Baseline repo/path/branch/source v2 ambiguity và quyền ghi xác minh|P01 giữ source cũ; F từng denied, cầnkiểm trướcwrite|
|G3|PostgreSQL dev/testisolated + Docker engine + credentials ngoàiGit|BLOCKED, chưastarttrongP01|
|G4|Cho phép thêmSQLAlchemy/psycopg/Alembic, versionpin vàvenvriêng|BLOCKED, chưainstall|
|G5|SQLitebackupcopy/hash/rowcounts/importarchive vàrollbackplanreviewed|Thiếtkế có, chưathực thi|
|G6|Tests PG thật cho unique/index/FK/transaction/idempotency/crash|BLOCKED, offline model không đủ|
|G7|Privatebroker/simulator kếhoạchphase sau rõ, không publicdefaults|Thiếtkế có, runtimeBLOCKED|
|G8|Recoveryholdlimits đượcchấpnhận, không tựcodeforce endpoint|NEEDS_REVIEW|

Sau khi G0 đạt, P02 chỉ triển khai persistence/models/migrations/testinfra được giao; không tự làm UI2D/firmware/auth/E2E toàn bộ. Bắt đầu bằng test DBtạm, seed4slot/2 gateUNKNOWN, permissions, partialunique explicitnonterminal, controllock/idempotency/outbox durability. Kiểm2requeststranhôcuối, cùngcard/plate, đổiACTIVE→RECOVERY vẫngiữ unique, sameIDdifferent payload vàlostresponsecardreceipt, crashmark-beforepublishvàACK commitboundary. ImportSQLitecopyidempotent,giữDBgốc,rollbacktrêntestDB.

Chứng cứ bắt buộc: exactcommands/exitcodes, PGversion/topology, schema diff, transaction outcomes/rowcounts/correlations, DBrestart vàbackup/rollbacklogs. Nếu chỉSQLite/purePythonmodel thì ghiBLOCKEDPostgres. Không bắt buộctạoứngdụngnetwork trongP02 đểlách cácgateP03–P08. Dừng sau báo cáoP02 đểreview.
