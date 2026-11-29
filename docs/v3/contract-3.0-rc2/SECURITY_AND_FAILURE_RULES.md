Ngày 06/11/2026 · Contract 3.0 RC2 · **NEEDS_REVIEW** · Chưa freeze, chưa được phép P02.

# Security/RBAC RC2

## R06 — quyền từng endpoint

Roles khôngkếthừatựđộng: ADMINcóscan vìliệtkêtườngminh,không cóSIMULATIONinject. SIMULATIONrole bịcấm toàn bộtrongLIVEdeployment,ngoại trừGET/healthpublic. AuthloginSIMULATIONusertrongLIVE trả403,khôngissueBearer. OPERATOR/ADMIN cóthểdùngbusinessAPItrongSIMULATIONdeployment nhưngkhônginject; faultpanel cầnSIMULATIONcredentialriêng vàenv=test.

|API|Anonymous|OPERATOR|ADMIN|SIMULATION|
|---|---|---|---|---|
|POST /api/v3/auth/login|Có|Không|Không|Không|
|POST /api/v3/auth/logout|Không|Có|Có|Chỉ SIMULATION mode|
|GET /api/v3/auth/me|Không|Có|Có|Chỉ SIMULATION mode|
|POST /api/v3/auth/ws-ticket|Không|Có|Có|Chỉ SIMULATION mode|
|POST /api/v3/entry/scan|Không|Có|Có|Không|
|POST /api/v3/exit/scan|Không|Có|Có|Không|
|GET /api/v3/parking/snapshot|Không|Có|Có|Chỉ SIMULATION mode|
|GET /api/v3/sessions|Không|Có|Có|Không|
|GET /api/v3/sessions/{session_id}|Không|Có|Có|Không|
|GET /api/v3/gates/{gate_id}/commands/{command_id}|Không|Có|Có|Không|
|GET /api/v3/alerts|Không|Có|Có|Không|
|POST /api/v3/alerts/{alert_id}/acknowledge|Không|Có|Có|Không|
|POST /api/v3/alerts/{alert_id}/resolve|Không|Không|Có|Không|
|POST /api/v3/admin/cards|Không|Không|Có|Không|
|GET /api/v3/admin/cards/{card_id}|Không|Không|Có|Không|
|PATCH /api/v3/admin/cards/{card_id}|Không|Không|Có|Không|
|GET /api/v3/audit|Không|Không|Có|Không|
|POST /api/v3/simulator/events|Không|Không|Không|Chỉ SIMULATION mode + env=test|
|GET /health|Có|Có|Có|Chỉ SIMULATION mode|
|GET /api/v3/ready|Không|Không|Có|Không|

WS/ws/v3/parking dùngcùngquyềnsnapshotvàticket; role/origin/sessionexpiry kiểmtrướchandshakevàtronglifecycle. Policy defaultdenyunknownpath/method. /api/parking/gate,/ws/parking vàroutelegacykhác khôngmounttrongv3process,404mọiRole; khôngreverseproxyfallbackvềlegacy. V1process rollback riêng khôngsharev3broker/DB/devicelease. Testrouteinventory+negativeHTTP/WSappthật làP05gate,chưa đượcchứngminhbằngpurepolicytests.

## LIVE / SIMULATION / DEMO

LIVE làBackendauthority nhậnWokwiIoTtrênprivatebroker (vẫn môphỏng,khônghardwarethật). SIMULATIONlàBackendauthority nhậnPython producertrênprivatebroker,Snapshot.source=SIMULATION. DEMO local UIkhôngBackend/token/broker,khôngfallbacktừLIVEkhioffline. Mode doBEconfigstart,fixednếu muốnđổi phảistop/newlease/resync,khôngacceptmode field from client. RC2primary chạySIMULATION khi đượctriểnkhai sau phase approval.

## Authentication và secret handling

OpaqueBearerrandom32bytesTTL8h,hashSHA256PG,FE memory,refreshloginlại. Argon2idpasswordhash bằnglibraryđượcreview,không tựcrypto. Khôngdefaultadmin/password/JWTsecret. BootstrapADMINlocalCLIinteractive,khôngprintsecret. Logout/userinactive revokengay vàđóngWS. Login lỗi401generic; cardunknown/blocked403CARD_DENIED;EXITsaicặp403CREDENTIAL_MISMATCH.

CardmocktokenRC2 doADMINclientCSPRNG32bytes,serverchỉ hash. Requestbody/Authorization/Sec-WebSocket-Protocolcardtoken/password không đượclog,audit,responseerrors hoặccache. Validationerrorchỉfield/code,không inputvalue. Contractexamples làfixturesynth đượcgắnnhãn,khônglàcredentialthật. Tokenngẫunhiênmôphỏngkhông chứng minhRFID/NFCsecurityngoàiđời. Receipt201replaykhông token. Nếuclientmấttoken:khôngdecrypt/recover; ADMINreviewreceipt/block/re-registerIDmới,không releasephiêncũ.

Ratelimits:login5/60saccount+30/60sIP,scans30/60sactor,invalidcredential10/60sactor→block60s,simulator60events/s,snapshotGET60/minactor. PGatomicbuckets,hashedkeys,429Retry-After. Auth/RBAC/ratelimittrước replay. DB/audit/limiterfail→503mutation,khôngactuate. Auditappend-onlyroleprivileges,detailsallowlistredacted; MVPkhôngpurgeidempotency/evidence. Password/cert/tokens ngoàiGit,envexampleplaceholder.

Broker privateACL perdevice/topic,publishQOS1/no retain,BEchỉcommand/resync,producerchỉassignedsensor/ACK/passage. KhôngsharedclientIDhayhai producerchungidentity. TLSkhôngloopback; DockerloTCPchỉisolate. Khôngpublicfallback. SimulatorHTTPadapterchỉtest+SIMULATIONrole+SIMULATIONmode,qua strictsameingestion,khôngdirectDB. HTTPinjectiontest không chứng minhMQTT wire integration.

## Alert matrix

|Code|Severity|Trigger|Resolve guard|
|---|---|---|---|
|CARD_DENIED|WARNING|Unknown/blocked card|60s khônglặp+ADMINreview|
|CREDENTIAL_MISMATCH|WARNING|EXIT sai cặp/khôngactive|60s khônglặp+review|
|UNAUTHORIZED_ATTEMPT|CRITICAL|RBAC/legacy/injectionbypass attempt|Review,60s khônglặp; không grant|
|DEVICE_OFFLINE|CRITICAL|LWT/brokerlost/timeout|FreshbaselineONLINE|
|SEQUENCE_GAP|WARNING|Gap hoặc continuity bịmất|Freshbaseline/challengeaccepted|
|EVENT_CONFLICT|CRITICAL|SameID/seqkháchash hoặcoldbootreplay|Review+freshbaseline|
|GATE_TIMEOUT|CRITICAL|NoACK/noclear|GateCLOSEDclear+review; không releaseRECOVERY|
|SENSOR_MISMATCH|CRITICAL|Wrongslot/context/occupancywithoutsession|Observationhợp lệ+review|
|RECOVERY_REQUIRED|CRITICAL|SessionRECOVERY|ChưaresolveđượctrongRC2|

Dedupunresolved(code,entity),lặptăngcount/time/revision. OPEN→ACKNOWLEDGED→RESOLVED; acknowledgekhôngđổisession/gate. ResolveADMIN+reason10..500+expectedrevision,conditionactive409. Khôngautoresolve; incidentđãresolvedtáidiễntạorowmới. Khôngmấtdenyauditdorollback:commitdenyresult+audittrướcreturn. AuditDBfailurethìkhôngbusinesssideeffect.

## Recovery / failure

TheoSTATE_MACHINES:lostACK/passage/sensor/closeACK/offline/restart→RECOVERYhold,khôngtimerCLOSE/autoOPEN/resume. SlotEMPTYđãthấy vẫnkhông releasekhi thiếuexitclear/close. LateACK chỉaudit,khôngCONFIRMED. Snapshotrestoresobservationkhôngsessiontransitions. R07terminalACK commitdurabilitybắt buộc; workerlatepublishresultkhôngoverwriteACKED.

Operatorrunbook:stopscanảnhhưởng→readIDs/evidence→ackalert→restoreconnection+resync→verifyhold→ADMINreview/escalate. ChưaresolutionAPI; không force-open/force-complete/force-empty/manualDBupdate. Demorecoverychỉchứngminhhold/resync;nếu cầnscenariohappypathmớithìDB/brokernamespacetestrunmới vàgiữ old evidence,khôngresetđểxóalỗi. Sau4holds cóthểfullcapacitychođếnrevisionđượcreview; giới hạn được giữtrongblockers.
