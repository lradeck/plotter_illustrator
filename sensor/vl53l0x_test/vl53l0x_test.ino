#include <WiFi.h>
#include <WiFiUdp.h>
#include <Wire.h>
#include <VL53L0X.h>
#include "esp_task_wdt.h"
#include "wifi_secret.h"

// ESP32 default I2C: SDA = GPIO21, SCL = GPIO22.
static const int SDA_PIN = 21;
static const int SCL_PIN = 22;
static const uint16_t UDP_PORT = 4210;

VL53L0X sensor;
static bool sensorOk = false;
static WiFiUDP udp;
static uint32_t lastWifiTry = 0;
static uint32_t lastBcast = 0;
static IPAddress tabletIp(0, 0, 0, 0);

static void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (millis() - lastWifiTry < 20000) return;
  lastWifiTry = millis();
  WiFi.reconnect();
  Serial.println("wifi retry");
}

static void hearTablet() {
  for (int i = 0; i < 4; i++) {
    int size = udp.parsePacket();
    if (size <= 0) return;
    IPAddress from = udp.remoteIP();
    if (from[0] != 0) tabletIp = from;
    while (udp.available()) udp.read();
  }
}

static void sendReading(const char *line) {
  Serial.println(line);
  if (WiFi.status() != WL_CONNECTED) return;
  hearTablet();
  IPAddress dest = tabletIp;
  if (dest[0] == 0) {
    if (millis() - lastBcast < 1000) return;
    lastBcast = millis();
    IPAddress ip = WiFi.localIP();
    IPAddress mask = WiFi.subnetMask();
    dest = IPAddress(
      (uint8_t)(ip[0] | (uint8_t)~mask[0]),
      (uint8_t)(ip[1] | (uint8_t)~mask[1]),
      (uint8_t)(ip[2] | (uint8_t)~mask[2]),
      (uint8_t)(ip[3] | (uint8_t)~mask[3])
    );
  }
  udp.beginPacket(dest, UDP_PORT);
  udp.write((const uint8_t *)line, strlen(line));
  udp.write('\n');
  udp.endPacket();
}

static bool wireUp = false;

// A reset of the ESP32 leaves the distance chip powered. If it was mid-read it
// can hold SDA low, and the next init then never returns. Clock the bus free
// before talking to it again.
static void recoverBus() {
  pinMode(SCL_PIN, OUTPUT);
  pinMode(SDA_PIN, INPUT_PULLUP);
  for (int i = 0; i < 16; i++) {
    digitalWrite(SCL_PIN, HIGH);
    delayMicroseconds(8);
    digitalWrite(SCL_PIN, LOW);
    delayMicroseconds(8);
    if (digitalRead(SDA_PIN)) break;
  }
  pinMode(SDA_PIN, OUTPUT);
  digitalWrite(SDA_PIN, LOW);
  delayMicroseconds(8);
  digitalWrite(SCL_PIN, HIGH);
  delayMicroseconds(8);
  digitalWrite(SDA_PIN, HIGH);
  delayMicroseconds(8);
  pinMode(SDA_PIN, INPUT_PULLUP);
  pinMode(SCL_PIN, INPUT_PULLUP);
}

static void initSensor() {
  recoverBus();
  if (wireUp) Wire.end();
  Wire.begin(SDA_PIN, SCL_PIN);
  wireUp = true;
  Wire.setTimeOut(50);
  sensor.setTimeout(60);
  sensorOk = sensor.init();
  Serial.println(sensorOk ? "vl53 ok" : "vl53 fail");
  if (!sensorOk) return;
  sensor.setMeasurementTimingBudget(20000);
}

void setup() {
  Serial.begin(115200);
  delay(400);
  Serial.println("vl53 start");
  esp_task_wdt_config_t wdt = {};
  wdt.timeout_ms = 4000;
  wdt.idle_core_mask = 0;
  wdt.trigger_panic = true;
  esp_task_wdt_reconfigure(&wdt);
  esp_task_wdt_add(NULL);
  initSensor();
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.persistent(true);
  WiFi.setAutoReconnect(true);
  WiFi.setHostname("vl53");
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  udp.begin(UDP_PORT);
  lastWifiTry = millis();
}

void loop() {
  esp_task_wdt_reset();
  connectWifi();
  static uint32_t lastHear = 0;
  if (millis() - lastHear > 500) {
    lastHear = millis();
    hearTablet();
  }
  if (!sensorOk) {
    sendReading("mm 8190");
    delay(200);
    initSensor();
    return;
  }
  // Single shot. A fast cover still wedges the ranging engine: later reads
  // keep returning out-of-range until the chip is initialized again.
  static uint8_t badStreak = 0;
  static uint32_t lastRecover = 0;
  uint16_t mm = sensor.readRangeSingleMillimeters();
  bool timedOut = sensor.timeoutOccurred();
  char line[24];
  if (timedOut || mm >= 8000) {
    snprintf(line, sizeof(line), "mm 8190");
    badStreak++;
    if ((timedOut || badStreak >= 2) && millis() - lastRecover > 150) {
      lastRecover = millis();
      badStreak = 0;
      initSensor();
    }
  } else {
    badStreak = 0;
    snprintf(line, sizeof(line), "mm %u", mm);
  }
  sendReading(line);
}
