#pragma once
#include <cstdint>
#include <functional>
#include <vector>

struct NeighborRecord {
    uint16_t id = 0;
    uint16_t distance = 0;
};
#pragma pack(push, 1)
struct DTPKPacketGeneric {
    uint16_t originalSender;
    unsigned char data[0];
};
#pragma pack(pop)

class DTPK {
public:
    using PacketReceivedCallback = std::function<void(DTPKPacketGeneric *, uint16_t)>;
    using DeliveryCallback = std::function<void(uint8_t, uint16_t)>;
    struct Sent {
        uint16_t target;
        std::vector<uint8_t> bytes;
        DeliveryCallback done;
    };
    bool endpoint = false;
    void setMobileEndpoint(bool value) { endpoint = value; }
    bool isMobileEndpoint() const { return endpoint; }
    std::vector<Sent> sent;
    std::vector<NeighborRecord> routes;
    PacketReceivedCallback received;
    static DTPK *getInstance() { static DTPK instance; return &instance; }
    static constexpr size_t maximumMessageSize() { return 16 * 1024; }
    void setPacketReceivedCallback(PacketReceivedCallback value) { received = value; }
    std::vector<NeighborRecord> getNeighbours() const { return routes; }
    uint16_t sendPacket(uint16_t target, unsigned char *data, size_t size,
                        uint32_t, bool, DeliveryCallback done) {
        sent.push_back(Sent{target, std::vector<uint8_t>(data, data + size), done});
        return static_cast<uint16_t>(sent.size());
    }
    void loop() {}
};
