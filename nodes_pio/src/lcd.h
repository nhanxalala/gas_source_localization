#pragma once
#include <Arduino.h>
#include <Wire.h>

// 16x2 character LCD behind a PCF8574 I2C chip.
class Lcd {
 public:
  void begin(uint8_t address) {
    addr = address;
    delay(50);
    for (int i = 0; i < 3; i++) { nibble(0x30, 0); delay(5); }
    nibble(0x20, 0);
    for (uint8_t c : {0x28, 0x0C, 0x06, 0x01}) send(c, 0);
    delay(3);
  }
  // writes one full line, padded with spaces so old text disappears
  void line(int row, const char *text) {
    send(row ? 0xC0 : 0x80, 0);
    bool end = false;
    for (int i = 0; i < 16; i++) {
      if (!text[i]) end = true;
      send(end ? ' ' : text[i], 1);
    }
  }

 private:
  uint8_t addr = 0;
  void nibble(uint8_t high, uint8_t rs) {
    uint8_t v = (high & 0xF0) | 0x08 | rs;          // 0x08 = backlight on
    Wire.beginTransmission(addr);
    Wire.write(v); Wire.write(v | 0x04); Wire.write(v);   // 0x04 = enable pulse
    Wire.endTransmission();
  }
  void send(uint8_t b, uint8_t rs) {
    nibble(b, rs); nibble(b << 4, rs);
    delayMicroseconds(50);
  }
};
