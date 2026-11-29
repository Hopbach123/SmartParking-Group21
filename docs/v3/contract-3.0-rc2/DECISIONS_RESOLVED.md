> **Trạng thái hiện hành 07/11/2026: USER_APPROVED/FROZEN. P02_DATABASE được phép; xem APPROVAL_RECORD.md. Phần review bên dưới được giữ làm lịch sử.**

Ngày hoàn tất 07/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Chưa freeze, chưa cho phép P02.

# Quyết định RC2 và trạng thái

Chủ dự án đã chấp thuận hướng kiến trúc/phạm vi; các chi tiết RC2 là DESIGN_RESOLVED / NEEDS_REVIEW, chưa freeze.

|ID|Quyết định RC2|Review|
|---|---|---|
|D01|Đúng4slot/PG/2 gate/React2D/mockplate-card/auth/alerts/recovery|Phạmvi đượcchấp thuận|
|D02|PGDockerlocal/schema sp_v3, giữSQLitecopyarchive|RuntimeBLOCKED|
|D03|REST/api/v3 vàWS/ws/v3/parking, khôngmountlegacytrongv3|R06 NEEDS_REVIEW|
|D04|CanonicalASCIIplate, explicit6nonterminal,unique slot/card/plate giữ RECOVERY|R04 NEEDS_REVIEW|
|D05|Control-rowtransaction/revision, pending+ownerpergate|GiữRC1thiết kế|
|D06|ĐủOPEN_ACK/ENTERED/CLEARED/CLOSE_ACK/SENSOR mớichuyểnphiên|R02 NEEDS_REVIEW|
|D07|OpaqueBearer8h/Argon2id/WSticket30s, từngAPIrole/mode|R06 NEEDS_REVIEW|
|D08|Globaldevicebootseq, no reorderbuffer, freshsnapshotchallenge; noeventreplay|R03 NEEDS_REVIEW|
|D09|FullsnapshotWS, source LIVE/SIMULATIONservercontrolled, DEMOlocalriêng|R06 NEEDS_REVIEW|
|D10|Onceapplicationpublishattempt, C0–C6durability, noautoOPEN|R07 NEEDS_REVIEW|
|D11|ACK5s/heartbeat10s-timeout30s/clear30s/session60s/resync10s|Policychưa đo, NEEDS_REVIEW|
|D12|Recoveryhold/operatorrunbook, noresolutionactionAPI;demo chỉresync+hold|R05 NEEDS_REVIEW|
|D13|Python MQTTsimulatorprimarydevtest, Wokwiv3unverifiedtrackriêng|R08 NEEDS_REVIEW|
|D14|**Thay RC1**: client-generatedmocktoken đăng kýhash-only, receipt201replay; khôngsecret-responseexception|R01 NEEDS_REVIEW|

I4a giữ at-most-one effect cùngkey/hash cho operationidempotent; I4b exactHTTP/body cho replayablebusinessoperations liệtkê ởAPI. Authlogin/logout/ticket khôngbusinessrequest_id nên khônghứareplay; cardregistrationđãthuộccùngreplayablegroup,khôngcònTOKEN_ALREADY_ISSUED. Differentpayload409prioritizationgiữrõ.

Câu hỏi/blockers trong OPEN_QUESTIONS_AND_BLOCKERS, khôngxóa từP00. R08 khôngchoimplementfirmwareP01, khôngbáoPython producerđãhoạtđộngchỉvìPahoinstalled. Khôngtựphê duyệtD14mớihoặcfreeze RC2.
