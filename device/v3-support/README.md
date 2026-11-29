# Local support only

VS Code + PlatformIO + Wokwi: open ../../SmartParking-v3.code-workspace.
Run task SmartParking: Build ESP32, then focus this project's wokwi.toml and
F1 -> Wokwi: Start Simulator. Build synchronizes the canonical ../v3/diagram.json
and records source/firmware hashes. Do not edit the generated local diagram.
See ../../docs/v3/vscode-wokwi/SETUP.md for license/runtime steps and limits.

Wokwi web files: ../v3/sketch.ino, diagram.json, libraries.txt. Remote TLS broker setup, MQTTX and demo steps: [WOKWI_GUIDE.md](WOKWI_GUIDE.md). Build: pio run -d device/v3-support.

Keep src/, platformio.ini, wokwi.toml and .pio for local build; sensors.json for fallback Python tests. No Gateway or Docker broker is required by the current Wokwi launcher.
