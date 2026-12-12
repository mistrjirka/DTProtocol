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
bool command(const char *line);
bool consume(uint16_t sender, const uint8_t *data, size_t size);
}
