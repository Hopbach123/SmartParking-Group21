Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Hướng kiến trúc/phạm vi đã được chấp thuận; RC2 chưa freeze, P02 chưa được phép.

# RC1 → RC2 changelog và errata

RC1 được giữ nguyên, checksum trong rc1-baseline-hashes.json. Không sửa lịch sử phê duyệt. Phạm vi và hướng kiến trúc được chấp thuận; mọi contract detail RC2 vẫn NEEDS_REVIEW.

|Review|Erratum RC1 / thay đổi RC2|Artifacts|
|---|---|---|
|R01 / E01|I4 hứa replay cùng HTTP/body nhưng D14 card-secret retry409. RC2 bỏ server secret issuance: client đăng ký opaque token, server hash-only + receipt201 replay. Không TOKEN_ALREADY_ISSUED nữa|Contract/API/DB/D14/models/OpenAPI/examples/tests|
|R02 / E02|RC1 thiếu bảng riêng ENTRY/EXIT cho các mất evidence. RC2 cófailure matrix, giữhold, terminalACK immutable, deadline rõ|State/Security/rules/tests|
|R03 / E03|RC1 “bufferedseq” dễ hiểu thành tự reorder/replay. RC2 fail-closed không reorderbuffer, snapshot mới chỉ observation, maxobserved trướcaccept vàchallenge policy rõ|API/State/DB/schemas/tests|
|R04 / E04|RC1 predicate NOT INterminal chưa tường minh tậpgiữchỗ. RC2 explicit6nonterminal vàcanonicalASCII; offline concurrency modeltest, PGthậtBLOCKED|SQL/DB/models/rules/matrix/tests|
|R05 / E05|RC1 recoveryhold chưa nêu cáchdemo/nhảphiên. RC2 có operatorrunbook, không resolutionAPI, demo chỉ reconnect+hold; fullrecoveryBLOCKED|State/Security/questions/readiness|
|R06 / E06|RC1 role table nhómchức năng vàsource LIVE dễ lẫnPython. RC2 quyền từngAPI, runtimeLIVE/SIMULATION/DEMO rõ, v3notmountlegacy, sourceSIMULATIONchoPython|API/RBACjson/Security/OpenAPI/models/tests|
|R07 / E07|RC1 nói READY/ATTEMPTEDrunoldTIMEOUT nhưng chưa phânbiệtACK chưa commit/đãcommit. RC2 cócrashmatrix vàfault injectioncheckpoints; CONFIRMEDkhôngdowngrade|DB/State/Security/Changelog/tests|
|R08 / E08|RC1QoS1khôngkhớpPubSubClientQoS0/buffer512. RC2 chọnPython MQTTsimulatorlàmprimarydevtest; Wokwiv3chưa verified,khôngyêucầusửafirmwareP01|Contract/API/decisions/blockers/report|

E01–E08 được xử lý về thiết kế, không phải xác nhận runtime. Nếu validator tìm mâu thuẫn mới, CONTRACT_CONSISTENCY_CHECK phải liệt kê và khôngfreeze. DB constraint triggers và realconcurrency vẫnP02 gate, không được coi snapshot/modeltest làchứngminhPostgres.
