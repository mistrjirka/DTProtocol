#include <bluetooth.h>
#include <cassert>
#include <cstring>
#include <iostream>
#include <string>

static Bluetooth *gateway;
static BLECharacteristic *messages;
static DTPK *dtpk;

static void tick(uint32_t delta = 31) {
    ble_test::now += delta;
    gateway->loop();
}
static std::vector<uint8_t> outbound(uint16_t id, const std::string &text) {
    std::vector<uint8_t> value(sizeof(BLEOutboundMessage) + text.size());
    BLEOutboundMessage *message = reinterpret_cast<BLEOutboundMessage *>(value.data());
    message->header = BLEMessageHeader{BLE_MSG_TYPE_OUTBOUND, id, static_cast<uint16_t>(value.size())};
    message->recipientId = 42;
    memcpy(message->data, text.data(), text.size());
    return value;
}
static void connect(bool subscribe = true) {
    BLEDevice::server.connect();
    messages->subscribe(subscribe);
    tick();
    messages->notifications.clear();
}
static std::vector<BLEAckMessage> acknowledgments() {
    std::vector<BLEAckMessage> result;
    for (const auto &frame : messages->notifications) {
        if (frame.size() == sizeof(BLEAckMessage) && frame[0] == BLE_MSG_TYPE_ACK) {
            BLEAckMessage ack{};
            memcpy(&ack, frame.data(), sizeof(ack));
            result.push_back(ack);
        }
    }
    return result;
}
static void lateResultCannotAcknowledgeNewSession() {
    connect();
    messages->write(outbound(7, "old"));
    tick();
    assert(dtpk->sent.size() == 1);
    auto oldResult = dtpk->sent[0].done;
    BLEDevice::server.disconnect();
    BLEDevice::server.connect();
    messages->write(outbound(7, "new"));
    // A real completion can happen after the callback task saw reconnect but
    // before Bluetooth::loop has applied its new session.
    oldResult(1, 1);
    tick();
    assert(dtpk->sent.size() == 2);
    assert(std::string(dtpk->sent[1].bytes.begin(), dtpk->sent[1].bytes.end()) == "new");
    messages->notifications.clear();
    oldResult(1, 2);
    tick();
    assert(acknowledgments().empty());
    dtpk->sent[1].done(1, 3);
    tick();
    auto acks = acknowledgments();
    assert(acks.size() == 1 && acks[0].originalMessageId == 7 && acks[0].ping == 3);
}
static void coalescedReconnectClearsOldTraffic() {
    connect(false);
    const uint8_t secret[] = {'s', 'e', 'c', 'r', 'e', 't'};
    gateway->sendInboundMessage(9, secret, sizeof(secret));
    gateway->sendAckMessage(9, true, 9);
    messages->write(outbound(1, "old"));
    BLEDevice::server.disconnect();
    BLEDevice::server.connect();
    messages->write(outbound(2, "new"));
    messages->subscribe();
    tick();
    tick();
    assert(dtpk->sent.size() == 1);
    assert(std::string(dtpk->sent[0].bytes.begin(), dtpk->sent[0].bytes.end()) == "new");
    for (const auto &frame : messages->notifications) {
        assert(frame[0] != BLE_MSG_TYPE_ACK);
        assert(frame[0] != BLE_MSG_TYPE_INBOUND);
        assert(frame[0] != BLE_MSG_TYPE_INBOUND_FRAGMENT);
    }
}
static void failedCleanupCannotSubmitDisconnectedWrite() {
    connect(false);
    messages->write(outbound(1, "stale"));
    BLEDevice::server.disconnect();
    ble_test::failedMutexTakes = 1;
    tick();
    assert(dtpk->sent.empty());
    // Retry cleanup on an otherwise unchanged disconnected state.
    tick();
    connect();
    tick();
    assert(dtpk->sent.empty());
}
static void oldQueueAndErrorsDoNotBlockNewWrites() {
    connect(false);
    messages->write(outbound(1, "old one"));
    messages->write(outbound(2, "old two"));
    messages->write(outbound(3, "old overflow"));
    BLEDevice::server.disconnect();
    BLEDevice::server.connect();
    // Admission must remove old entries even before the owner has run.
    messages->write(outbound(3, "new"));
    messages->subscribe();
    tick();
    tick();
    assert(dtpk->sent.size() == 1);
    assert(std::string(dtpk->sent[0].bytes.begin(), dtpk->sent[0].bytes.end()) == "new");
    assert(acknowledgments().empty());
}
static void disconnectedInboundIsNotDeliveredToNextPhone() {
    const uint8_t privateMessage[] = {1, 2, 3};
    gateway->sendInboundMessage(8, privateMessage, sizeof(privateMessage));
    BLEDevice::server.connect();
    messages->subscribe();
    tick();
    for (const auto &frame : messages->notifications) {
        assert(frame[0] != BLE_MSG_TYPE_INBOUND);
        assert(frame[0] != BLE_MSG_TYPE_INBOUND_FRAGMENT);
    }
}
static void defaultMtuFragmentsProductionNotifications() {
    connect();
    std::vector<uint8_t> payload(35);
    for (size_t i = 0; i < payload.size(); ++i) payload[i] = static_cast<uint8_t>(i);
    gateway->sendInboundMessage(11, payload.data(), payload.size());
    for (int i = 0; i < 10; ++i) tick();
    std::vector<uint8_t> reassembled;
    uint16_t logicalId = 0;
    for (const auto &frame : messages->notifications) {
        assert(frame.size() <= 20);
        if (frame[0] != BLE_MSG_TYPE_INBOUND_FRAGMENT) continue;
        const auto *fragment = reinterpret_cast<const BLEInboundFragmentMessage *>(frame.data());
        if (!logicalId) logicalId = fragment->header.messageId;
        assert(fragment->header.messageId == logicalId);
        assert(fragment->header.length == frame.size());
        assert(fragment->senderId == 11 && fragment->totalLength == payload.size());
        assert(fragment->offset == reassembled.size());
        reassembled.insert(reassembled.end(), frame.begin() + sizeof(BLEInboundFragmentMessage), frame.end());
    }
    assert(reassembled == payload);
}
static void notificationsWaitForCccd() {
    connect(false);
    messages->write(outbound(17, "hello"));
    tick();
    assert(dtpk->sent.size() == 1);
    dtpk->sent[0].done(1, 123);
    tick();
    assert(messages->notifications.empty());
    messages->subscribe();
    tick();
    auto acks = acknowledgments();
    assert(acks.size() == 1 && acks[0].originalMessageId == 17);
}
static void largeRouteSnapshotSurvivesPeriodicRefresh() {
    for (uint16_t id = 1; id <= 400; ++id)
        dtpk->routes.push_back(NeighborRecord{id, 1});
    connect(false);
    messages->subscribe();
    // Two entries per 23-byte-MTU notification: 400 routes need > 6 seconds,
    // longer than the 5-second periodic update interval.
    for (int i = 0; i < 210; ++i) tick();
    size_t expectedOffset = 0;
    bool complete = false;
    for (const auto &frame : messages->notifications) {
        if (frame[0] != BLE_MSG_TYPE_NEIGHBORS || complete) continue;
        const auto *page = reinterpret_cast<const BLENeighborsMessage *>(frame.data());
        assert(page->totalCount == 400 && page->offset == expectedOffset);
        assert(page->count == 2 && frame.size() <= 20);
        for (size_t i = 0; i < page->count; ++i)
            assert(page->neighbors[i].id == expectedOffset + i + 1);
        expectedOffset += page->count;
        complete = expectedOffset == 400;
    }
    assert(complete);
}
static void routeRefreshKeepsLatestPendingUpdate() {
    dtpk->routes = {{1, 1}, {2, 1}, {3, 1}, {4, 1}};
    connect(false);
    messages->subscribe();
    tick(); // First two routes of the four-entry snapshot.
    dtpk->routes = {{99, 2}};
    gateway->sendNeighborsUpdate();
    dtpk->routes = {{100, 3}};
    gateway->sendNeighborsUpdate();
    tick(); // Finish the old snapshot, despite pending changes.
    tick(); // Then send the latest table, not intermediate table 99.
    assert(messages->notifications.size() == 3);
    const auto *first = reinterpret_cast<const BLENeighborsMessage *>(messages->notifications[0].data());
    const auto *last = reinterpret_cast<const BLENeighborsMessage *>(messages->notifications[1].data());
    const auto *fresh = reinterpret_cast<const BLENeighborsMessage *>(messages->notifications[2].data());
    assert(first->totalCount == 4 && first->offset == 0 && first->count == 2);
    assert(last->totalCount == 4 && last->offset == 2 && last->count == 2);
    assert(last->neighbors[0].id == 3 && last->neighbors[1].id == 4);
    assert(fresh->totalCount == 1 && fresh->offset == 0 && fresh->count == 1);
    assert(fresh->neighbors[0].id == 100 && fresh->neighbors[0].distance == 3);
}
static void highMtuRespectsAttributeMaximum() {
    BLEDevice::server.mtu = 517;
    connect();
    std::vector<uint8_t> shortPayload(505, 42);
    std::vector<uint8_t> longPayload(506, 17);
    gateway->sendInboundMessage(11, shortPayload.data(), shortPayload.size());
    gateway->sendInboundMessage(12, longPayload.data(), longPayload.size());
    for (int i = 0; i < 8; ++i) tick();
    size_t shortMessages = 0;
    std::vector<uint8_t> reassembled;
    for (const auto &frame : messages->notifications) {
        assert(frame.size() <= 512);
        if (frame[0] == BLE_MSG_TYPE_INBOUND) {
            const auto *message = reinterpret_cast<const BLEInboundMessage *>(frame.data());
            assert(message->senderId == 11 && frame.size() == 512);
            assert(memcmp(message->data, shortPayload.data(), shortPayload.size()) == 0);
            ++shortMessages;
        } else if (frame[0] == BLE_MSG_TYPE_INBOUND_FRAGMENT) {
            const auto *fragment = reinterpret_cast<const BLEInboundFragmentMessage *>(frame.data());
            assert(fragment->senderId == 12 && fragment->totalLength == 506);
            assert(fragment->offset == reassembled.size());
            reassembled.insert(reassembled.end(), frame.begin() + sizeof(BLEInboundFragmentMessage), frame.end());
        }
    }
    assert(shortMessages == 1 && reassembled == longPayload);
}
int main(int argc, char **argv) {
    assert(argc == 2);
    gateway = Bluetooth::getInstance();
    dtpk = DTPK::getInstance();
    assert(gateway->setup());
    messages = BLEDevice::server.getService()->getCharacteristic(MSG_CHAR_UUID);
    const std::string scenario = argv[1];
    if (scenario == "late-result") lateResultCannotAcknowledgeNewSession();
    else if (scenario == "coalesced-reconnect") coalescedReconnectClearsOldTraffic();
    else if (scenario == "cleanup-contention") failedCleanupCannotSubmitDisconnectedWrite();
    else if (scenario == "old-admission") oldQueueAndErrorsDoNotBlockNewWrites();
    else if (scenario == "offline-inbound") disconnectedInboundIsNotDeliveredToNextPhone();
    else if (scenario == "default-mtu") defaultMtuFragmentsProductionNotifications();
    else if (scenario == "cccd") notificationsWaitForCccd();
    else if (scenario == "large-routes") largeRouteSnapshotSurvivesPeriodicRefresh();
    else if (scenario == "route-refresh") routeRefreshKeepsLatestPendingUpdate();
    else if (scenario == "attribute-limit") highMtuRespectsAttributeMaximum();
    else if (scenario == "role") {
        connect();
        auto check = [](uint8_t command, uint8_t expected) {
            messages->notifications.clear();
            messages->write({6, 42, 1, 6, 0, command});
            tick();
            assert(messages->notifications.size() == 1);
            assert(messages->notifications.front() == std::vector<uint8_t>({7, 42, 1, 6, 0, expected}));
        };
        check(255, 0);
        check(1, 1);
        BLEDevice::server.disconnect();
        connect();
        check(255, 1);
        messages->write({6, 43, 1, 6, 0, 3});
        tick();
        assert(acknowledgments().size() == 1 && !acknowledgments()[0].success);
        check(255, 1);
        check(0, 0);
        assert(dtpk->sent.empty());
    }
    else return 2;
    std::cout << "production BLE contract passed: " << scenario << '\n';
}
