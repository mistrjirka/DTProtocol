#pragma once
#include <BLEDevice.h>
#include <freertos/FreeRTOS.h>
struct FakeSemaphore { bool locked = false; };
using SemaphoreHandle_t = FakeSemaphore *;
inline SemaphoreHandle_t xSemaphoreCreateMutex() { return new FakeSemaphore(); }
inline int xSemaphoreTake(SemaphoreHandle_t mutex, TickType_t) {
    if (ble_test::failedMutexTakes) { --ble_test::failedMutexTakes; return 0; }
    if (!mutex || mutex->locked) return 0;
    mutex->locked = true;
    return pdTRUE;
}
inline void xSemaphoreGive(SemaphoreHandle_t mutex) { mutex->locked = false; }
