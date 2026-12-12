#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <ESP32Servo.h>

// ==================================
// WIFI CONFIGURATION
// ==================================

const char* WIFI_SSID = "CMF";
const char* WIFI_PASSWORD = "dheerajkoila";

// ==================================
// BACKEND CONFIGURATION
// ==================================

const char* SERVER_URL =
"https://ipbl-p70f.onrender.com/update_moisture";

// ==================================
// SOIL MOISTURE SENSOR
// ==================================

const int SENSOR_PIN = 36;

const int DRY_ADC_VALUE = 4095;
const int MID_ADC_VALUE = 1400;
const int WET_ADC_VALUE = 1276;

const unsigned long SEND_INTERVAL = 500;

unsigned long lastSendTime = 0;

// ==================================
// SERVO CONFIGURATION (AUTO + MANUAL)
// ==================================

const int SERVO_PIN = 13;

const int SERVO_MIN_ANGLE = 0;
const int SERVO_MAX_ANGLE = 180;

const int SERVO_SPEED = 15;

Servo irrigationServo;

// Shared state between WiFi loop (core 0/1) and Servo task (core 1)
volatile bool manualMode = false;
volatile int manualTargetAngle = 90;

// ==================================
// READ SOIL MOISTURE
// ==================================

float readMoisture() {

  long sum = 0;

  for (int i = 0; i < 3; i++) {
    sum += analogRead(SENSOR_PIN);
    delay(5);
  }

  int rawValue = sum / 3;

  float moisture;

  if (rawValue >= MID_ADC_VALUE) {

    moisture =
      (float)(DRY_ADC_VALUE - rawValue) /
      (DRY_ADC_VALUE - MID_ADC_VALUE) * 60.0;

  } else {

    moisture =
      60.0 +
      (float)(MID_ADC_VALUE - rawValue) /
      (MID_ADC_VALUE - WET_ADC_VALUE) * 40.0;

  }

  moisture = constrain(moisture, 0, 100);

  Serial.print("Raw: ");
  Serial.print(rawValue);

  Serial.print(" | Moisture: ");
  Serial.print(moisture, 1);

  Serial.println("%");

  return moisture;
}

// ==================================
// PARSE SERVO COMMAND FROM BACKEND
// ==================================

void applyServoCommand(const String& body) {

  if (body.indexOf("\"servo_mode\":\"manual\"") >= 0 ||
      body.indexOf("\"servo_mode\": \"manual\"") >= 0) {
    manualMode = true;
  } else if (body.indexOf("\"servo_mode\":\"auto\"") >= 0 ||
             body.indexOf("\"servo_mode\": \"auto\"") >= 0) {
    manualMode = false;
  }

  int keyIdx = body.indexOf("\"servo_angle\"");
  if (keyIdx >= 0) {
    int colonIdx = body.indexOf(':', keyIdx);
    if (colonIdx >= 0) {
      int startIdx = colonIdx + 1;
      while (startIdx < (int)body.length() &&
             (body[startIdx] == ' ' || body[startIdx] == '\"')) {
        startIdx++;
      }
      int parsed = body.substring(startIdx).toInt();
      manualTargetAngle = constrain(parsed, SERVO_MIN_ANGLE, SERVO_MAX_ANGLE);
    }
  }
}

// ==================================
// SERVO TASK (AUTO SWEEP + MANUAL HOLD)
// ==================================

void servoSweepTask(void *parameter) {

  int angle = 0;
  int direction = 1;

  while (true) {

    if (manualMode) {
      int target = constrain(manualTargetAngle, SERVO_MIN_ANGLE, SERVO_MAX_ANGLE);
      if (angle < target) {
        angle++;
      } else if (angle > target) {
        angle--;
      }
      irrigationServo.write(angle);
    } else {
      irrigationServo.write(angle);

      angle += direction;

      if (angle >= SERVO_MAX_ANGLE) {
        angle = SERVO_MAX_ANGLE;
        direction = -1;
      } else if (angle <= SERVO_MIN_ANGLE) {
        angle = SERVO_MIN_ANGLE;
        direction = 1;
      }
    }

    vTaskDelay(pdMS_TO_TICKS(SERVO_SPEED));
  }
}

// ==================================
// SEND DATA TO BACKEND & SYNC SERVO
// ==================================

void sendData(float moisture) {

  if (WiFi.status() != WL_CONNECTED) {

    Serial.println("WiFi disconnected. Reconnecting...");
    WiFi.reconnect();

    return;
  }

  WiFiClientSecure secureClient;

  secureClient.setInsecure();

  HTTPClient http;

  http.setConnectTimeout(5000);
  http.setTimeout(5000);

  if (!http.begin(secureClient, SERVER_URL)) {

    Serial.println("HTTP connection failed");
    return;

  }

  http.addHeader("Content-Type", "application/json");

  String payload =
    "{\"moisture\":" + String(moisture, 1) + "}";

  int responseCode = http.POST(payload);

  if (responseCode >= 200 && responseCode < 300) {

    String responseBody = http.getString();
    applyServoCommand(responseBody);

    Serial.print("Backend: SUCCESS | HTTP ");
    Serial.print(responseCode);
    Serial.print(" | Servo: ");
    Serial.print(manualMode ? "MANUAL " : "AUTO ");
    Serial.println(manualTargetAngle);

  } else {

    Serial.print("Backend: FAILED | HTTP ");
    Serial.println(responseCode);

  }

  http.end();

}

// ==================================
// SETUP
// ==================================

void setup() {

  Serial.begin(115200);

  // Sensor initialization

  analogReadResolution(12);

  pinMode(SENSOR_PIN, INPUT);

  // Servo initialization

  irrigationServo.setPeriodHertz(50);

  irrigationServo.attach(SERVO_PIN, 500, 2400);

  irrigationServo.write(0);

  Serial.println("Servo initialized!");

  // Start independent servo task (Auto Sweep + Manual Control)

  xTaskCreatePinnedToCore(
    servoSweepTask,
    "ServoSweep",
    2048,
    NULL,
    1,
    NULL,
    1
  );

  Serial.println("Servo Task Started (Auto/Manual ready)!");

  // WiFi initialization

  WiFi.mode(WIFI_STA);

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  Serial.print("Connecting to WiFi");

  while (WiFi.status() != WL_CONNECTED) {

    delay(300);

    Serial.print(".");

  }

  Serial.println("\nWiFi Connected!");

  Serial.println("AgriSense AI Started");

  Serial.print("IP Address: ");

  Serial.println(WiFi.localIP());

}

// ==================================
// MAIN LOOP
// ==================================

void loop() {

  unsigned long currentTime = millis();

  if (currentTime - lastSendTime >= SEND_INTERVAL) {

    lastSendTime = currentTime;

    float moisture = readMoisture();

    sendData(moisture);

  }

}
