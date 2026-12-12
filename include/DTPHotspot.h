#pragma once
#include <stdint.h>
#include <stddef.h>

namespace DTPHotspot {
bool begin(uint16_t node);
bool start();
void stop();
bool active();
bool busy();
bool tethered();
const char *name();
const char *password();
const char *address();
unsigned clients();
void tick();
void status();
void resetControl();
void control(uint8_t *frame);  // validated request in a 20-byte buffer
bool command(const char *line);
bool consume(uint16_t sender, const uint8_t *data, size_t size);
}
