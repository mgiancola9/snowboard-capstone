// IMU hand test: classic ESP32 DevKit + Adafruit BNO085 over SPI.
// Wiring: VIN -> 3V3, GND -> GND, SCL -> GPIO18 (SCK), SDA -> GPIO19 (MISO),
// DI -> GPIO23 (MOSI), CS -> GPIO27, INT -> GPIO26, RST -> GPIO25.
// Tie P0 and P1 to 3V3 to select SPI mode. Power off before changing wiring.
// Same CSV output as imu_handtest_gy521, so tools/live_imu.py works with either.
// Lines starting with '#' are status messages; the logger ignores them.
//
// Columns:
//   t_ms                   ESP32 millis() at the time of the sample
//   roll, pitch, yaw       on-chip fused orientation in degrees (game rotation vector, no magnetometer)
//   roll_acc, pitch_acc    tilt from the accelerometer alone, in degrees
//   ax, ay, az             acceleration in m/s^2, gravity included
//   gx, gy, gz             angular rate in deg/s
//   p0_mv, p1_mv, ...      FSR divider voltage in mV, one column per entry in FSR_PINS
//
// Send 'z' over serial or BLE to zero yaw at the current heading.
// Library: "Adafruit BNO08x" (Arduino Library Manager; install its dependencies when prompted).
//
// BLE: the same lines also go out over Bluetooth Low Energy, so the board can run from a power
// bank. It advertises as BLE_NAME with the Nordic UART Service layout: notifications on TX carry
// the text stream, writes to RX take commands ('z'). The header is resent each time a client
// subscribes. Connect with: tools/live_imu.py --ble

#include <Adafruit_BNO08x.h>
#include <BLE2902.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <SPI.h>
#include <math.h>

const uint8_t BNO085_SCK = 18;
const uint8_t BNO085_MISO = 19;
const uint8_t BNO085_MOSI = 23;
const uint8_t BNO085_CS = 27;
const uint8_t BNO085_INT = 26;
const uint8_t BNO085_RESET = 25;
const uint32_t REPORT_INTERVAL_US = 10000;  // 100 Hz

// Serial Monitor mode: slower, readable "label:value" lines (also works in Tools > Serial Plotter).
// Set READABLE = false and PRINT_EVERY = 1 for tools/live_imu.py, which expects full-rate CSV.
const bool READABLE = false;
const int PRINT_EVERY = 1;            // print 1 of every N samples: 50 -> 2 lines/s
int sampleCount = 0;

// FSR402 pressure sensors: 3V3 -> FSR -> pin, and pin -> 10k -> GND. More force = higher mV.
// ADC1 pins only (32-39), since ADC2 pins stop working once Bluetooth or Wi-Fi is on.
const int FSR_PINS[] = {34, 35};      // one sensor; use {34, 35} for two
const int NUM_FSR = sizeof(FSR_PINS) / sizeof(FSR_PINS[0]);
const int FSR_OVERSAMPLE = 8;         // average several readings to cut ADC noise

// BLE output. BLE_EVERY = 2 sends every other sample (50 Hz) if the link drops lines;
// USB serial always gets every sample.
const bool USE_BLE = true;
const char *BLE_NAME = "SnowboardIMU";
const int BLE_EVERY = 1;
#define NUS_SERVICE "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
#define NUS_RX      "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  // laptop -> board
#define NUS_TX      "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  // board -> laptop

BLEServer *bleServer = nullptr;
BLECharacteristic *bleTx = nullptr;
BLE2902 *bleTxCccd = nullptr;
volatile bool bleConnected = false, bleRestartAdv = false, zeroRequested = false;
bool bleSubscribed = false;
char bleBuf[4096];                    // lines waiting to be sent; whole lines are dropped if full
size_t bleLen = 0;
uint32_t bleLastSend = 0, bleDropped = 0;

Adafruit_BNO08x bno08x(BNO085_RESET);
sh2_SensorValue_t sensorValue;

float ax = 0, ay = 0, az = 0;
float gx = 0, gy = 0, gz = 0;
float yawOffset = 0, lastYaw = 0;

class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer *) override { bleConnected = true; }
  void onDisconnect(BLEServer *) override { bleConnected = false; bleRestartAdv = true; }
};

class RxCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *c) override {
    if (c->getValue().indexOf('z') >= 0) zeroRequested = true;
  }
};

void bleQueue(const char *line) {
  if (!bleSubscribed) return;
  size_t n = strlen(line);
  if (bleLen + n + 1 > sizeof(bleBuf)) { bleDropped++; return; }
  memcpy(bleBuf + bleLen, line, n);
  bleLen += n;
  bleBuf[bleLen++] = '\n';
}

// Send one line to USB serial and, when a client is subscribed, to BLE.
void emit(const char *line) {
  Serial.println(line);
  if (USE_BLE) bleQueue(line);
}

void headerLine(char *out, size_t size) {
  int n = snprintf(out, size, "t_ms,roll,pitch,yaw,roll_acc,pitch_acc,ax,ay,az,gx,gy,gz");
  for (int i = 0; i < NUM_FSR; i++) n += snprintf(out + n, size - n, ",p%d_mv", i);
}

void bleSetup() {
  BLEDevice::init(BLE_NAME);
  BLEDevice::setMTU(247);
  bleServer = BLEDevice::createServer();
  bleServer->setCallbacks(new ServerCallbacks());
  BLEService *svc = bleServer->createService(NUS_SERVICE);
  bleTx = svc->createCharacteristic(NUS_TX, BLECharacteristic::PROPERTY_NOTIFY);
  bleTxCccd = new BLE2902();
  bleTx->addDescriptor(bleTxCccd);
  BLECharacteristic *rx = svc->createCharacteristic(
      NUS_RX, BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR);
  rx->setCallbacks(new RxCallbacks());
  svc->start();
  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(NUS_SERVICE);
  adv->setScanResponse(true);
  BLEDevice::startAdvertising();
  Serial.printf("# BLE advertising as %s\n", BLE_NAME);
}

// Called every loop: tracks the subscription and sends queued text in MTU-sized chunks,
// at most one notification every 7 ms so the BLE stack's queue doesn't overflow.
void bleService() {
  if (bleRestartAdv) {
    bleRestartAdv = false;
    delay(100);
    bleServer->startAdvertising();
    Serial.println("# BLE client disconnected, advertising again");
  }
  bool sub = bleConnected && bleTxCccd->getNotifications();
  if (sub != bleSubscribed) {
    bleSubscribed = sub;
    bleLen = 0;
    if (sub) {
      char line[160];
      snprintf(line, sizeof(line), "# BLE client subscribed, MTU %u",
               bleServer->getPeerMTU(bleServer->getConnId()));
      emit(line);
      headerLine(line, sizeof(line));
      emit(line);
    }
  }
  if (!bleSubscribed || bleLen == 0) return;
  uint32_t now = millis();
  size_t chunk = bleServer->getPeerMTU(bleServer->getConnId()) - 3;
  if (now - bleLastSend < 7) return;
  if (bleLen < chunk && now - bleLastSend < 30) return;  // wait to fill a packet
  size_t n = bleLen < chunk ? bleLen : chunk;
  bleTx->setValue((uint8_t *)bleBuf, n);
  bleTx->notify();
  memmove(bleBuf, bleBuf + n, bleLen - n);
  bleLen -= n;
  bleLastSend = now;
}

void enableReports() {
  bool ok = bno08x.enableReport(SH2_GAME_ROTATION_VECTOR, REPORT_INTERVAL_US) &&
            bno08x.enableReport(SH2_ACCELEROMETER, REPORT_INTERVAL_US) &&
            bno08x.enableReport(SH2_GYROSCOPE_CALIBRATED, REPORT_INTERVAL_US);
  emit(ok ? "# reports enabled" : "# ERROR: could not enable reports");
}

int readFsrMv(int pin) {
  uint32_t sum = 0;
  for (int i = 0; i < FSR_OVERSAMPLE; i++) sum += analogReadMilliVolts(pin);
  return sum / FSR_OVERSAMPLE;
}

void printSample(float roll, float pitch, float yaw, float rollAcc, float pitchAcc,
                 float ax, float ay, float az, float gx, float gy, float gz) {
  if (++sampleCount % PRINT_EVERY != 0) return;
  char line[200];
  int n;
  if (READABLE) {
    n = snprintf(line, sizeof(line),
                 "roll:%.1f,pitch:%.1f,yaw:%.1f,ax:%.2f,ay:%.2f,az:%.2f,gx:%.1f,gy:%.1f,gz:%.1f",
                 roll, pitch, yaw, ax, ay, az, gx, gy, gz);
    for (int i = 0; i < NUM_FSR; i++)
      n += snprintf(line + n, sizeof(line) - n, ",p%d:%d", i, readFsrMv(FSR_PINS[i]));
  } else {
    n = snprintf(line, sizeof(line), "%lu,%.2f,%.2f,%.2f,%.2f,%.2f,%.3f,%.3f,%.3f,%.2f,%.2f,%.2f",
                 millis(), roll, pitch, yaw, rollAcc, pitchAcc, ax, ay, az, gx, gy, gz);
    for (int i = 0; i < NUM_FSR; i++)
      n += snprintf(line + n, sizeof(line) - n, ",%d", readFsrMv(FSR_PINS[i]));
  }
  Serial.println(line);
  if (USE_BLE && sampleCount % BLE_EVERY == 0) bleQueue(line);
}

void setup() {
  Serial.begin(115200);
  uint32_t start = millis();
  while (!Serial && millis() - start < 3000) delay(10);  // native USB boards need a moment

  Serial.println("# BNO085 SPI sketch starting");
  Serial.flush();
  SPI.begin(BNO085_SCK, BNO085_MISO, BNO085_MOSI, BNO085_CS);
  Serial.println("# SPI bus started; initializing BNO085...");
  Serial.flush();
  while (!bno08x.begin_SPI(BNO085_CS, BNO085_INT, &SPI)) {
    Serial.println("# ERROR: BNO085 not found over SPI. Check wiring and P0/P1 = 3V3. Retrying...");
    delay(1000);
  }
  Serial.println("# BNO085 found over SPI");
  enableReports();
  if (!READABLE) {
    char header[160];
    headerLine(header, sizeof(header));
    Serial.println(header);
  }
  if (USE_BLE) bleSetup();
}

void loop() {
  if (USE_BLE) bleService();

  if ((Serial.available() && Serial.read() == 'z') || zeroRequested) {
    zeroRequested = false;
    yawOffset += lastYaw;
    emit("# yaw zeroed");
  }

  if (bno08x.wasReset()) {
    emit("# sensor reset, re-enabling reports");
    enableReports();
  }

  if (!bno08x.getSensorEvent(&sensorValue)) return;

  switch (sensorValue.sensorId) {
    case SH2_ACCELEROMETER:
      ax = sensorValue.un.accelerometer.x;
      ay = sensorValue.un.accelerometer.y;
      az = sensorValue.un.accelerometer.z;
      break;

    case SH2_GYROSCOPE_CALIBRATED:
      gx = sensorValue.un.gyroscope.x * RAD_TO_DEG;
      gy = sensorValue.un.gyroscope.y * RAD_TO_DEG;
      gz = sensorValue.un.gyroscope.z * RAD_TO_DEG;
      break;

    case SH2_GAME_ROTATION_VECTOR: {
      // The rotation vector drives the output rate; accel/gyro use their latest values
      float w = sensorValue.un.gameRotationVector.real;
      float x = sensorValue.un.gameRotationVector.i;
      float y = sensorValue.un.gameRotationVector.j;
      float z = sensorValue.un.gameRotationVector.k;

      float roll  = atan2f(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)) * RAD_TO_DEG;
      float sinp  = constrain(2 * (w * y - z * x), -1.0f, 1.0f);
      float pitch = asinf(sinp) * RAD_TO_DEG;
      float yaw   = atan2f(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)) * RAD_TO_DEG - yawOffset;
      if (yaw > 180) yaw -= 360;
      if (yaw < -180) yaw += 360;
      lastYaw = yaw;

      float rollAcc  = atan2f(ay, az) * RAD_TO_DEG;
      float pitchAcc = atan2f(-ax, sqrtf(ay * ay + az * az)) * RAD_TO_DEG;

      printSample(roll, pitch, yaw, rollAcc, pitchAcc, ax, ay, az, gx, gy, gz);
      break;
    }
  }
}
