#include <Arduino.h>
#include <DTPK.h>
#include <RadioLib.h>
#include <SPI.h>
#include <mac.h>
#ifdef BENCH_WATCH
#include <LilyGoLib.h>
SX1262 &rf = watch;
#elif defined(BENCH_HELTEC)
SPIClass bus(FSPI);
SX1262 rf = new Module(8, 14, 12, 13, bus);
#else
SPISettings slow(200000, MSBFIRST, SPI_MODE0);
LLCC68 rf = new Module(13, 9, 14, 19, SPI1, slow);
#endif
static int initCode = -999, mask = 0;
static uint32_t used = 0, lease = 0;
static bool mesh = false;
static char line[3100];
static uint8_t bytes[1500];
static size_t pos = 0;
static bool discard = false;
bool acceptBench(uint16_t sender, uint16_t n, int rssi, float snr) {
  bool ok = sender > 0 && sender <= 15 && (mask & (1 << sender));
  Serial.printf("RX %u %u %d %.2f %d\n", sender, n, rssi, snr, ok);
  return ok;
}
#ifndef BENCH_REV
#define BENCH_REV 0
#endif
bool chargeBench(uint16_t target, uint16_t n, uint8_t kind = 0) {
  uint32_t ms = (rf.getTimeOnAir(n) + 999) / 1000 + 5;
  if (used + ms > 110000)
    return false;
  used += ms;
  Serial.printf("KIND %u\n", kind);
  Serial.printf("TX %u %u %lu %lu\n", target, n, (unsigned long)used,
                (unsigned long)micros());
  return true;
}
void deliver(DTPKPacketGeneric *p, uint16_t n) {
  if (n < sizeof(*p))
    return;
  static const char digits[] = "0123456789abcdef";
  Serial.printf("DATA %u ", p->originalSender);
  for (size_t i = 0; i < n - sizeof(*p); i++) {
    Serial.write(digits[p->data[i] >> 4]);
    Serial.write(digits[p->data[i] & 15]);
  }
  Serial.println();
}
void setup() {
  Serial.begin(115200);
  delay(500);
#ifdef BENCH_WATCH
  initCode = watch.begin(&Serial) ? 0 : -998;
  if (!initCode)
    watch.setBrightness(0);
#elif defined(BENCH_HELTEC)
  bus.begin(9, 11, 10, 8);
  initCode = rf.begin(433.425, 125, 8, 7, 0x56, -5, 8, 1.8, false);
#else
  SPI1.setRX(12);
  SPI1.setTX(11);
  SPI1.setSCK(10);
  SPI1.setCS(13);
  SPI1.begin();
  initCode = rf.begin(433.425, 125, 8, 7, 0x56, -5, 8, 0.0);
#endif
  if (!initCode)
    initCode = rf.setFrequency(433.425);
  if (!initCode)
    initCode = rf.setBandwidth(125);
  if (!initCode)
    initCode = rf.setSpreadingFactor(8);
  if (!initCode)
    initCode = rf.setCodingRate(7);
  if (!initCode)
    initCode = rf.setSyncWord(0x56);
  if (!initCode)
    initCode = rf.setOutputPower(-5);
  if (!initCode)
    initCode = rf.setCRC(2);
  if (!initCode)
    initCode = rf.startReceive();
  Serial.printf("BOOT %d\n", initCode);
}
void cmd() {
  int a = 0, b = 0, c = 0;
  if (!strcmp(line, "?")) {
    Serial.printf("REV %d\n", BENCH_REV);
    Serial.printf("STATUS %d %d %d %lu %lu\n", initCode, mesh, mask,
                  (unsigned long)used, (unsigned long)millis());
    return;
  }
  if (initCode)
    return;
  if (!mesh && !strcmp(line, "noise")) {
    Serial.print("NOISE");
    for (int i = 0; i < 200; i++) {
      Serial.printf(" %d", int(rf.getRSSI(false) * 2));
      delay(5);
    }
    Serial.println();
    return;
  }
  if (!mesh && sscanf(line, "probe %d %d %d", &a, &b, &c) == 3 && a > 0 &&
      a < 255 && b >= 8 && b <= 255 && c >= 0 && c <= 1000) {
    memset(bytes, a, b);
    bytes[0] = 0xad;
    bytes[1] = 0x57;
    delay(c);
    if (!chargeBench(0, b))
      return;
    int rc = rf.transmit(bytes, b);
    uint32_t t = micros();
    rf.startReceive();
    Serial.printf("PROBE %d %d %lu\n", a, rc, (unsigned long)t);
    return;
  }
  if (!mesh && sscanf(line, "start %d %d %d", &a, &b, &c) == 3 && a > 0 &&
      a <= 15 && c > 0 && c <= 65535) {
    mask = b;
    if (!MAC::initialize(rf, a, MACRegion::EU433, 2, 8, 125, 15, -5, 7) ||
        !DTPK::initialize(20, c, false)) {
      initCode = -997;
      return;
    }
    DTPK::getInstance()->setPacketReceivedCallback(deliver);
    mesh = true;
    lease = millis() + 30000;
    Serial.printf("READY %d %d\n", a,
                  MAC::getInstance()->getNoiseFloorOfChannel(2));
    return;
  }
  if (!mesh)
    return;
  if (!strcmp(line, "stop")) {
    lease = 0;
    mask = 0;
    Serial.println("STOP");
    return;
  }
  if (!lease)
    return;
  if (sscanf(line, "role %d", &a) == 1 && (a == 0 || a == 1)) {
    DTPK::getInstance()->setMobileEndpoint(a != 0);
    Serial.printf("ROLE %d\n", DTPK::getInstance()->isMobileEndpoint());
    return;
  }
  if (sscanf(line, "mask %d", &a) == 1) {
    mask = a;
    Serial.printf("MASK %d\n", mask);
    return;
  }
  if (!strcmp(line, "r")) {
    lease = millis() + 30000;
    Serial.print("ROUTES");
    for (auto x : DTPK::getInstance()->getNeighbours())
      Serial.printf(" %u/%u/%u", x.id, x.from, x.distance);
    Serial.printf(
        " | %lu %lu\n", (unsigned long)used,
        (unsigned long)MAC::getInstance()->getDiagnostics().rxReadErrors);
    return;
  }
  int offset = 0;
  if (sscanf(line, "send %d %d %n", &a, &b, &offset) == 2 && offset && a > 0 &&
      a <= 15) {
    char *p = line + offset;
    size_t n = strlen(p);
    if (!n || n % 2 || n > sizeof(bytes) * 2)
      return;
    for (size_t i = 0; i < n; i += 2) {
      unsigned x;
      if (sscanf(p + i, "%2x", &x) != 1)
        return;
      bytes[i / 2] = x;
    }
    uint16_t id = DTPK::getInstance()->sendPacket(
        a, bytes, n / 2, 60000, b != 0, [](uint8_t result, uint16_t ping) {
          Serial.printf("ACK %u %u\n", result, ping);
        });
    Serial.printf("QUEUED %u\n", id);
  }
}
void loop() {
  if (mesh && lease && (int32_t)(millis() - lease) >= 0) {
    lease = 0;
    mask = 0;
    Serial.println("EXPIRED");
  }
  if (mesh && lease && used < 109000)
    DTPK::getInstance()->loop();
  if (!mesh && !initCode && (rf.getIrqStatus() & RADIOLIB_SX126X_IRQ_RX_DONE)) {
    size_t n = rf.getPacketLength();
    int rc = rf.readData(bytes, n);
    int tag =
        (!rc && n >= 3 && bytes[0] == 0xad && bytes[1] == 0x57) ? bytes[2] : 0;
    Serial.printf("HEARD %d %u %d %.1f %.2f %lu\n", tag, (unsigned)n, rc,
                  rf.getRSSI(), rf.getSNR(), (unsigned long)micros());
    rf.startReceive();
  }
  while (Serial.available()) {
    int ch = Serial.read();
    if (ch == '\n') {
      line[pos] = 0;
      if (!discard)
        cmd();
      pos = 0;
      discard = false;
    } else if (ch != '\r') {
      if (pos + 1 < sizeof(line))
        line[pos++] = ch;
      else
        discard = true;
    }
  }
  delay(1);
}
