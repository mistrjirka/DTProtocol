#pragma once
#include <cstdint>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

namespace ble_test {
inline uint32_t now = 0;
inline unsigned failedMutexTakes = 0;
}
inline uint32_t millis() { return ble_test::now; }

class BLEServer;
class BLECharacteristic;

class BLEServerCallbacks {
public:
    virtual ~BLEServerCallbacks() = default;
    virtual void onConnect(BLEServer *) {}
    virtual void onDisconnect(BLEServer *) {}
};
class BLECharacteristicCallbacks {
public:
    virtual ~BLECharacteristicCallbacks() = default;
    virtual void onWrite(BLECharacteristic *) {}
};
class BLEDescriptor {
public:
    virtual ~BLEDescriptor() = default;
};
class BLE2902 : public BLEDescriptor {
    bool enabled = false;
public:
    bool getNotifications() const { return enabled; }
    void setNotifications(bool value) { enabled = value; }
};
class BLECharacteristic {
    std::string value;
    std::unique_ptr<BLEDescriptor> descriptor;
    std::unique_ptr<BLECharacteristicCallbacks> callbacks;
public:
    static constexpr uint32_t PROPERTY_READ = 1;
    static constexpr uint32_t PROPERTY_WRITE = 2;
    static constexpr uint32_t PROPERTY_WRITE_NR = 4;
    static constexpr uint32_t PROPERTY_NOTIFY = 8;
    std::vector<std::vector<uint8_t>> notifications;
    void addDescriptor(BLEDescriptor *v) { descriptor.reset(v); }
    BLEDescriptor *getDescriptorByUUID(uint16_t) { return descriptor.get(); }
    void setCallbacks(BLECharacteristicCallbacks *v) { callbacks.reset(v); }
    void setValue(uint8_t *bytes, size_t count) {
        value.assign(reinterpret_cast<const char *>(bytes), count);
    }
    std::string getValue() const { return value; }
    void notify() { notifications.emplace_back(value.begin(), value.end()); }
    void write(const std::vector<uint8_t> &bytes) {
        value.assign(bytes.begin(), bytes.end());
        if (callbacks) callbacks->onWrite(this);
    }
    void subscribe(bool enabled = true) {
        static_cast<BLE2902 *>(descriptor.get())->setNotifications(enabled);
    }
};
class BLEService {
    std::unordered_map<std::string, std::unique_ptr<BLECharacteristic>> values;
public:
    BLECharacteristic *createCharacteristic(const char *id, uint32_t) {
        auto &value = values[id];
        value = std::make_unique<BLECharacteristic>();
        return value.get();
    }
    BLECharacteristic *getCharacteristic(const char *id) { return values.at(id).get(); }
    void start() {}
};
class BLEServer {
    std::unique_ptr<BLEServerCallbacks> callbacks;
    BLEService service;
public:
    uint16_t mtu = 23;
    uint16_t connectionId = 0;
    void setCallbacks(BLEServerCallbacks *v) { callbacks.reset(v); }
    BLEService *createService(const char *) { return &service; }
    BLEService *getService() { return &service; }
    uint16_t getConnId() const { return connectionId; }
    uint16_t getPeerMTU(uint16_t) const { return mtu; }
    void connect() { ++connectionId; callbacks->onConnect(this); }
    void disconnect() { callbacks->onDisconnect(this); }
};
class BLEAdvertising {
public:
    void addServiceUUID(const char *) {}
    void setScanResponse(bool) {}
    void setMinPreferred(int) {}
};
class BLEDevice {
public:
    inline static BLEServer server;
    inline static BLEAdvertising advertising;
    inline static unsigned advertisingStarts = 0;
    static void init(const char *) {}
    static void setMTU(uint16_t) {}
    static BLEServer *createServer() { return &server; }
    static BLEAdvertising *getAdvertising() { return &advertising; }
    static void startAdvertising() { ++advertisingStarts; }
    static void stopAdvertising() {}
};
