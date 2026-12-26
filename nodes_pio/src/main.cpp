#include <Arduino.h>
#include <ArduinoOTA.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <Wire.h>
#include "config.h"
#include "gas_model.h"
#include "lcd.h"

/*
  Gas node. FreeRTOS tasks:
    gasTask      reads the MQ-2 10 times per second and runs the TinyML gas model every second
    envTask      reads temperature and humidity (DHT20) every 2 s
    displayTask  LCD and traffic light, twice per second
    commsTask    sends one message per second over USB and, if set, Wi-Fi/MQTT
  Message (topic gsl/node/<id>/raw, and on USB after "DATA <id> "):
    {"seq":12,"ms":13000,"mv":[10 readings],"t":27.1,"h":64.0,"g":1,"p":0.97}
  g = 1 when this node's own TinyML model says gas, p = the model's output (0-1).
  The zone model (Raspberry Pi or laptop) sends its answer as plain text on gsl/result,
  for example "far left", or "none". Node 2 shows it on the LCD.
*/

const uint32_t WARM_UP_MS = 180000;   // the MQ-2 heater needs time after power-on
const int BATCH = 10;
struct Batch { uint32_t seq, ms; uint16_t mv[BATCH]; bool gas; float p; };

struct Result { char zone[12]; uint32_t ms; };

QueueHandle_t batches;
QueueHandle_t results;                // holds only the newest answer of the zone model
volatile bool  gasFound = false;      // answer of the TinyML model
volatile float gasProb = 0, tempC = NAN, humidity = NAN;
volatile bool  lightTest = false;
volatile uint32_t modelUs = 0;        // time of one model run
uint8_t lcdAddr = 0;
bool    hasEnv = false;
Lcd     lcd;
WiFiClient   net;
PubSubClient mqtt(net);

bool i2cFound(uint8_t a) { Wire.beginTransmission(a); return Wire.endTransmission() == 0; }

void gasTask(void *) {
  Batch b = {};
  int n = 0, filled = 0;
  static uint16_t last10s[GM_WINDOW];
  TickType_t next = xTaskGetTickCount();
  for (;;) {
    uint32_t sum = 0;
    for (int k = 0; k < 8; k++) sum += analogReadMilliVolts(PIN_MQ2);
    int mv = sum / 8;
    if (n == 0) b.ms = millis();
    b.mv[n++] = mv;
    if (n == BATCH) {
      memmove(last10s, last10s + BATCH, sizeof last10s - sizeof b.mv);
      memcpy(last10s + GM_WINDOW - BATCH, b.mv, sizeof b.mv);
      if (filled < GM_WINDOW) filled += BATCH;
      if (filled == GM_WINDOW && millis() > WARM_UP_MS) {
        uint32_t t0 = micros();
        int8_t score = gm_score(last10s);
        modelUs = micros() - t0;
        gasProb = gm_probability(score);
        gasFound = gm_update(score);
      }
      b.gas = gasFound; b.p = gasProb;
      xQueueSend(batches, &b, 0);
      b.seq++; n = 0;
    }
    vTaskDelayUntil(&next, pdMS_TO_TICKS(100));
  }
}

void envTask(void *) {
  for (;;) {
    Wire.beginTransmission(0x38);
    Wire.write(0xAC); Wire.write(0x33); Wire.write((uint8_t)0x00);
    bool ok = Wire.endTransmission() == 0;
    vTaskDelay(pdMS_TO_TICKS(90));
    if (ok && Wire.requestFrom((uint8_t)0x38, (uint8_t)6) == 6) {
      uint8_t d[6];
      for (auto &x : d) x = Wire.read();
      if (!(d[0] & 0x80)) {
        uint32_t h = ((uint32_t)d[1] << 12) | ((uint32_t)d[2] << 4) | (d[3] >> 4);
        uint32_t t = ((uint32_t)(d[3] & 0x0F) << 16) | ((uint32_t)d[4] << 8) | d[5];
        humidity = h * 100.0f / 1048576.0f;
        tempC = t * 200.0f / 1048576.0f - 50.0f;
      }
    }
    vTaskDelay(pdMS_TO_TICKS(1900));
  }
}

void setLight(int combination) {
  digitalWrite(PIN_LIGHT_1, combination & 1);
  digitalWrite(PIN_LIGHT_2, combination >> 1);
}

void displayTask(void *) {
  for (;;) {
    if (HAS_TRAFFIC_LIGHT && lightTest) {
      for (int i = 0; i < 4; i++) {
        setLight(i);
        Serial.printf("Traffic light combination %d: which colour is on?\n", i);
        vTaskDelay(pdMS_TO_TICKS(3000));
      }
      lightTest = false;
    }
    bool gas = gasFound;

    // the zone model sees all three nodes, so its answer counts too, if it is recent
    Result r;
    bool located = xQueuePeek(results, &r, 0) == pdTRUE && millis() - r.ms < RESULT_VALID_MS
                   && strcmp(r.zone, "none") != 0;

    if (HAS_TRAFFIC_LIGHT) setLight(gas || located ? LIGHT_RED : LIGHT_GREEN);
    if (lcdAddr) {
      char s[32];
      if (isnan(tempC)) snprintf(s, sizeof s, "No temp sensor");
      else snprintf(s, sizeof s, "%.1fC  Hum %.0f%%", (float)tempC, (float)humidity);
      lcd.line(0, s);
      if (located) snprintf(s, sizeof s, "Gas: %s", r.zone);
      else if (millis() < WARM_UP_MS) snprintf(s, sizeof s, "Warming up %lus", (unsigned long)(WARM_UP_MS - millis()) / 1000);
      else snprintf(s, sizeof s, "Gas: %s %3.0f%%", gas ? "YES" : "no ", (float)gasProb * 100);
      lcd.line(1, s);
    }
    vTaskDelay(pdMS_TO_TICKS(500));
  }
}

void onMessage(char *, uint8_t *payload, unsigned int length) {
  Result r = {};
  memcpy(r.zone, payload, min(length, (unsigned int)sizeof r.zone - 1));
  r.ms = millis();
  if (length) xQueueOverwrite(results, &r);
}

void keepConnected() {
  static uint32_t lastTry = 0;
  static bool wasOnline = false;
  if (!strlen(WIFI_SSID)) return;
  static bool otaReady = false;
  if (WiFi.status() == WL_CONNECTED) {
    if (!otaReady) {                          // lets PlatformIO upload new code over Wi-Fi
      char name[16];
      snprintf(name, sizeof name, "gas-node-%d", NODE_ID);
      ArduinoOTA.setHostname(name);
      ArduinoOTA.setPassword(OTA_PASS);
      ArduinoOTA.begin();
      otaReady = true;
      Serial.printf("Wi-Fi connected, address %s\n", WiFi.localIP().toString().c_str());
    }
    ArduinoOTA.handle();
  }
  if (mqtt.connected()) { mqtt.loop(); return; }
  if (wasOnline) { Serial.println("MQTT connection lost"); wasOnline = false; }
  if (lastTry && millis() - lastTry < 5000) return;
  lastTry = millis();
  if (WiFi.status() != WL_CONNECTED) { Serial.println("Waiting for Wi-Fi (it must be a 2.4 GHz network)"); return; }
  char id[16], topic[32];
  snprintf(id, sizeof id, "gas-node-%d", NODE_ID);
  snprintf(topic, sizeof topic, "gsl/node/%d/status", NODE_ID);
  if (mqtt.connect(id, topic, 0, true, "offline")) {
    mqtt.publish(topic, "online", true);
    mqtt.subscribe("gsl/result");
    wasOnline = true;
    Serial.println("Connected to the laptop over Wi-Fi");
  } else {
    Serial.printf("Wi-Fi is fine, but no answer from the laptop at %s\n", LAPTOP_IP);
  }
}

void commsTask(void *) {
  char json[200], topic[32];
  snprintf(topic, sizeof topic, "gsl/node/%d/raw", NODE_ID);
  Batch b;
  bool showModel = false;
  uint32_t shownAt = 0;
  for (;;) {
    while (Serial.available()) {
      char k = Serial.read();
      if (k == 't') lightTest = true;
      if (k == 'm') showModel = true;
    }
    if (modelUs && millis() - shownAt > 10000) showModel = true;   // also by itself every 10 s
    if (showModel) {
      Serial.printf("TinyML model: gas=%d p=%.2f, one run takes %lu us\n",
                    (int)gasFound, (float)gasProb, (unsigned long)modelUs);
      showModel = false;
      shownAt = millis();
    }
    keepConnected();
    if (xQueueReceive(batches, &b, pdMS_TO_TICKS(100)) != pdTRUE) continue;
    int n = snprintf(json, sizeof json, "{\"seq\":%lu,\"ms\":%lu,\"mv\":[", (unsigned long)b.seq, (unsigned long)b.ms);
    for (int i = 0; i < BATCH; i++) n += snprintf(json + n, sizeof json - n, i ? ",%u" : "%u", b.mv[i]);
    if (isnan(tempC)) snprintf(json + n, sizeof json - n, "],\"t\":null,\"h\":null,\"g\":%d,\"p\":%.2f}", b.gas, b.p);
    else snprintf(json + n, sizeof json - n, "],\"t\":%.1f,\"h\":%.1f,\"g\":%d,\"p\":%.2f}", (float)tempC, (float)humidity, b.gas, b.p);
    Serial.printf("DATA %d %s\n", NODE_ID, json);
    if (mqtt.connected()) mqtt.publish(topic, json);
  }
}

void setup() {
  Serial.setTxBufferSize(1024);
  Serial.begin(115200);
  Serial.setTxTimeoutMs(50);          // don't wait long when no USB program is listening
  delay(1500);
  Serial.printf("\nGas node %d\n", NODE_ID);

  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);
  if (HAS_TRAFFIC_LIGHT) {
    for (int p : {PIN_LIGHT_1, PIN_LIGHT_2}) {
      pinMode(p, OUTPUT);
      // weakest drive: A1 is shared with the MQ-2 port, so keep the current small
      gpio_set_drive_capability((gpio_num_t)p, GPIO_DRIVE_CAP_0);
    }
    setLight(LIGHT_GREEN);
  }

  Wire.begin(PIN_SDA, PIN_SCL);
  Wire.setTimeOut(50);
  delay(100);
  hasEnv = i2cFound(0x38);
  for (int a = 0x20; a <= 0x3F && !lcdAddr; a++)
    if ((a <= 0x27 || a >= 0x39) && i2cFound(a)) lcdAddr = a;
  Serial.printf("Temperature/humidity sensor: %s\n", hasEnv ? "found" : "NOT FOUND");
  if (lcdAddr) { Serial.printf("LCD: found at 0x%02X\n", lcdAddr); lcd.begin(lcdAddr); }
  else Serial.println("LCD: not found (normal for nodes without one)");

  batches = xQueueCreate(20, sizeof(Batch));
  results = xQueueCreate(1, sizeof(Result));

  if (strlen(WIFI_SSID)) {
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    mqtt.setServer(LAPTOP_IP, 1883);
    mqtt.setBufferSize(512);
    mqtt.setCallback(onMessage);
    mqtt.setSocketTimeout(2);
  }

  xTaskCreatePinnedToCore(gasTask,   "gas",   4096, nullptr, 3, nullptr, 1);
  xTaskCreatePinnedToCore(commsTask, "comms", 8192, nullptr, 2, nullptr, 0);
  if (hasEnv) xTaskCreatePinnedToCore(envTask, "env", 4096, nullptr, 1, nullptr, 1);
  if (lcdAddr || HAS_TRAFFIC_LIGHT) xTaskCreatePinnedToCore(displayTask, "display", 4096, nullptr, 1, nullptr, 1);

  pinMode(48, OUTPUT);                // board LED: on = the program is running
  digitalWrite(48, HIGH);
}

void loop() { vTaskDelay(portMAX_DELAY); }
