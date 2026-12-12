#include "host/host_runtime.h"
#include <lcmm.h>
#include <mac.h>

#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <limits>

int main(int argc, char **argv) {
    hostsim::reset(1, 123);
    MAC::initialize(1);

    int deliveries = 0;
    LCMM::initialize(
        [&](LCMMPacketDataReceive *packet, uint32_t) {
            ++deliveries;
            std::free(packet);
        },
        [](uint16_t, bool) {});

    LCMM *lcmm = LCMM::getInstance();
    assert(lcmm != nullptr);

    unsigned char payload[] = {0x11, 0x22, 0x33, 0x44};

    // A regulatory/carrier denial is not an RF failure. The owner keeps the
    // payload and retries later, so no failure callback may be emitted here.
    int transientCallbacks = 0;
    hostsim::set_next_send_result(MAC_SEND_DUTY_CYCLE, 0);
    const uint16_t transientId = lcmm->sendPacketSingle(
        true,
        2,
        payload,
        sizeof(payload),
        [&](uint16_t, bool) { ++transientCallbacks; },
        1000,
        3);
    assert(transientId == 0);
    assert(transientCallbacks == 0);
    assert(lcmm->getLastSendResult() == MAC_SEND_DUTY_CYCLE);
    assert(!lcmm->isSending());

    // A genuine radio error is fatal for this submission and must be surfaced
    // immediately rather than retried forever as if it were channel contention.
    int fatalCallbacks = 0;
    bool fatalSuccess = true;
    hostsim::set_next_send_result(MAC_SEND_RADIO_ERROR, 0);
    const uint16_t fatalId = lcmm->sendPacketSingle(
        true,
        2,
        payload,
        sizeof(payload),
        [&](uint16_t, bool success) {
            ++fatalCallbacks;
            fatalSuccess = success;
        },
        1000,
        3);
    assert(fatalId == 0);
    assert(fatalCallbacks == 1);
    assert(!fatalSuccess);
    assert(lcmm->getLastSendResult() == MAC_SEND_RADIO_ERROR);
    assert(!lcmm->isSending());

    // Start one real reliable LCMM transmission and deliberately never inject
    // its link ACK. This drives timeoutHandler() and verifies that a transient
    // denial during a retry preserves the pending send/retry budget.
    int retryCallbacks = 0;
    bool retrySuccess = true;
    const uint16_t id = lcmm->sendPacketSingle(
        true,
        2,
        payload,
        sizeof(payload),
        [&](uint16_t, bool success) {
            ++retryCallbacks;
            retrySuccess = success;
        },
        100,
        3);
    assert(id != 0);
    assert(lcmm->isSending());

    hostsim::TxFrame frame{};
    assert(hostsim::pop_tx(frame));
    hostsim::phy_done(frame.token);

    // Advance beyond DATA airtime + ACK timeout. The first retry is denied by
    // duty policy; LCMM should remain pending and should not notify the caller.
    hostsim::set_time_ms(10'000);
    hostsim::set_next_send_result(MAC_SEND_DUTY_CYCLE, 100);
    lcmm->loop();
    assert(lcmm->isSending());
    assert(retryCallbacks == 0);
    assert(lcmm->getLastSendResult() == MAC_SEND_DUTY_CYCLE);
    assert(MAC::getInstance()->getTransmitWaitMs() == 100);

    // When that wait expires, make the next retry fail fatally. It must now
    // terminate exactly once rather than preserving the pending state forever.
    hostsim::set_time_ms(10'101);
    hostsim::set_next_send_result(MAC_SEND_RADIO_ERROR, 0);
    lcmm->loop();
    assert(!lcmm->isSending());
    assert(retryCallbacks == 1);
    assert(!retrySuccess);
    assert(lcmm->getLastSendResult() == MAC_SEND_RADIO_ERROR);

    // Retry timing is based on unsigned millis() deltas. Verify that a reliable
    // send waiting for its link ACK terminates exactly once across the 32-bit
    // Arduino clock wrap instead of hanging for another 49 days.
    hostsim::set_time_ms(0xfffffff0ULL);
    int wrapCallbacks = 0;
    bool wrapSuccess = true;
    const uint16_t wrapId = lcmm->sendPacketSingle(
        true,
        2,
        payload,
        sizeof(payload),
        [&](uint16_t, bool success) {
            ++wrapCallbacks;
            wrapSuccess = success;
        },
        100,
        1);
    assert(wrapId != 0);
    assert(hostsim::pop_tx(frame));
    hostsim::phy_done(frame.token);
    hostsim::set_time_ms(0x1'0000'0000ULL + 10'000ULL);
    lcmm->loop();
    assert(!lcmm->isSending());
    assert(wrapCallbacks == 1);
    assert(!wrapSuccess);

    // Oversized LCMM payloads must fail synchronously and leave no hidden
    // sender state behind. This is an application-visible configuration error,
    // not something that retries can repair.
    {
        bool callbackCalled = false;
        bool callbackSuccess = true;
        unsigned char oversized[DATASIZE_LCMM + 1u] = {};
        const uint16_t oversizedId = LCMM::getInstance()->sendPacketSingle(
            true,
            2,
            oversized,
            static_cast<uint8_t>(sizeof(oversized)),
            [&callbackCalled, &callbackSuccess](uint16_t, bool success) {
                callbackCalled = true;
                callbackSuccess = success;
            },
            3000,
            3);
        assert(oversizedId == 0);
        assert(callbackCalled);
        assert(!callbackSuccess);
        assert(LCMM::getInstance()->getLastSendResult() == MAC_SEND_TOO_LARGE);
        assert(!LCMM::getInstance()->isSending());
    }


    const auto runCase = [argc, argv](const char *name) {
        return argc == 1 || std::strcmp(argv[1], name) == 0;
    };
    const auto ackBytes = [](uint16_t packetId) {
        return std::vector<uint8_t>{PACKET_TYPE_ACK,
            static_cast<uint8_t>(packetId),
            static_cast<uint8_t>(packetId >> 8u)};
    };

    if (runCase("ack-shape")) {
        hostsim::reset(1, 123);
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            true, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) { assert(success); ++callbacks; },
            100, 1);
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        auto malformed = ackBytes(sent);
        malformed.push_back(0x55);
        assert(hostsim::inject_frame(2, 1, malformed));
        assert(callbacks == 0 && lcmm->isSending());
        assert(hostsim::inject_frame(2, 1, ackBytes(sent)));
        assert(callbacks == 1 && !lcmm->isSending());
    }

    if (runCase("ack-chain")) {
        hostsim::reset(1, 123);
        uint16_t chainedId = 0;
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            true, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) {
                assert(success);
                ++callbacks;
                chainedId = lcmm->sendPacketSingle(
                    false, 2, payload, sizeof(payload),
                    [&](uint16_t, bool ok) { assert(ok); ++callbacks; });
            }, 100, 1);
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        assert(hostsim::inject_frame(2, 1, ackBytes(sent)));
        assert(chainedId != 0 && callbacks == 1);
        assert(hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        assert(callbacks == 2 && !lcmm->isSending());
    }

    if (runCase("noack-chain")) {
        hostsim::reset(1, 123);
        uint16_t chainedId = 0;
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            false, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) {
                assert(success);
                ++callbacks;
                chainedId = lcmm->sendPacketSingle(
                    false, 2, payload, sizeof(payload),
                    [&](uint16_t, bool ok) { assert(ok); ++callbacks; });
            });
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        assert(chainedId != 0 && callbacks == 1);
        assert(hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        assert(callbacks == 2 && !lcmm->isSending());
    }

    if (runCase("timeout-chain")) {
        hostsim::reset(1, 123);
        uint16_t chainedId = 0;
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            true, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) {
                assert(!success);
                ++callbacks;
                chainedId = lcmm->sendPacketSingle(
                    false, 2, payload, sizeof(payload),
                    [&](uint16_t, bool ok) { assert(ok); ++callbacks; });
            }, 100, 1);
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        hostsim::set_time_ms(10000);
        lcmm->loop();
        assert(chainedId != 0 && callbacks == 1);
        assert(hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        assert(callbacks == 2 && !lcmm->isSending());
    }

    if (runCase("large-timeout")) {
        hostsim::reset(1, 123);
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            true, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) { assert(success); ++callbacks; },
            UINT32_MAX, 2);
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        hostsim::set_time_ms(static_cast<uint32_t>(std::numeric_limits<int>::max()));
        lcmm->loop();
        assert(callbacks == 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        hostsim::set_time_ms(static_cast<uint64_t>(std::numeric_limits<int>::max()) + 1000u);
        lcmm->loop();
        assert(callbacks == 0 && lcmm->isSending());
        assert(hostsim::inject_frame(2, 1, ackBytes(sent)));
        assert(callbacks == 1 && !lcmm->isSending());
    }

    if (runCase("send-clock-wrap")) {
        hostsim::reset(1, 123);
        hostsim::set_time_ms(0xfffffff0ULL);
        hostsim::set_next_send_elapsed_ms(32);
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            true, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) { assert(!success); ++callbacks; },
            100, 1);
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        hostsim::set_time_ms(0x100000000ULL + 10000u);
        lcmm->loop();
        assert(callbacks == 1 && !lcmm->isSending());
    }

    if (runCase("long-loop-gap")) {
        hostsim::reset(1, 123);
        int callbacks = 0;
        const uint16_t sent = lcmm->sendPacketSingle(
            true, 2, payload, sizeof(payload),
            [&](uint16_t, bool success) { assert(!success); ++callbacks; },
            100, 1);
        assert(sent != 0 && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        hostsim::set_time_ms(3000000000ULL);
        lcmm->loop();
        assert(callbacks == 1 && !lcmm->isSending());
    }

    if (runCase("deferred-ack")) {
        hostsim::reset(1, 123);
        const auto inbound = [](uint16_t peer, uint8_t id) {
            assert(hostsim::inject_frame(peer, 1, {PACKET_TYPE_DATA_ACK, id, 0x31, 0xaa}));
        };
        const auto expectAck = [&](uint16_t peer, uint8_t id) {
            assert(hostsim::pop_tx(frame));
            assert(frame.target == peer && frame.payload == ackBytes(0x3100u + id));
            assert(lcmm->isSending());
            hostsim::phy_done(frame.token);
        };
        // Default queues transient denials without an explicit opt-in.
        hostsim::set_next_send_result(MAC_SEND_DUTY_CYCLE, 10);
        inbound(2, 1);
        lcmm->loop();
        assert(!hostsim::pop_tx(frame));
        hostsim::set_time_ms(10);
        lcmm->loop();
        expectAck(2, 1);
        hostsim::reset(1, 123);
        lcmm->setDeferredLinkAcks(false);
        // Disabled profile preserves the historical retry-only behavior.
        const int initial = deliveries;
        hostsim::set_next_send_result(MAC_SEND_DUTY_CYCLE, 10);
        inbound(2, 1);
        hostsim::set_time_ms(10);
        lcmm->loop();
        assert(deliveries == initial + 1 && !hostsim::pop_tx(frame));
        lcmm->setDeferredLinkAcks(true);

        // A denied link ACK never blocks delivery. Coalesce only equal pairs.
        for (auto peer : {2, 2, 3, 4, 5, 6}) {
            hostsim::set_next_send_result(MAC_SEND_DUTY_CYCLE, 50);
            inbound(static_cast<uint16_t>(peer), 7);
            lcmm->loop();
        }
        assert(deliveries == initial + 7 && !hostsim::pop_tx(frame));
        hostsim::set_time_ms(60);
        hostsim::set_next_send_result(MAC_SEND_CHANNEL_BUSY_TIMEOUT, 0);
        lcmm->loop();
        assert(!hostsim::pop_tx(frame));
        hostsim::set_time_ms(70);
        for (uint16_t peer = 2; peer <= 5; ++peer) {
            lcmm->loop();
            expectAck(peer, 7);
        }
        lcmm->loop();
        assert(!hostsim::pop_tx(frame) && !lcmm->isSending());

        // No stale debt after a duplicate succeeds or after a fatal denial.
        hostsim::set_next_send_result(MAC_SEND_BUSY);
        inbound(2, 8);
        inbound(2, 8);
        expectAck(2, 8);
        lcmm->loop();
        lcmm->loop();
        assert(!hostsim::pop_tx(frame));
        hostsim::set_next_send_result(MAC_SEND_RADIO_ERROR);
        inbound(2, 9);
        lcmm->loop();
        assert(!hostsim::pop_tx(frame));

        // Expiry survives millis wrap, including a duplicate near expiry.
        hostsim::set_time_ms(0xfffffff0ULL);
        hostsim::set_next_send_result(MAC_SEND_DUTY_CYCLE, 2600);
        inbound(2, 10);
        hostsim::set_time_ms(0xfffffff0ULL + 2500);
        hostsim::set_next_send_result(MAC_SEND_BUSY, 100);
        inbound(2, 10);
        hostsim::set_time_ms(0xfffffff0ULL + 2600);
        lcmm->loop();
        lcmm->loop();
        assert(!hostsim::pop_tx(frame));

        // While waiting for our ACK we can repay a different peer. Neither
        // a timer nor the other peer may finish our original transaction.
        hostsim::reset(1, 123);
        int callbacks = 0;
        const auto sent = lcmm->sendPacketSingle(true, 2, payload, sizeof(payload),
            [&](uint16_t token, bool ok) { assert(ok && token); ++callbacks; }, 3000, 1);
        assert(sent && hostsim::pop_tx(frame));
        hostsim::phy_done(frame.token);
        hostsim::set_next_send_result(MAC_SEND_BUSY, 15);
        inbound(3, 11);
        lcmm->loop();
        hostsim::set_time_ms(15);
        lcmm->loop();
        expectAck(3, 11);
        assert(hostsim::inject_frame(3, 1, ackBytes(sent)));
        assert(callbacks == 0 && lcmm->isSending());
        assert(hostsim::inject_frame(2, 1, ackBytes(sent)));
        assert(callbacks == 1 && !lcmm->isSending());
        lcmm->setDeferredLinkAcks(false);
    }

    return 0;
}
