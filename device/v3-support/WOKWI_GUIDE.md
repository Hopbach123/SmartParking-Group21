# Approved public demo update (13/11/2026)

The current sketch uses broker.hivemq.com:1883, anonymous, SP_PUBLIC_DEMO=1 and SP_MQTT_TLS=0 by explicit owner decision. Only simulated test data; no authenticated producer/ACL guarantee. Wokwi Public Gateway can reach this Internet broker; no Private Gateway is used. Upload the three device/v3 files. Use UI http://127.0.0.1:5175/ and backend port58004 for the current run. Credentials: private TEMP demo-users file, not the MQTT user fields.

MQTTX: mqtt://broker.hivemq.com:1883, TLS off, username/password empty, unique observer client ID, subscribe smartparking/group21/v3/# at QoS1. Do not publish operational OPEN/CLOSE. Leave v1 subscriptions separate. Backend sends commands; real Wokwi sensor actions provide evidence. Shared public topics are observable/writable by others; this is a declared demo limitation.

Private TLS instructions below remain for a separately provisioned private deployment, not prerequisites for this public demo.

# Wokwi web v3 - remote private MQTT

Only upload sketch.ino, diagram.json and libraries.txt from device/v3. MQTT config and CA PEM are embedded at the top of sketch.ino; do not upload private credentials into a public project.

## Broker setup

The old broker.hivemq.com is public/shared; not suitable for authoritative v3 device traffic. Use a private provider endpoint with TLS, certificate hostname validation and separate users/ACL. No production exposure, local broker tunnel or Private Gateway is part of this run path. Do not reuse v1 topic/payload.

Backend account ACL:
- Read smartparking/group21/v3/devices/esp32-01/heartbeat, status, snapshot and slots/+/state.
- Read smartparking/group21/v3/gates/+/ack and passage.
- Write smartparking/group21/v3/devices/esp32-01/resync_request and gates/+/command.

Device account: opposite permissions. Observer MQTTX account: read-only smartparking/group21/v3/#, deny publish. Deny access to other namespaces. Configure permissions in provider console and verify before E2E; the code cannot infer ACL correctness from a CONNACK.

Backend: use MQTT_* variables in a private env file with start_wokwi_v3.py --mqtt-env <file>. See README_V3.md for full test-cluster command. No Docker broker provision or Python producer in this launcher.

ESP32: set SP_MQTT_HOST, SP_MQTT_PORT (usually 8883), SP_MQTT_USER, SP_MQTT_PASSWORD and SP_MQTT_CA_PEM to provider values. Keep TLS enabled and root CA from provider. Never use an unverified certificate downloaded from an untrusted connection. Wokwi uses Wokwi-GUEST and public Internet access. SNTP UTC is required before TLS; no command-derived clock. Defaults intentionally do not connect until configured.

## GPIO and logic switches

P01/P02/P03/P04: GPIO13/14/27/26. ENTRY presence/safety:32/33. EXIT presence/safety:21/22. ENTRY servo:18; EXIT servo:19. Switch middle pin2 connects GPIO, pin1 GND, pin3 3V3. Left=LOW/occupied/detected/blocked; right=HIGH/empty/clear. All start right. Servo V+5V and common GND for simulation only. These are digital logic switches, not ultrasonic sensors.

## Demo steps

1. Start private broker account/ACL, test PostgreSQL and remote Wokwi backend using a fresh Run ID. Start React with frontend/vite-sensors.config.js and open port 5174. Do not run Python producer.
2. Press Play in Wokwi. Serial must show UTC valid and MQTT ready, then snapshot. Wait for backend authoritative ONLINE/four EMPTY slots/two CLOSED gates.
3. ADMIN login, register card and preserve token. Set ENTRY presence left; submit entry scan with plate/card. ENTRY servo opens independently; OPEN_ACK does not itself create passage.
4. Set ENTRY safety left then presence right: close must remain blocked. Set safety right: actual CLEARED event allows backend CLOSE. After clear, set the assigned parking slot left; wait ACTIVE with complete evidence.
5. Set EXIT presence left, submit exit with same plate/card. Verify EXIT servo opens. Use safety blocked/clear then presence clear appropriately; after CLEARED set the occupied slot right. Wait COMPLETED, four EMPTY slots and gates CLOSED/released.
6. Stop telemetry to check UNKNOWN after 30s, then reconnect/resync. Never accept auto OPEN replay. Failed deadlines hold RECOVERY; no force-release. Use a fresh isolated run to redo a failed demo.

## MQTTX

Use same remote hostname/port, TLS enabled, CA/hostname validation, observer credentials, a unique client ID spv3-mqttx-<local-label>, clean session. Subscribe smartparking/group21/v3/# at QoS1. Observe heartbeat, resync_request, snapshot, slot state, command, ACK and passage. No retained operational messages. Never publish OPEN/CLOSE manually or use v1 direction payload. MQTTX is not a broker, gateway or substitute ESP32 evidence.

## Local support

Build: pio run -d device/v3-support. src/main.cpp includes ../v3/sketch.ino. wokwi.toml and .pio are only local build/VS Code support. sensors.json is only for fallback Python tests and remains in this folder. v1 files and frozen evidence are unchanged.

Runtime remains NOT_VERIFIED until real serial/broker/backend/dashboard evidence is captured. No Python integration PASS substitutes Wokwi PASS. PlatformIO mbedTLS2 build and Wokwi mbedTLS3 compatibility are distinct checks.
