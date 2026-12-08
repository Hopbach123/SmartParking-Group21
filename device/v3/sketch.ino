// SmartParking RC2, software-only ESP32 Wokwi device. No Python producer here.
#include <Arduino.h>
#include <WiFi.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <mqtt_client.h>
#include <esp_idf_version.h>
#include <esp_arduino_version.h>
#include <esp_sntp.h>
#include <mbedtls/sha256.h>
#include <mbedtls/version.h>
#include <sys/time.h>
#include <time.h>
#include <SPI.h>
#include <MFRC522.h>

// Wokwi web configuration: edit these values in your private test project.
#define SP_WIFI_SSID "Wokwi-GUEST"
#define SP_WIFI_PASSWORD ""
#define SP_MQTT_HOST "broker.hivemq.com"
#define SP_MQTT_PORT 1883
#define SP_MQTT_USER ""
#define SP_MQTT_PASSWORD ""
#define SP_MQTT_TLS 0
#define SP_PUBLIC_DEMO 1 // Public demo approved: simulated data only, no auth/ACL.
// Paste the broker provider root CA PEM here; never a private key.
static const char SP_MQTT_CA_PEM[] = R"PEM(
)PEM";

struct Packet
{
    char topic[160];
    char data[16385];
    int size;
};
void handle(Packet &packet, bool clockRetried = false);
void handleExtension(Packet &packet);
void extensionTick();
void resetExtension();
void handleGateRecovery(Packet &packet, bool clockRetried = false);
void resetGateRecovery();
void recoveryAck(int i, const char *status);

static const char *ROOT = "smartparking/group21/v3", *DEVICE = "esp32-01";
static const char *SLOTS[] = {"P01", "P02", "P03", "P04"}, *GATES[] = {"ENTRY", "EXIT"};
static const int SLOT_PINS[] = {13, 14, 27, 26}, PRESENCE_PINS[] = {32, 21}, SAFETY_PINS[] = {33, 22}, SERVO_PINS[] = {18, 19};
struct Input
{
    int pin, raw = HIGH, value = HIGH;
    uint32_t changed = 0;
    bool known = false;
    void begin(int p,bool pullup=true)
    {
        pin = p;
        pinMode(pin, pullup?INPUT_PULLUP:INPUT);
        raw = digitalRead(pin);
        changed = millis();
    }
    bool poll()
    {
        int next = digitalRead(pin);
        if (next != raw)
        {
            raw = next;
            changed = millis();
            known = false;
        }
        if (millis() - changed < 40)
            return false;
        bool differs = !known || value != raw;
        value = raw;
        known = true;
        return differs;
    }
    bool active() const { return known && value == LOW; }
    bool clear() const { return known && value == HIGH; }
} slots[4], presence[2], safety[2];
struct Gate
{
    String pose = "UNKNOWN", openId, session, slot, clearId, run;
    int epoch = 0, phase = 0;
    bool moving = false, opening = false, attached = false, held = false;
    uint32_t due = 0;
    String pendingId, pendingSession;
} gates[2];
struct RecoveryGate {
    String recovery, challenge, command, session, slot;
    uint32_t checkedAt = 0;
    bool armed = false, moving = false;
    int version = 1;
} recoveryGates[2];
struct SlotCorrelation
{
    String session, command;
} slotCorrelations[2][4];
struct Seen
{
    String id, hash;
} seen[128];
int seenCount = 0;
QueueHandle_t incoming;
esp_mqtt_client_handle_t mqtt = nullptr;
// Serialize outbound QoS1 traffic instead of bursting different topics at once.
// PUBACK is transport flow control only; it never confirms gate actuation.
struct OutgoingPacket { char topic[160], data[1537]; int size; uint32_t queuedAt; };
OutgoingPacket *outgoing = nullptr;
int outgoingHead = 0, outgoingCount = 0, publishInFlight = -1;
uint32_t publishStartedAt = 0, publishNextAt = 0;
QueueHandle_t published;
volatile bool mqttUp = false, networkFault = false;
volatile int subscriptions = 0;
bool announced = false, synced = false, clockTrusted = false, permanentFault = false;
volatile uint32_t utcGeneration = 0;
struct ClockWait
{
    char topic[160], data[1537];
    int size = 0;
    bool waiting = false;
    uint32_t generation = 0, started = 0;
    int64_t issued = 0, expiry = 0, ttlLimit = 5000;
} clockWait[2];

// Recheck the original packet once already-trusted UTC reaches issued_at.
// Waiting for another NTP callback can consume the entire 5-second deadline
// even when the observed skew is only 117 ms. No early execution or TTL reset.
constexpr bool commandUtcWindow(bool trusted,int64_t now,int64_t issued,int64_t expiry,int64_t ttlLimit=5000) {
    return trusted && issued >= 0 && expiry > issued && expiry-issued <= ttlLimit && now >= issued && now < expiry;
}
static_assert(!commandUtcWindow(true,883,1000,6000),"117 ms early must wait");
static_assert(commandUtcWindow(true,1000,1000,6000),"original issued_at starts validity");
static_assert(commandUtcWindow(true,5999,1000,6000),"valid original deadline");
static_assert(!commandUtcWindow(true,6000,1000,6000),"exact deadline is expired");
static_assert(!commandUtcWindow(false,1000,1000,6000),"untrusted UTC cannot authorize");

void utcSynchronized(timeval *value)
{
    utcGeneration++;
    Serial.printf("NTP generation=%lu utc_seconds=%lld uptime_ms=%lu\n",
                  (unsigned long)utcGeneration, (long long)value->tv_sec, (unsigned long)millis());
}
String bootId, connectionId, runId, clientId, lwt;
int modeEpoch = 0;
String lastResync;
uint64_t seq = 0;
uint32_t heartbeatAt = 0, nextAttempt = 0, wifiAttempt = 0;
int failures = 0;
Preferences memory;

String uuid()
{
    uint8_t b[16];
    esp_fill_random(b, sizeof(b));
    b[6] = (b[6] & 15) | 64;
    b[8] = (b[8] & 63) | 128;
    char out[37];
    snprintf(out, sizeof(out), "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x", b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
    return out;
}
bool idValid(const char *s)
{
    if (!s || strlen(s) != 36)
        return false;
    for (int i = 0; i < 36; i++)
    {
        if (i == 8 || i == 13 || i == 18 || i == 23)
        {
            if (s[i] != '-')
                return false;
        }
        else if (!((s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f')))
            return false;
    }
    return true;
}
bool equal(JsonVariantConst v, const String &s) { return v.is<const char *>() && s == v.as<const char *>(); }
String hashOf(const char *s, int n)
{
    unsigned char hash[32];
#if MBEDTLS_VERSION_MAJOR >= 3
    int result = mbedtls_sha256((const unsigned char *)s, n, hash, 0);
#else
    int result = mbedtls_sha256_ret((const unsigned char *)s, n, hash, 0);
#endif
    if (result != 0)
    {
        permanentFault = true;
        return "";
    }
    char out[65];
    for (int i = 0; i < 32; i++)
        snprintf(out + 2 * i, 3, "%02x", hash[i]);
    return out;
}
int slotIndex(const String &id)
{
    for (int i = 0; i < 4; i++)
        if (id == SLOTS[i])
            return i;
    return -1;
}
int gateIndex(const String &id)
{
    for (int i = 0; i < 2; i++)
        if (id == GATES[i])
            return i;
    return -1;
}
int64_t nowMs()
{
    timeval t;
    gettimeofday(&t, nullptr);
    return (int64_t)t.tv_sec * 1000 + t.tv_usec / 1000;
}
int64_t utcMs(const char *s)
{
    if (!s || strlen(s) < 20 || strlen(s) > 27)
        return -1;
    tm t = {};
    char *end = strptime(s, "%Y-%m-%dT%H:%M:%S", &t);
    if (!end)
        return -1;
    int fraction = 0, count = 0;
    if (*end == '.')
    {
        end++;
        while (isdigit(*end))
        {
            if (count < 3)
                fraction = fraction * 10 + (*end - '0');
            count++;
            end++;
        }
        if (count < 1 || count > 6)
            return -1;
        while (count++ < 3)
            fraction *= 10;
    }
    if (strcmp(end, "Z"))
        return -1;
    return (int64_t)mktime(&t) * 1000 + fraction;
}
void envelope(JsonDocument &d, bool scoped = true)
{
    d["schema_version"] = "3.0";
    d["event_id"] = uuid();
    d["device_id"] = DEVICE;
    d["boot_id"] = bootId;
    d["connection_id"] = connectionId;
    d["seq"] = ++seq;
    if (scoped)
    {
        d["run_id"] = runId;
        d["mode_epoch"] = modeEpoch;
    }
}
bool emit(const String &suffix, JsonDocument &d)
{
    if (!mqttUp || networkFault || permanentFault)
        return false;
    String payload;
    serializeJson(d, payload);
    String topic = String(ROOT) + "/" + suffix;
    if (outgoingCount == 12 || payload.length() > 1536 || topic.length() >= 160)
    {
        Serial.println("MQTT outbound capacity exceeded; revoking trust");
        networkFault = true;
        return false;
    }
    OutgoingPacket &packet = outgoing[(outgoingHead + outgoingCount) % 12];
    strcpy(packet.topic, topic.c_str());
    strcpy(packet.data, payload.c_str());
    packet.size = payload.length();
    packet.queuedAt = millis();
    outgoingCount++;
    return true;
}
void serviceOutgoing()
{
    int acknowledged;
    while (xQueueReceive(published, &acknowledged, 0) == pdTRUE)
        if (acknowledged == publishInFlight)
        {
            publishInFlight = -1;
            publishNextAt = millis() + 100;
        }
    // No transport attempt exists while disconnected/backing off. An old
    // message ID must not keep raising timeout faults and consume retry slots.
    if (!mqtt || !mqttUp || networkFault || permanentFault)
        return;
    if (publishInFlight >= 0)
    {
        if (millis() - publishStartedAt >= 5000)
        {
            Serial.println("MQTT PUBACK timeout; revoking trust without replay");
            networkFault = true;
        }
        return;
    }
    if (!outgoingCount || !mqttUp || networkFault || permanentFault ||
        (int32_t)(millis() - publishNextAt) < 0)
        return;
    OutgoingPacket &packet = outgoing[outgoingHead];
    if (millis() - packet.queuedAt >= 5000)
    {
        Serial.println("MQTT outbound event expired; revoking trust");
        networkFault = true;
        return;
    }
    publishStartedAt = millis();
    publishInFlight = esp_mqtt_client_publish(mqtt, packet.topic, packet.data, packet.size, 1, 0);
    if (publishInFlight < 0)
        networkFault = true;
    outgoingHead = (outgoingHead + 1) % 12;
    outgoingCount--;
}
void heartbeat()
{
    DynamicJsonDocument d(1024);
    envelope(d, false);
    d["status"] = "online";
    d["uptime_ms"] = millis();
    bool sent = emit(String("devices/") + DEVICE + "/heartbeat", d);
    Serial.printf("HEARTBEAT seq=%llu local_publish=%s uptime_ms=%lu\n", (unsigned long long)seq,
                  sent ? "QUEUED" : "FAILED", (unsigned long)millis());
    heartbeatAt = millis();
}
void slotEvent(int i, bool correlated)
{
    if (!synced || !slots[i].known)
        return;
    DynamicJsonDocument d(1024);
    envelope(d);
    d["slot_id"] = SLOTS[i];
    d["occupied"] = slots[i].active();
    d["session_id"] = nullptr;
    d["command_id"] = nullptr;
    if (correlated)
    {
        int g = slots[i].active() ? 0 : 1;
        SlotCorrelation &proof = slotCorrelations[g][i];
        if (proof.command.length())
        {
            d["session_id"] = proof.session;
            d["command_id"] = proof.command;
            proof = {};
        }
    }
    emit(String("devices/") + DEVICE + "/slots/" + SLOTS[i] + "/state", d);
}
void ack(int i, const String &command, const String &session, const char *status, const char *error = nullptr)
{
    DynamicJsonDocument d(1024);
    envelope(d);
    d["gate_id"] = GATES[i];
    d["session_id"] = session;
    d["command_id"] = command;
    d["status"] = status;
    if (error)
        d["error_code"] = error;
    else
        d["error_code"] = nullptr;
    emit(String("gates/") + GATES[i] + "/ack", d);
}
void passage(int i, bool entered)
{
    Gate &g = gates[i];
    DynamicJsonDocument d(1024);
    envelope(d);
    d["gate_id"] = GATES[i];
    d["session_id"] = g.session;
    d["command_id"] = g.openId;
    d["status"] = entered ? "ENTERED" : "CLEARED";
    if (!entered)
        g.clearId = d["event_id"].as<String>();
    if (emit(String("gates/") + GATES[i] + "/passage", d) && !entered)
    {
        int slot = slotIndex(g.slot);
        if (slot >= 0)
            slotCorrelations[i][slot] = {g.session, g.openId};
    }
    g.phase = entered ? 1 : 2;
}
void servoWrite(int i, bool open)
{
    uint32_t duty = (uint32_t)((open ? 1500 : 500) * 65535UL / 20000UL);
#if ESP_ARDUINO_VERSION_MAJOR >= 3
    if (!gates[i].attached)
        ledcAttach(SERVO_PINS[i], 50, 16);
    ledcWrite(SERVO_PINS[i], duty);
#else
    if (!gates[i].attached)
    {
        ledcSetup(i, 50, 16);
        ledcAttachPin(SERVO_PINS[i], i);
    }
    ledcWrite(i, duty);
#endif
    gates[i].attached = true;
}
void stopServo(int i)
{
    if (!gates[i].attached)
        return;
#if ESP_ARDUINO_VERSION_MAJOR >= 3
    ledcDetach(SERVO_PINS[i]);
#else
    ledcDetachPin(SERVO_PINS[i]);
#endif
    gates[i].attached = false;
}
void loseTrust()
{
    // Do not send events queued under an obsolete run/epoch/challenge.
    outgoingHead = 0;
    outgoingCount = 0;
    for (auto &pending : clockWait)
        pending.waiting = false;
    resetExtension();
    resetGateRecovery();
    synced = false;
    announced = false;
    runId = "";
    modeEpoch = 0;
    for (int i = 0; i < 2; i++)
    {
        Gate &g = gates[i];
        if (g.moving)
        {
            stopServo(i);
            g.moving = false;
            g.pose = "UNKNOWN";
            g.held = true;
            memory.putBool(GATES[i], true);
        }
        g.openId = "";
        g.clearId = "";
        g.phase = 0;
        for (auto &proof : slotCorrelations[i])
            proof = {};
    }
}
void snapshot(const String &challenge)
{
    DynamicJsonDocument d(3072);
    envelope(d);
    d["resync_id"] = challenge;
    JsonArray s = d.createNestedArray("slots");
    for (int i = 0; i < 4; i++)
    {
        JsonObject v = s.createNestedObject();
        v["slot_id"] = SLOTS[i];
        v["occupied"] = slots[i].active();
    }
    JsonArray gs = d.createNestedArray("gates");
    for (int i = 0; i < 2; i++)
    {
        JsonObject v = gs.createNestedObject();
        Gate &g = gates[i];
        v["gate_id"] = GATES[i];
        v["status"] = g.moving ? "UNKNOWN" : g.pose;
        v["passage"] = !presence[i].known || !safety[i].known ? "UNKNOWN" : presence[i].active() || safety[i].active() ? "ENTERED"
                                                                                                                       : "CLEAR";
        v["active_command_id"] = nullptr;
    }
    emit(String("devices/") + DEVICE + "/snapshot", d);
}
void handle(Packet &packet, bool clockRetried)
{
    if(String(packet.topic).startsWith("smartparking/group21/v3/ext/gate-recovery/v1/")||String(packet.topic).startsWith("smartparking/group21/v3/ext/gate-recovery/v2/")){handleGateRecovery(packet,clockRetried);return;}
    if(String(packet.topic).startsWith("smartparking/group21/v3/ext/qr-rfid/v1/")){handleExtension(packet);return;}
    if (!mqttUp || networkFault || WiFi.status() != WL_CONNECTED)
        return;
    DynamicJsonDocument d(16384);
    if (deserializeJson(d, packet.data, packet.size) || !d.is<JsonObject>())
        return;
    if (!equal(d["schema_version"], "3.0") || !equal(d["device_id"], DEVICE) || !equal(d["target_boot_id"], bootId) || !equal(d["target_connection_id"], connectionId))
        return;
    if (!idValid(d["run_id"]) || !d["mode_epoch"].is<int>() || d["mode_epoch"].as<int>() < 1)
        return;
    String topic = packet.topic;
    if (topic == String(ROOT) + "/devices/" + DEVICE + "/resync_request")
    {
        if (d.size() != 8 || !idValid(d["resync_id"]) || utcMs(d["issued_at"]) < 0)
            return;
        if (synced && equal(d["resync_id"], lastResync) && equal(d["run_id"], runId) && d["mode_epoch"].as<int>() == modeEpoch)
            return;
        for (int i = 0; i < 4; i++)
            if (!slots[i].known)
                return;
        // Initial handshake may work without NTP, but no command can actuate until
        // independently synchronized UTC is available. Server timestamps do not set clock.
        if (clockTrusted && nowMs() - utcMs(d["issued_at"]) >= 10000)
            return;
        loseTrust();
        runId = d["run_id"].as<String>();
        modeEpoch = d["mode_epoch"];
        lastResync = d["resync_id"].as<String>();
        synced = true;
        snapshot(d["resync_id"].as<String>());
        Serial.println("RC2 snapshot sent; awaiting server observations");
        return;
    }
    if (!synced || !clockTrusted || permanentFault || d.size() != 15 || !equal(d["run_id"], runId) || d["mode_epoch"].as<int>() != modeEpoch)
    {
        Serial.printf("COMMAND rejected reason=%s uptime_ms=%lu\n",
                      !synced ? "NOT_SYNCHRONIZED" : !clockTrusted ? "UTC_UNTRUSTED" : permanentFault ? "DEVICE_FAULT" : d.size() != 15 ? "SCHEMA" : "RUN_EPOCH",
                      (unsigned long)millis());
        return;
    }
    int i = gateIndex(d["gate_id"].as<String>()), slot = slotIndex(d["slot_id"].as<String>());
    if (i < 0 || slot < 0 || topic != String(ROOT) + "/gates/" + GATES[i] + "/command")
        return;
    if (!idValid(d["event_id"]) || !idValid(d["command_id"]) || !idValid(d["session_id"]))
        return;
    bool open = equal(d["action"], "OPEN"), close = equal(d["action"], "CLOSE");
    if (!open && !close)
        return;
    int64_t issued = utcMs(d["issued_at"]), expiry = utcMs(d["expires_at"]), now = nowMs();
    Serial.printf("COMMAND received gate=%s command=%s action=%s age_ms=%lld ttl_ms=%lld\n",
                  GATES[i], d["command_id"].as<const char *>(), open ? "OPEN" : "CLOSE",
                  (long long)(now - issued), (long long)(expiry - issued));
    if (issued < 0 || expiry <= issued || expiry - issued > 5000 || now >= expiry || now < issued)
    {
        Serial.printf("COMMAND rejected gate=%s reason=UTC_WINDOW age_ms=%lld ttl_ms=%lld\n",
                      GATES[i], (long long)(now - issued), (long long)(expiry - issued));
        if (!clockRetried && packet.size <= 1536 && issued >= 0 && expiry > issued && expiry - issued <= 5000 &&
            !clockWait[i].waiting)
        {
            memcpy(clockWait[i].topic, packet.topic, strlen(packet.topic) + 1);
            memcpy(clockWait[i].data, packet.data, packet.size + 1);
            clockWait[i].size = packet.size;
            clockWait[i].generation = utcGeneration;
            clockWait[i].started = millis();
            clockWait[i].issued = issued;
            clockWait[i].expiry = expiry;
            clockWait[i].ttlLimit = 5000;
            clockWait[i].waiting = true;
            esp_sntp_restart();
            Serial.printf("COMMAND waiting for independent NTP gate=%s\n", GATES[i]);
        }
        return;
    }
    if ((open && !d["clear_event_id"].isNull()) || (close && !idValid(d["clear_event_id"])))
        return;
    String cid = d["command_id"].as<String>(), digest = hashOf(packet.data, packet.size);
    if (permanentFault)
        return;
    for (int j = 0; j < seenCount; j++)
        if (seen[j].id == cid)
        {
            Serial.println(seen[j].hash == digest ? "Duplicate command ignored" : "Command payload conflict: trust revoked");
            if (seen[j].hash != digest)
            {
                loseTrust();
                networkFault = true;
            }
            return;
        }
    if (seenCount == 128)
    {
        permanentFault = true;
        loseTrust();
        Serial.println("Dedup capacity reached: restart/recovery required");
        return;
    }
    Gate &g = gates[i];
    if (open && (g.pose != "CLOSED" || g.moving || g.held))
    {
        Serial.printf("COMMAND rejected gate=%s reason=GATE_NOT_READY pose=%s moving=%d held=%d\n",
                      GATES[i], g.pose.c_str(), (int)g.moving, (int)g.held);
        return;
    }
    if (close && (g.pose != "OPEN" || g.moving || !safety[i].clear() || !presence[i].clear() || g.phase != 2 || !equal(d["slot_id"], g.slot) || !equal(d["session_id"], g.session) || !equal(d["clear_event_id"], g.clearId)))
    {
        Serial.printf("COMMAND rejected gate=%s reason=CLOSE_EVIDENCE_OR_SAFETY pose=%s phase=%d\n",
                      GATES[i], g.pose.c_str(), g.phase);
        return;
    }
    if (!mqttUp || networkFault || WiFi.status() != WL_CONNECTED)
    {
        Serial.printf("COMMAND rejected gate=%s reason=NETWORK_UNAVAILABLE\n", GATES[i]);
        return;
    }
    seen[seenCount++] = {cid, digest};
    if (open && !safety[i].clear())
    {
        Serial.printf("COMMAND rejected gate=%s reason=SAFETY_NOT_CLEAR\n", GATES[i]);
        ack(i, cid, d["session_id"].as<String>(), "ERROR", "SAFETY_NOT_CLEAR");
        return;
    }
    g.pendingId = cid;
    g.pendingSession = d["session_id"].as<String>();
    g.opening = open;
    g.moving = true;
    g.due = millis() + 350;
    // Preserve a recovery hold across a device reset during any actuation attempt.
    memory.putBool(GATES[i], true);
    if (open)
    {
        g.openId = cid;
        g.session = g.pendingSession;
        g.slot = SLOTS[slot];
        g.phase = 0;
        g.clearId = "";
        if (i == 1 && slotCorrelations[0][slot].session == g.session)
            slotCorrelations[0][slot] = {};
        g.run = runId;
        g.epoch = modeEpoch;
    }
    servoWrite(i, open);
    Serial.printf("%s %s authorized; servo moving\n", GATES[i], open ? "OPEN" : "CLOSE");
}

static void mqttEvent(void *, esp_event_base_t, int32_t eventId, void *eventData)
{
    auto e = (esp_mqtt_event_handle_t)eventData;
    if (e->client != mqtt)
        return;
    if (eventId == MQTT_EVENT_CONNECTED)
    {
        Serial.printf("MQTT CONNECTED uptime_ms=%lu connection=%s\n", (unsigned long)millis(), connectionId.c_str());
        mqttUp = true;
        subscriptions = 0;
        esp_mqtt_client_subscribe(mqtt, (String(ROOT) + "/devices/" + DEVICE + "/resync_request").c_str(), 1);
        for (auto gate : GATES)
            esp_mqtt_client_subscribe(mqtt, (String(ROOT) + "/gates/" + gate + "/command").c_str(), 1);
        for(auto reader:{"rfid-entry","rfid-exit"})esp_mqtt_client_subscribe(mqtt,(String(ROOT)+"/ext/qr-rfid/v1/readers/"+reader+"/enroll").c_str(),1);
        for(auto gate:GATES)for(auto suffix:{"check","close"})esp_mqtt_client_subscribe(mqtt,(String(ROOT)+"/ext/gate-recovery/v1/gates/"+gate+"/"+suffix).c_str(),1);
        for(auto suffix:{"check","close"})esp_mqtt_client_subscribe(mqtt,(String(ROOT)+"/ext/gate-recovery/v2/gates/EXIT/"+suffix).c_str(),1);
    }
    else if (eventId == MQTT_EVENT_SUBSCRIBED)
    {
        subscriptions++;
    }
    else if (eventId == MQTT_EVENT_PUBLISHED)
    {
        int id = e->msg_id;
        if (xQueueSend(published, &id, 0) != pdTRUE)
            networkFault = true;
    }
    else if (eventId == MQTT_EVENT_DISCONNECTED || eventId == MQTT_EVENT_ERROR)
    {
        Serial.printf("MQTT %s uptime_ms=%lu wifi_status=%d\n",
                      eventId == MQTT_EVENT_ERROR ? "ERROR" : "DISCONNECTED",
                      (unsigned long)millis(), (int)WiFi.status());
        if (eventId == MQTT_EVENT_ERROR && e->error_handle)
            Serial.printf("MQTT error_type=%d tls_esp=%d tls_stack=%d connect_rc=%d\n",
                          (int)e->error_handle->error_type, (int)e->error_handle->esp_tls_last_esp_err,
                          (int)e->error_handle->esp_tls_stack_err, (int)e->error_handle->connect_return_code);
        mqttUp = false;
        networkFault = true;
    }
    else if (eventId == MQTT_EVENT_DATA)
    {
        static Packet partial;
        static int used = 0;
        if (e->retain || e->qos != 1 || e->total_data_len > 16384 || e->total_data_len <= 0)
        {
            used = 0;
            return;
        }
        if (e->current_data_offset == 0)
        {
            used = 0;
            if (e->topic_len <= 0 || e->topic_len >= 160)
                return;
            memcpy(partial.topic, e->topic, e->topic_len);
            partial.topic[e->topic_len] = 0;
            partial.size = e->total_data_len;
        }
        if (e->current_data_offset != used || used + e->data_len > partial.size)
        {
            used = 0;
            return;
        }
        memcpy(partial.data + used, e->data, e->data_len);
        used += e->data_len;
        if (used == partial.size)
        {
            partial.data[used] = 0;
            if (xQueueSend(incoming, &partial, 0) != pdTRUE)
            {
                Serial.println("MQTT receive queue full; revoking trust");
                networkFault = true;
            }
            used = 0;
        }
    }
}
void connectMqtt()
{
    bool publicDemo = SP_PUBLIC_DEMO && !strcmp(SP_MQTT_HOST,"broker.hivemq.com") && SP_MQTT_PORT==1883 && !SP_MQTT_TLS && !strlen(SP_MQTT_USER) && !strlen(SP_MQTT_PASSWORD);
    if (!publicDemo && (!strlen(SP_MQTT_HOST) || !strlen(SP_MQTT_USER) || !strlen(SP_MQTT_PASSWORD) || !SP_MQTT_TLS || !strstr(SP_MQTT_CA_PEM, "-----BEGIN CERTIFICATE-----") || !strcmp(SP_MQTT_HOST,"broker.hivemq.com")))
    {
        Serial.println("BLOCKED: configure private remote MQTT host, credentials and CA at top of sketch");
        permanentFault = true;
        return;
    }
    loseTrust();
    connectionId = uuid();
    publishInFlight = -1;
    publishNextAt = 0;
    int oldAcknowledgement;
    while (xQueueReceive(published, &oldAcknowledgement, 0) == pdTRUE) {}
    networkFault = false;
    subscriptions = 0;
    static Packet discard;
    while (xQueueReceive(incoming, &discard, 0) == pdTRUE)
    {
    }
    DynamicJsonDocument offline(768);
    offline["schema_version"] = "3.0";
    offline["event_id"] = uuid();
    offline["device_id"] = DEVICE;
    offline["boot_id"] = bootId;
    offline["connection_id"] = connectionId;
    offline["status"] = "offline";
    lwt = "";
    serializeJson(offline, lwt);
    esp_mqtt_client_config_t cfg = {};
#if ESP_IDF_VERSION_MAJOR >= 5
    cfg.broker.address.hostname = SP_MQTT_HOST;
    cfg.broker.address.port = SP_MQTT_PORT;
    cfg.broker.address.transport = SP_MQTT_TLS ? MQTT_TRANSPORT_OVER_SSL : MQTT_TRANSPORT_OVER_TCP;
    cfg.broker.verification.certificate = SP_MQTT_TLS ? SP_MQTT_CA_PEM : nullptr;
    cfg.broker.verification.skip_cert_common_name_check = false;
    cfg.credentials.client_id = clientId.c_str();
    cfg.credentials.username = strlen(SP_MQTT_USER) ? SP_MQTT_USER : nullptr;
    cfg.credentials.authentication.password = strlen(SP_MQTT_PASSWORD) ? SP_MQTT_PASSWORD : nullptr;
    cfg.session.keepalive = 10;
    cfg.network.disable_auto_reconnect = true;
    cfg.session.last_will.topic = "smartparking/group21/v3/devices/esp32-01/status";
    cfg.session.last_will.msg = lwt.c_str();
    cfg.session.last_will.qos = 1;
    cfg.session.last_will.retain = 0;
    cfg.buffer.size = 2048;
#else
    cfg.host = SP_MQTT_HOST;
    cfg.port = SP_MQTT_PORT;
    cfg.transport = SP_MQTT_TLS ? MQTT_TRANSPORT_OVER_SSL : MQTT_TRANSPORT_OVER_TCP;
    cfg.cert_pem = SP_MQTT_TLS ? SP_MQTT_CA_PEM : nullptr;
    cfg.skip_cert_common_name_check = false;
    cfg.client_id = clientId.c_str();
    cfg.username = strlen(SP_MQTT_USER) ? SP_MQTT_USER : nullptr;
    cfg.password = strlen(SP_MQTT_PASSWORD) ? SP_MQTT_PASSWORD : nullptr;
    cfg.keepalive = 10;
    cfg.disable_auto_reconnect = true;
    cfg.lwt_topic = "smartparking/group21/v3/devices/esp32-01/status";
    cfg.lwt_msg = lwt.c_str();
    cfg.lwt_qos = 1;
    cfg.lwt_retain = 0;
    cfg.buffer_size = 2048;
#endif
    mqtt = esp_mqtt_client_init(&cfg);
    if (!mqtt)
    {
        networkFault = true;
        return;
    }
    esp_mqtt_client_register_event(mqtt, (esp_mqtt_event_id_t)ESP_EVENT_ANY_ID, mqttEvent, nullptr);
    if (esp_mqtt_client_start(mqtt) != ESP_OK)
        networkFault = true;
    nextAttempt = millis() + 10000;
    Serial.println("MQTT connecting (configured broker, QoS1; PUBLIC DEMO when enabled)");
}
void setup()
{
    Serial.begin(115200);
    setenv("TZ", "UTC0", 1);
    tzset();
    bootId = uuid();
    clientId = String("spv3-wokwi-") + DEVICE;
    pinMode(16,OUTPUT);pinMode(17,OUTPUT);digitalWrite(16,HIGH);digitalWrite(17,HIGH);
    pinMode(4,OUTPUT);digitalWrite(4,LOW);delay(5);digitalWrite(4,HIGH);delay(50);
    SPI.begin(25,36,23);
    memory.begin("spv3-gates", false);
    for (int i = 0; i < 4; i++)
        slots[i].begin(SLOT_PINS[i]);
    for (int i = 0; i < 2; i++)
    {
        presence[i].begin(PRESENCE_PINS[i]);
        safety[i].begin(SAFETY_PINS[i]);
        gates[i].held = memory.getBool(GATES[i], false);
    }
    incoming = xQueueCreate(3, sizeof(Packet));
    published = xQueueCreate(16, sizeof(int));
    outgoing = static_cast<OutgoingPacket *>(calloc(12, sizeof(OutgoingPacket)));
    if (!incoming || !published || !outgoing)
    {
        permanentFault = true;
        return;
    }
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(false);
    WiFi.begin(SP_WIFI_SSID, SP_WIFI_PASSWORD, 6);
    wifiAttempt = millis() + 15000;
    esp_sntp_set_time_sync_notification_cb(utcSynchronized);
    esp_sntp_set_sync_interval(15000);
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    Serial.println("SmartParking Wokwi v3: 4 slots, 2 gates. Switch LEFT=active, RIGHT=clear.");
}
void loop()
{
    static uint32_t previousLoopAt = 0;
    uint32_t loopAt = millis();
    if (previousLoopAt && loopAt - previousLoopAt >= 1500)
        Serial.printf("LOOP delayed_ms=%lu\n", (unsigned long)(loopAt - previousLoopAt));
    previousLoopAt = loopAt;
    extensionTick();
    if (permanentFault)
    {
        if (mqtt)
        {
            esp_mqtt_client_stop(mqtt);
            esp_mqtt_client_destroy(mqtt);
            mqtt = nullptr;
            mqttUp = false;
        }
        delay(50);
        return;
    }
    if (sntp_get_sync_status() == SNTP_SYNC_STATUS_COMPLETED && nowMs() > 1700000000000LL)
        clockTrusted = true;
    // Report the preconditions that can otherwise keep MQTT silently waiting.
    // Never print Wi-Fi/MQTT credentials or derive UTC from command payloads.
    static uint32_t networkLogAt = 0;
    if (millis() - networkLogAt >= 10000)
    {
        networkLogAt = millis();
        Serial.printf("NET wifi_status=%d connected=%s UTC=%s SNTP=%d MQTT=%s synced=%s\n",
                      (int)WiFi.status(), WiFi.status() == WL_CONNECTED ? "YES" : "NO",
                      clockTrusted ? "VALID" : "WAIT", (int)sntp_get_sync_status(),
                      mqttUp ? "UP" : "DOWN", synced ? "YES" : "NO");
    }
    bool changes[4];
    for (int i = 0; i < 4; i++)
        changes[i] = slots[i].poll();
    for (int i = 0; i < 2; i++)
    {
        bool presenceChanged = presence[i].poll();
        bool safetyChanged = safety[i].poll();
        if (presenceChanged || safetyChanged)
            Serial.printf("SENSOR %s presence=%s safety=%s uptime_ms=%lu\n", GATES[i],
                          presence[i].clear() ? "CLEAR" : presence[i].known ? "ACTIVE" : "UNKNOWN",
                          safety[i].clear() ? "CLEAR" : safety[i].known ? "BLOCKED" : "UNKNOWN",
                          (unsigned long)millis());
        Gate &g = gates[i];
        if (g.pose == "UNKNOWN" && !g.held && !g.moving && safety[i].clear() && presence[i].clear())
        {
            servoWrite(i, false);
            g.pose = "CLOSED";
        }
        if (g.moving && !g.opening && (!safety[i].clear() || !presence[i].clear()))
        {
            stopServo(i);
            g.moving = false;
            g.pose = "UNKNOWN";
            g.held = true;
            if (synced) {
                if(recoveryGates[i].moving)recoveryAck(i,"ERROR");
                else ack(i, g.pendingId, g.pendingSession, "ERROR", "SAFETY_NOT_CLEAR");
            }
            recoveryGates[i].moving=false;
        }
        if (g.moving && (int32_t)(millis() - g.due) >= 0)
        {
            g.moving = false;
            g.pose = g.opening ? "OPEN" : "CLOSED";
            g.held = false;
            memory.putBool(GATES[i], g.opening);
            if (synced) {
                if(recoveryGates[i].moving)recoveryAck(i,"CLOSED");
                else ack(i, g.pendingId, g.pendingSession, g.opening ? "OPENED" : "CLOSED");
            }
            recoveryGates[i].moving=false;
        }
        if (synced && g.pose == "OPEN" && !g.moving && g.openId.length() && g.run == runId && g.epoch == modeEpoch)
        {
            if (g.phase == 0 && presence[i].active())
                passage(i, true);
            if (g.phase == 1 && presence[i].clear() && safety[i].clear())
                passage(i, false);
        }
    }
    if (networkFault || (WiFi.status() != WL_CONNECTED && mqtt))
    {
        loseTrust();
        if (mqtt)
        {
            esp_mqtt_client_stop(mqtt);
            esp_mqtt_client_destroy(mqtt);
            mqtt = nullptr;
        }
        // The stopped client cannot complete its previous PUBACK. Discard the
        // flow-control latch, never resend the old packet on the next client.
        publishInFlight = -1;
        publishStartedAt = 0;
        mqttUp = false;
        networkFault = false;
        if (++failures >= 8)
        {
            permanentFault = true;
            Serial.println("Reconnect exhausted; controlled restart required");
            return;
        }
        nextAttempt = millis() + min(30000UL, 1000UL << (min(failures - 1, 5))) + (esp_random() % 1000);
        Serial.printf("MQTT reconnect scheduled failure=%d delay_ms=%lu; no command replay\n",
                      failures, (unsigned long)(nextAttempt - millis()));
    }
    if (WiFi.status() != WL_CONNECTED)
    {
        if ((int32_t)(millis() - wifiAttempt) >= 0)
        {
            WiFi.disconnect();
            Serial.printf("WiFi retry uptime_ms=%lu\n", (unsigned long)millis());
            WiFi.begin(SP_WIFI_SSID, SP_WIFI_PASSWORD, 6);
            wifiAttempt = millis() + 30000;
        }
        delay(5);
        return;
    }
    if (!mqtt && clockTrusted && (int32_t)(millis() - nextAttempt) >= 0)
        connectMqtt();
    if (mqtt && !mqttUp && (int32_t)(millis() - nextAttempt) >= 0)
        networkFault = true;
    if (mqttUp && subscriptions >= 11 && !announced)
    {
        announced = true;
        heartbeat();
        Serial.println(clockTrusted ? "MQTT ready; UTC valid" : "MQTT ready; WAIT UTC, no actuation");
    }
    if (mqttUp && announced)
    {
        static Packet packet;
        while (xQueueReceive(incoming, &packet, 0) == pdTRUE)
            handle(packet);
        for (int i = 0; i < 2; i++)
        {
            if (!clockWait[i].waiting)
                continue;
            if (!synced || networkFault || millis() - clockWait[i].started >= 5000)
                clockWait[i].waiting = false;
            else if (utcGeneration != clockWait[i].generation ||
                     commandUtcWindow(clockTrusted,nowMs(),clockWait[i].issued,clockWait[i].expiry,clockWait[i].ttlLimit))
            {
                clockWait[i].waiting = false;
                memcpy(packet.topic, clockWait[i].topic, strlen(clockWait[i].topic) + 1);
                memcpy(packet.data, clockWait[i].data, clockWait[i].size + 1);
                packet.size = clockWait[i].size;
                handle(packet, true);
            }
        }
        for (int i = 0; i < 4; i++)
            if (changes[i])
                slotEvent(i, true);
        if (millis() - heartbeatAt >= 10000)
        {
            heartbeat();
            for (int i = 0; i < 4; i++)
                slotEvent(i, false);
        }
        if (synced && millis() - heartbeatAt < 1000)
            failures = 0;
    }
    serviceOutgoing();
    delay(10);
}

// Versioned RFID/arrival extension. RC2 sequence and wire shapes remain separate.
MFRC522 rfidReaders[2]={MFRC522(16,255),MFRC522(17,255)};
Input arrivalInputs[2];
bool readerInitialized=false,arrivalArmed[2]={false,false};
String arrivalIds[2],enrollChallenges[2];
uint32_t arrivalRefresh[2]={0,0},challengeDeadlines[2]={0,0};
uint64_t extensionSequence=0;uint32_t arrivalGeneration[2]={0,0};
uint32_t lastReaderClockRefresh=0;
const char *READER_IDS[]={"rfid-entry","rfid-exit"};
void resetExtension(){for(int i=0;i<2;i++){arrivalArmed[i]=false;arrivalIds[i]="";enrollChallenges[i]="";}extensionSequence=0;}
bool publishReader(int i,const char *kind,const String &uid="",const String &challenge=""){
 if(!synced||!mqttUp||networkFault)return false;
 DynamicJsonDocument d(1536);d["schema_version"]="qr-rfid-arrival/1";d["event_id"]=uuid();d["device_id"]=DEVICE;
 d["boot_id"]=bootId;d["connection_id"]=connectionId;d["run_id"]=runId;d["mode_epoch"]=modeEpoch;d["seq"]=++extensionSequence;
 d["reader_id"]=READER_IDS[i];d["kind"]=kind;d["generation"]=arrivalGeneration[i];
 if(challenge.length())d["arrival_id"]=nullptr;else d["arrival_id"]=arrivalIds[i];
 if(uid.length())d["uid_digest"]=uid;else d["uid_digest"]=nullptr;
 if(challenge.length())d["challenge_id"]=challenge;else d["challenge_id"]=nullptr;
 if(!emit(String("ext/qr-rfid/v1/readers/")+READER_IDS[i]+"/events",d))return false;
 Serial.printf("EXT %s %s arrival=%s\n",READER_IDS[i],kind,arrivalIds[i].c_str());
 return true;
}
void handleExtension(Packet &packet){
 if(!synced||!mqttUp||networkFault)return;
 DynamicJsonDocument d(1536);if(deserializeJson(d,packet.data,packet.size))return;
 if(!equal(d["schema_version"],"qr-rfid-arrival/1")||!equal(d["boot_id"],bootId)||!equal(d["connection_id"],connectionId)||!equal(d["run_id"],runId)||d["mode_epoch"].as<int>()!=modeEpoch||!idValid(d["challenge_id"]))return;
 for(int i=0;i<2;i++)if(equal(d["reader_id"],READER_IDS[i])&&String(packet.topic)==String(ROOT)+"/ext/qr-rfid/v1/readers/"+READER_IDS[i]+"/enroll"&&arrivalInputs[i].clear()){
  int ttl=d["ttl_seconds"]|0;if(ttl<=0||ttl>60)return;
  String challenge=d["challenge_id"].as<String>();
  if(enrollChallenges[i]==challenge)return;
  enrollChallenges[i]=challenge;challengeDeadlines[i]=millis()+ttl*1000;
  if(!publishReader(i,"ENROLLMENT_ARMED","",challenge)){enrollChallenges[i]="";return;}
  Serial.printf("RFID %s enrollment armed\n",READER_IDS[i]);
 }
}
void extensionTick(){
 if(!readerInitialized){
  // setup has initialized the remapped bus by the time loop first runs.
  arrivalInputs[0].begin(34,false);arrivalInputs[1].begin(35,false);
  for(int i=0;i<2;i++){pinMode(i?35:34,INPUT);rfidReaders[i].PCD_Init();}
  readerInitialized=true;Serial.println("Two MFRC522 initialized: SPI25/23/36, CS16/17 (runtime read not yet proven)");
 }
 for(int i=0;i<2;i++){
  arrivalInputs[i].poll();
  if(!synced||!mqttUp||networkFault)continue;
  if(arrivalInputs[i].clear()){
   if(arrivalIds[i].length()){publishReader(i,"ARRIVAL_OFF");arrivalIds[i]="";}
   arrivalArmed[i]=true;
  }else if(arrivalInputs[i].active()&&arrivalArmed[i]&&!arrivalIds[i].length()){
   arrivalArmed[i]=false;arrivalIds[i]=uuid();arrivalGeneration[i]++;enrollChallenges[i]="";arrivalRefresh[i]=millis();publishReader(i,"ARRIVAL_ON");
  }
  if(arrivalIds[i].length()&&millis()-arrivalRefresh[i]>=10000){arrivalRefresh[i]=millis();publishReader(i,"ARRIVAL_REFRESH");}
  static uint32_t lastReadAt[2]={0,0};
  // Poll SPI only for a currently armed arrival/enrollment. Unarmed readers
  // cannot authorize anything; their repeated MFRC522 timeout polling wastes
  // emulator work and competes with MQTT on slower demo hosts.
  bool readingNeeded=arrivalIds[i].length()||
      (enrollChallenges[i].length()&&(int32_t)(millis()-challengeDeadlines[i])<0);
  if(!readingNeeded||millis()-lastReadAt[i]<100)continue;
  lastReadAt[i]=millis();
  if(rfidReaders[i].PICC_IsNewCardPresent()&&rfidReaders[i].PICC_ReadCardSerial()){
   String uid=hashOf((const char*)rfidReaders[i].uid.uidByte,rfidReaders[i].uid.size);
   if(!permanentFault){
    if(arrivalIds[i].length()&&arrivalInputs[i].active()){
     // Wokwi simulation time can lag wall time under load. Start independent
     // NTP while the operator is reviewing the plate, before a 5-second command
     // exists. This is asynchronous; command timestamps never set the clock.
     // Coalesce simultaneous ENTRY/EXIT taps instead of restarting SNTP twice.
     if(!lastReaderClockRefresh||millis()-lastReaderClockRefresh>=1000){
      lastReaderClockRefresh=millis();esp_sntp_restart();
      Serial.printf("NTP refresh requested before RFID review reader=%s uptime_ms=%lu\n",READER_IDS[i],(unsigned long)millis());
     }
     publishReader(i,"RFID_READ",uid);
    }
    else if(enrollChallenges[i].length()&&(int32_t)(millis()-challengeDeadlines[i])<0&&arrivalInputs[i].clear())publishReader(i,"RFID_READ",uid,enrollChallenges[i]);
    else {
      const char *reason = !arrivalInputs[i].clear() ? "ARRIVAL_NOT_CLEAR"
          : !enrollChallenges[i].length() ? "NO_CHALLENGE" : "CHALLENGE_EXPIRED";
      Serial.printf("RFID %s read ignored reason=%s uptime_ms=%lu\n",
                    READER_IDS[i], reason, (unsigned long)millis());
    }
   }
   rfidReaders[i].PICC_HaltA();rfidReaders[i].PCD_StopCrypto1();
  }
 }
}

// Separate, owner-approved manual recovery. These packets never consume RC2 seq
// or claim that a missed passage occurred. Only an explicit fresh CLOSE moves.
void resetGateRecovery(){for(auto &r:recoveryGates)r=RecoveryGate();}
void recoveryResponse(int i,const char *kind,const char *status){
 RecoveryGate &r=recoveryGates[i];
 DynamicJsonDocument d(1536);
 d["schema_version"]=r.version==2?"gate-recovery/2":"gate-recovery/1";d["event_id"]=uuid();d["device_id"]=DEVICE;
 d["boot_id"]=bootId;d["connection_id"]=connectionId;d["run_id"]=runId;d["mode_epoch"]=modeEpoch;
 d["recovery_id"]=r.recovery;d["challenge_id"]=r.challenge;d["command_id"]=r.command;
 d["session_id"]=r.session;d["gate_id"]=GATES[i];d["kind"]=kind;d["status"]=status;
 d["presence"]=presence[i].clear()?"CLEAR":presence[i].active()?"ACTIVE":"UNKNOWN";
 d["safety"]=safety[i].clear()?"CLEAR":safety[i].active()?"BLOCKED":"UNKNOWN";
 emit(String(r.version==2?"ext/gate-recovery/v2/gates/":"ext/gate-recovery/v1/gates/")+GATES[i]+(String(kind)=="ACK"?"/ack":"/observation"),d);
 Serial.printf("RECOVERY %s %s %s\n",GATES[i],kind,status);
}
void recoveryAck(int i,const char *status){recoveryResponse(i,"ACK",status);}
void handleGateRecovery(Packet &packet,bool clockRetried){
 if(!synced||!mqttUp||networkFault||permanentFault||!clockTrusted||WiFi.status()!=WL_CONNECTED||packet.size>1536)return;
 DynamicJsonDocument d(2048);if(deserializeJson(d,packet.data,packet.size)||!d.is<JsonObject>())return;
 bool v2=equal(d["schema_version"],"gate-recovery/2");
 if((!v2&&!equal(d["schema_version"],"gate-recovery/1"))||!equal(d["device_id"],DEVICE)||
    !equal(d["boot_id"],bootId)||!equal(d["connection_id"],connectionId)||!equal(d["run_id"],runId)||
    !d["mode_epoch"].is<int>()||d["mode_epoch"].as<int>()!=modeEpoch)return;
 for(auto name:{"recovery_id","challenge_id","command_id","session_id"})if(!idValid(d[name]))return;
 int i=gateIndex(d["gate_id"]|"");if(i<0||(v2&&i!=1)||slotIndex(d["slot_id"]|"")<0)return;
 bool check=equal(d["kind"],"CHECK"),close=equal(d["kind"],"CLOSE");
 String expected=String(ROOT)+(v2?"/ext/gate-recovery/v2/gates/":"/ext/gate-recovery/v1/gates/")+GATES[i]+(check?"/check":"/close");
 if((!check&&!close)||String(packet.topic)!=expected||d.size()!=(check?17:15))return;
 int64_t issued=utcMs(d["issued_at"]),expiry=utcMs(d["expires_at"]),now=nowMs();
 if(issued<0||expiry<=issued||expiry-issued>(check?10000:5000)||now<issued||now>=expiry){
  Serial.printf("RECOVERY %s UTC_WINDOW age_ms=%lld\n",GATES[i],(long long)(now-issued));
  if(!clockRetried&&!clockWait[i].waiting&&issued>=0&&expiry>issued&&expiry-issued<=(check?10000:5000)){
   memcpy(clockWait[i].topic,packet.topic,strlen(packet.topic)+1);memcpy(clockWait[i].data,packet.data,packet.size+1);
   clockWait[i].size=packet.size;clockWait[i].generation=utcGeneration;clockWait[i].started=millis();
   clockWait[i].issued=issued;clockWait[i].expiry=expiry;clockWait[i].ttlLimit=check?10000:5000;clockWait[i].waiting=true;
  }
  esp_sntp_restart();return;
 }
 Gate &g=gates[i];RecoveryGate &r=recoveryGates[i];
 if(check){
  if(!d["barrier_inspected"].is<bool>()||!d["barrier_inspected"].as<bool>()||
     !(v2?d["manual_review_confirmed"]:d["vehicle_parked_confirmed"]).is<bool>()||
     !(v2?d["manual_review_confirmed"]:d["vehicle_parked_confirmed"]).as<bool>())return;
  if(r.challenge==d["challenge_id"].as<String>()||g.moving)return;
  r=RecoveryGate();r.recovery=d["recovery_id"].as<String>();r.challenge=d["challenge_id"].as<String>();
  r.version=v2?2:1;
  r.command=d["command_id"].as<String>();r.session=d["session_id"].as<String>();r.slot=d["slot_id"].as<String>();
  // UNKNOWN after reboot is eligible only with the persisted actuation hold and
  // the ADMIN's explicit physical inspection. No OPEN pose is fabricated.
  bool reviewedPose=g.pose=="OPEN"||g.pose=="CLOSED"||(g.pose=="UNKNOWN"&&g.held);
  r.armed=reviewedPose&&presence[i].clear()&&safety[i].clear();r.checkedAt=millis();
  recoveryResponse(i,"OBSERVATION",r.armed?"READY":"REJECTED");return;
 }
 if(r.version!=(v2?2:1)||!r.armed||r.moving||millis()-r.checkedAt>=5000||g.moving||
    !equal(d["recovery_id"],r.recovery)||!equal(d["challenge_id"],r.challenge)||!equal(d["command_id"],r.command)||
    !equal(d["session_id"],r.session)||!equal(d["slot_id"],r.slot))return;
 if(!presence[i].clear()||!safety[i].clear()){
  r.armed=false;recoveryAck(i,"ERROR");return;
 }
 String cid=d["command_id"].as<String>(),hash=hashOf(packet.data,packet.size);
 for(int j=0;j<seenCount;j++)if(seen[j].id==cid)return;
 if(seenCount>=128){r.armed=false;permanentFault=true;return;}
 seen[seenCount++]={cid,hash};r.armed=false;r.moving=true;
 g.opening=false;g.moving=true;g.due=millis()+350;g.pendingId=cid;g.pendingSession=r.session;
 memory.putBool(GATES[i],true);servoWrite(i,false);
 Serial.printf("RECOVERY %s CLOSE authorized; servo moving\n",GATES[i]);
}
