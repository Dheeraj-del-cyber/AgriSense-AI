#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>

// ======================================================
// AgriSense AI — ESP32-CAM Flash Controller Firmware
// Board: AI Thinker ESP32-CAM (Flash LED = GPIO 4)
// ======================================================

// 1. Replace with your Wi-Fi credentials
const char* WIFI_SSID = "wifi name";
const char* WIFI_PASSWORD = "wifi password";

// 2. Backend Relay URL (matches AgriSense AI Render backend)
const char* BACKEND_BASE_URL = "https://ipbl-p70f.onrender.com";

// 3. Hardware Pins (AI Thinker ESP32-CAM)
const int FLASH_LED_PIN = 4;    // High-brightness onboard white Flash LED
const int STATUS_LED_PIN = 33;  // Small red rear indicator LED (active LOW)

// Poll backend every 700 ms for responsive Flash ON / OFF control
const unsigned long POLL_INTERVAL_MS = 700;

WiFiClientSecure secureClient;
unsigned long lastPollTime = 0;
bool currentFlashState = false;

void applyFlashState(bool enabled) {
  if (enabled != currentFlashState) {
    currentFlashState = enabled;
    digitalWrite(FLASH_LED_PIN, currentFlashState ? HIGH : LOW);
    Serial.print("[ESP32-CAM] Flash -> ");
    Serial.println(currentFlashState ? "ON" : "OFF");
  }
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) {
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");

  unsigned long startAttempt = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startAttempt < 15000) {
    digitalWrite(STATUS_LED_PIN, LOW);
    delay(200);
    digitalWrite(STATUS_LED_PIN, HIGH);
    delay(200);
    Serial.print(".");
  }

  if (WiFi.status() == WL_CONNECTED) {
    digitalWrite(STATUS_LED_PIN, LOW);  // Solid ON when connected
    Serial.println("\nWiFi Connected!");
    Serial.print("ESP32-CAM IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println("\nWiFi connection timeout, retrying...");
  }
}

void pollFlashCommand() {
  if (WiFi.status() != WL_CONNECTED) {
    connectWiFi();
    return;
  }

  HTTPClient http;
  http.setConnectTimeout(4000);
  http.setTimeout(4000);

  String url = String(BACKEND_BASE_URL) + "/esp32_cam/flash?heartbeat=1&ip=" + WiFi.localIP().toString();
  if (!http.begin(secureClient, url)) {
    Serial.println("[ESP32-CAM] HTTP begin failed");
    return;
  }

  int httpCode = http.GET();
  if (httpCode == HTTP_CODE_OK) {
    String payload = http.getString();
    if (payload.indexOf("\"flash\":true") != -1 || payload.indexOf("\"flash\": true") != -1) {
      applyFlashState(true);
    } else if (payload.indexOf("\"flash\":false") != -1 || payload.indexOf("\"flash\": false") != -1) {
      applyFlashState(false);
    }
  } else {
    Serial.print("[ESP32-CAM] Poll HTTP error: ");
    Serial.println(httpCode);
  }

  http.end();
}

void setup() {
  Serial.begin(115200);
  delay(200);

  pinMode(FLASH_LED_PIN, OUTPUT);
  digitalWrite(FLASH_LED_PIN, LOW);

  pinMode(STATUS_LED_PIN, OUTPUT);
  digitalWrite(STATUS_LED_PIN, HIGH);  // Active LOW (OFF initially)

  secureClient.setInsecure();
  connectWiFi();

  Serial.println("AgriSense AI ESP32-CAM Flash Controller Ready");
}

void loop() {
  unsigned long now = millis();
  if (now - lastPollTime >= POLL_INTERVAL_MS) {
    lastPollTime = now;
    pollFlashCommand();
  }
}
