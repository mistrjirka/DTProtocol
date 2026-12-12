#include <BluetoothProtocol.h>
#include <DTPKDefinitions.h>

#include <array>
#include <cassert>
#include <cstring>

int main()
{
    uint8_t request[20] = {8,1,0,6,0,255};
    assert(validHotspotRequest(request,6));
    assert(!validHotspotRequest(nullptr,6));
    assert(!validHotspotRequest(request,5));
    request[5]=1;
    assert(!validHotspotRequest(request,6));
    request[3]=20;
    assert(validHotspotRequest(request,20));
    request[5]=0;
    assert(validHotspotRequest(request,20));
    request[5]=2;
    assert(!validHotspotRequest(request,20));
    request[5]=1;
    request[1]=0;
    assert(!validHotspotRequest(request,20));
    request[1]=1;
    request[0]=6;
    assert(!validHotspotRequest(request,20));
    static_assert(static_cast<uint8_t>(CRYST) == 0x40u);
    static_assert(static_cast<uint8_t>(SEQ_REQ) == 0x46u);
    static_assert(bleNotificationBytesForMtu(23) == 20u);
    static_assert(bleNotificationBytesForMtu(247) == 244u);
    static_assert(bleNotificationBytesForMtu(514) == 511u);
    static_assert(bleNotificationBytesForMtu(515) == 512u);
    static_assert(bleNotificationBytesForMtu(517) == 512u);
    static_assert(bleNotificationBytesForMtu(UINT16_MAX) == 512u);
    static_assert(maxBLEInboundPayloadForMtu(517) == 505u);
    static_assert(maxBLEInboundFragmentPayloadForMtu(517) == 501u);
    static_assert(maxBLEInboundPayloadForMtu(23) == 13u);
    static_assert(maxBLEInboundFragmentPayloadForMtu(23) == 9u);
    static_assert(maxBLEInboundPayloadPerNotification() == 237u);
    static_assert(maxBLEInboundFragmentPayload() == 233u);
    static_assert(maxBLENeighborsPerNotificationForMtu(23) == 2u);
    static_assert(maxBLENeighborsPerNotification() == 58u);
    assert(dtpkWireVersionSupported(static_cast<uint8_t>(DATA_SINGLE)));
    assert(!dtpkWireVersionSupported(0x01u));
    assert(!dtpkWireVersionSupported(0x31u));

    std::array<uint8_t, sizeof(BLEOutboundMessage) + 3> bytes{};
    BLEOutboundMessage *message =
        reinterpret_cast<BLEOutboundMessage *>(bytes.data());
    message->header.type = BLE_MSG_TYPE_OUTBOUND;
    message->header.messageId = 42;
    message->header.length = bytes.size();
    message->recipientId = 7;
    message->data[0] = 'a';
    message->data[1] = 'b';
    message->data[2] = 'c';

    BLEOutboundView view;
    assert(parseBLEOutboundMessage(bytes.data(), bytes.size(), 16, view));
    assert(view.header.messageId == 42);
    assert(view.recipientId == 7);
    assert(view.payloadSize == 3);
    assert(std::memcmp(view.payload, "abc", 3) == 0);

    message->header.length = static_cast<uint16_t>(bytes.size() - 1);
    assert(!parseBLEOutboundMessage(bytes.data(), bytes.size(), 16, view));
    message->header.length = bytes.size();
    message->recipientId = 0;
    assert(!parseBLEOutboundMessage(bytes.data(), bytes.size(), 16, view));
    message->recipientId = 7;
    assert(!parseBLEOutboundMessage(bytes.data(), bytes.size(), 2, view));
    return 0;
}
