#include "mathextension.h"
#include <DTPK.h>

#include <algorithm>
#include <cstring>

std::vector<NeighborRecord> DTPK::getNeighbours()
{
    auto routes = _crystDatabase.getListOfNeighbours();
    for (auto &entry : routes)
    {
        RoutingRecord route{};
        if (avoidHop(entry.from, entry.id) &&
            getRouteDetails(entry.id, route))
        {
            entry.from = route.router;
            entry.distance = route.distance;
        }
    }
    return routes;
}

bool DTPK::getRouteDetails(
    uint16_t destination,
    RoutingRecord &result) const
{
    const RoutingRecord *route = _crystDatabase.getRouting(destination);
    if (!route)
        return false;
    if (avoidHop(route->router, destination) &&
        _crystDatabase.getFeasibleAlternateRoute(destination, route->router, result))
        return true;
    result = *route;
    return true;
}

void DTPK::controlDeamon()
{
    const uint32_t elapsed = _currentTime - _lastTick;

    _helloRemaining =
        elapsed >= static_cast<uint32_t>(std::max<int32_t>(_helloRemaining, 0))
            ? 0
            : _helloRemaining - static_cast<int32_t>(elapsed);
    if (_helloRemaining <= 0)
    {
        sendHello();
        const uint32_t helloPeriod = effectiveHelloPeriodMs();
        const uint32_t helloJitter = helloPeriod / 5u;
        const long low = static_cast<long>(helloPeriod - helloJitter);
        // Mobile nodes keep random phase but never exceed their advertised
        // maximum gap. Static nodes retain the previous symmetric ±20% jitter.
        const long high = static_cast<long>(
            helloPeriod + (_mobileHint ? 0u : helloJitter) + 1u);
        _helloRemaining = static_cast<int32_t>(random(low, high));
    }

    _maintenanceRemaining =
        elapsed >= static_cast<uint32_t>(
                       std::max<int32_t>(_maintenanceRemaining, 0))
            ? 0
            : _maintenanceRemaining - static_cast<int32_t>(elapsed);
    if (_maintenanceRemaining <= 0)
    {
        expireNeighbours();
        expireAssemblies();
        expireReverseBreadcrumbs();
        processSequenceRequests();
        retrySequenceRequests();
        maintainFragmentAssemblies();
        _maintenanceRemaining = static_cast<int32_t>(MAINTENANCE_PERIOD_MS);
    }

    if (_crystRemaining >= 0)
    {
        _crystRemaining =
            elapsed >= static_cast<uint32_t>(_crystRemaining)
                ? 0
                : _crystRemaining - static_cast<int32_t>(elapsed);

        if (_crystRemaining == 0)
        {
            _crystRemaining = -1;
            queueCrystSnapshot();
        }
    }
}

void DTPK::loop()
{
    // Service the radio/link layer first. A completed LCMM link ACK can release
    // a received DTPK frame, which receivingDeamon() then processes in this same
    // firmware turn before any unrelated queued transmission is started.
    LCMM::getInstance()->loop();
    _currentTime = millis();

    receivingDeamon();
    // Complete end-to-end transactions and apply any deferred local generation
    // before queued DATA is eligible for transmission. This also makes ACK
    // callbacks safely reentrant.
    timeoutDeamon();
    if (_roaming & (HOLD_UNROUTED | INCLUDE_QUEUE_TIME))
        expireHeld();
    applyPendingOriginSequence();
    scheduleSingleRetries();
    pumpMultipartSend();
    sendingDeamon();
    controlDeamon();

    _lastTick = _currentTime;
}

bool DTPK::canHold(uint16_t target, size_t size, int32_t timeout, bool confirmed) const
{
    if (!confirmed || target == BROADCAST || target == MAC::getInstance()->getId() ||
        !size || size > maximumSinglePayloadSize() || timeout <= 0)
        return false;
    size_t held = 0;
    for (const auto &request : _packetRequests)
        if (request.queueClass == TX_WAIT_ROUTE && ++held >= MAX_HELD)
            return false;
    return true;
}

void DTPK::expireHeld()
{
    // Includes initially routed singles delayed behind other transactions.
    // Finish erasing before application callbacks can re-enter sendPacket().
    std::vector<PacketAckCallback> expired;
    for (auto it = _packetRequests.begin(); it != _packetRequests.end();)
    {
        if (!awaitsRoute(it->queueClass) ||
            uint32_t(_currentTime - it->admittedAt) < uint32_t(it->timeout))
        {
            ++it;
            continue;
        }
        if (it->callback)
            expired.push_back(std::move(it->callback));
        free(it->packet);
        it = _packetRequests.erase(it);
    }
    for (auto &callback : expired)
        callback(0, 0);
}

uint16_t DTPK::sendPacket(
    uint16_t target,
    unsigned char *payload,
    size_t size,
    int32_t timeout,
    bool dtpkAck,
    PacketAckCallback callback)
{
    return sendPacketWithFlags(
        target,
        payload,
        size,
        timeout,
        DTPK_FLAG_NONE,
        dtpkAck,
        callback);
}

uint16_t DTPK::sendPacketWithFlags(
    uint16_t target,
    unsigned char *payload,
    size_t size,
    int32_t timeout,
    uint8_t applicationFlags,
    bool dtpkAck,
    PacketAckCallback callback,
    bool directBestEffort)
{
    _currentTime = millis();
    RoutingRecord routing{};
    bool reversePath = false;
    const bool routed = resolveRoute(target, 256u, routing, reversePath);
    if ((size > 0 && !payload) || size > maximumMessageSize() ||
        (!routed && (!(_roaming & HOLD_UNROUTED) || !canHold(target, size, timeout, dtpkAck))))
    {
        if (callback)
            callback(0, 0);
        return 0;
    }
    if (pendingLocalApplicationTransactions() >=
        static_cast<size_t>(DTPK_MAX_LOCAL_PENDING_MESSAGES))
    {
        // Fail synchronously and visibly before compression or payload
        // allocation. Protocol control, relayed DATA and response traffic do
        // not pass through this local-application admission gate.
        if (callback)
            callback(0, 0);
        return 0;
    }

    uint8_t *compressed = nullptr;
    size_t transmittedSize = size;
    const uint8_t *transmittedPayload = payload;
    uint8_t payloadFlags = static_cast<uint8_t>(
        applicationFlags & DTPK_APPLICATION_FLAGS_MASK);
    if (dtpkAck)
        payloadFlags = static_cast<uint8_t>(
            payloadFlags | DTPK_FLAG_E2E_ACK_REQUESTED);
    if (tryCompressPayload(payload, size, compressed, transmittedSize))
    {
        transmittedPayload = compressed;
        payloadFlags = static_cast<uint8_t>(
            payloadFlags | DTPK_FLAG_COMPRESSED);
    }
    else
    {
        transmittedSize = size;
    }

    if (transmittedSize <= maximumSinglePayloadSize())
    {
        const size_t wireSize = sizeof(DTPKPacketGeneric) + transmittedSize;
        DTPKPacketGeneric *packet =
            static_cast<DTPKPacketGeneric *>(malloc(wireSize));
        if (!packet)
        {
            if (compressed)
                free(compressed);
            if (callback)
                callback(0, 0);
            return 0;
        }

        const uint16_t id = nextPacketId();
        packet->type = DATA_SINGLE;
        packet->id = id;
        packet->sourceSequence = _originSequence;
        packet->originalSender = MAC::getInstance()->getId();
        packet->finalTarget = target;
        packet->flags = payloadFlags;
        // Hop limit measures distance travelled from this packet's source,
        // not the length of the selected route to its destination. A packet
        // sent through a reverse breadcrumb is still a new source packet.
        packet->hopLimit = DTPK_DEFAULT_HOP_LIMIT;
        if (transmittedSize > 0)
            memcpy(packet->data, transmittedPayload, transmittedSize);
        if (compressed)
            free(compressed);

        rememberData(packet->originalSender, packet->sourceSequence, id);
        addPacketToSendingQueue(
            reinterpret_cast<DTPKPacketUnknown *>(packet),
            wireSize,
            routed ? routing.router : target,
            timeout,
            0,
            !directBestEffort || dtpkAck || !routed || routing.router != target,
            dtpkAck,
            callback);
        if (!routed || ((_roaming & INCLUDE_QUEUE_TIME) && dtpkAck && timeout > 0))
        {
            auto &held = _packetRequests.back();
            held.queueClass = routed ? TX_DEADLINE : TX_WAIT_ROUTE;
            held.admittedAt = _currentTime;
        }
        return id;
    }

    // Keep one source-side multipart message in flight. This bounds RAM and
    // makes selective retransmission deterministic while ordinary small packets
    // may remain queued behind the existing E2E gate.
    if (_multipartSend.active)
    {
        if (compressed)
            free(compressed);
        if (callback)
            callback(0, 0);
        return 0;
    }
    const uint8_t count = fragmentCountForSize(transmittedSize);
    if (count == 0 || transmittedSize > UINT16_MAX)
    {
        if (compressed)
            free(compressed);
        if (callback)
            callback(0, 0);
        return 0;
    }

    uint8_t *copy = compressed;
    if (!copy)
    {
        copy = static_cast<uint8_t *>(malloc(transmittedSize));
        if (!copy)
        {
            if (callback)
                callback(0, 0);
            return 0;
        }
        memcpy(copy, payload, transmittedSize);
    }

    const uint16_t id = nextPacketId();
    _multipartSend.active = true;
    _multipartSend.id = id;
    _multipartSend.sourceSequence = _originSequence;
    _multipartSend.target = target;
    _multipartSend.totalSize = static_cast<uint16_t>(transmittedSize);
    _multipartSend.flags = static_cast<uint8_t>(
        payloadFlags & static_cast<uint8_t>(
            DTPK_FLAG_COMPRESSED | DTPK_APPLICATION_FLAGS_MASK));
    _multipartSend.fragmentCount = count;
    _multipartSend.nextInitialFragment = 0;
    _multipartSend.nextQueryAt = _currentTime + FRAGMENT_QUERY_INTERVAL_MS;
    _multipartSend.nextQueryId = 1;
    _multipartSend.lastStatusQueryId = UINT16_MAX;
    _multipartSend.payload = copy;
    _multipartSend.retransmit.fill(0);

    const uint64_t routeHops = std::max<uint64_t>(1u, routing.distance);
    // Source fragments are serialized by LCMM. Relays pipeline the stream, so
    // route distance contributes fill/drain and ACK latency rather than
    // multiplying every fragment. Include one complete selective-repair round.
    const uint64_t minimumTimeout =
        15000ull + FRAGMENT_QUERY_INTERVAL_MS +
        (static_cast<uint64_t>(count) + 1ull) *
            FRAGMENT_SOURCE_HOP_BUDGET_MS +
        (routeHops * 2ull + 1ull) * FRAGMENT_RELAY_HOP_BUDGET_MS;
    const uint32_t requested = timeout > 0 ? static_cast<uint32_t>(timeout) : 1u;
    const uint32_t effectiveTimeout = static_cast<uint32_t>(std::min<uint64_t>(
        std::max<uint64_t>(requested, minimumTimeout),
        static_cast<uint64_t>(0x7fffffffu)));

    DTPKPacketWaiting waiting{};
    waiting.id = id;
    waiting.sourceSequence = _originSequence;
    waiting.target = target;
    waiting.timeLeft = static_cast<int32_t>(effectiveTimeout);
    waiting.timeout = effectiveTimeout;
    waiting.gotAck = false;
    waiting.success = false;
    // Internal ACK/status is always required for selective repair, but preserve
    // the public no-E2E-ACK behavior by suppressing a success callback when the
    // caller did not request one.
    waiting.callback = dtpkAck ? callback : nullptr;
    _packetWaiting.push_back(waiting);
    pumpMultipartSend();
    return id;
}

void DTPK::receivePacket(LCMMPacketDataReceive *packet, uint32_t size)
{
    DTPK *self = DTPK::getInstance();
    if (!packet || !self)
    {
        free(packet);
        return;
    }
    if (size < sizeof(LCMMDataHeader) + sizeof(DTPKPacketUnknown))
    {
        free(packet);
        return;
    }

    self->_packetReceived.push(
        ReceivedPacket{
            packet,
            static_cast<size_t>(size - sizeof(LCMMDataHeader))});
}

bool DTPK::avoidHop(uint16_t router, uint16_t destination) const
{
    const auto it = _lastHeard.find(router);
    return it != _lastHeard.end() && it->second.avoidFor == destination;
}

void DTPK::repairFailedHop(DTPKPacketWaiting &waiting)
{
    waiting.routeRepairNeeded = true;
    waiting.failedRouter = waiting.lastRouter;
    waiting.nextRetryAt = _currentTime + singleLinkFailureBackoffMs(waiting.retryCount);

    // One directed sequence request after link retries and a full missed
    // HELLO interval. Keep the primary and all persistent bounds intact.
    const uint16_t failed = waiting.lastRouter;
    auto heard = _lastHeard.find(failed);
    if (heard == _lastHeard.end() || MAC::getInstance()->getFallbackDutyCyclePercent() ||
        static_cast<uint32_t>(_currentTime - heard->second.heardAt) <
            HELLO_PERIOD_MS + HELLO_JITTER_MS)
        return;
    const auto *current = _crystDatabase.getRouting(waiting.target);
    if (!current || current->router != failed)
        return;
    heard->second.avoidFor = waiting.target;
    RoutingRecord alternate{};
    uint16_t via = BROADCAST;
    if (!_crystDatabase.getFeasibleAlternateRoute(waiting.target, failed, alternate) &&
        _crystDatabase.getRepairNextHop(waiting.target, failed, via))
    {
        // Never flood speculatively. Give the sequence update and returning
        // snapshot one HELLO period before trying the failed hop again.
        const uint16_t next = static_cast<uint16_t>(current->sequence + 1u);
        sendSeqRequest(waiting.target, next ? next : 1, false, via);
        waiting.nextRetryAt = _currentTime + std::max<uint32_t>(
            singleLinkFailureBackoffMs(waiting.retryCount), HELLO_PERIOD_MS);
    }
}

#ifdef HOST_SIM
void DTPK::finishResponseWindow(bool success)
{
    _responseId = 0;
    if (!success) return;
    // Keep only the last successful DATA and ACK. A relay alternates the
    // two directions. Retries of one application message do not form a stream.
    auto &previous = _completed[_responseAck ? 1 : 0];
    const bool repeated = previous.source == _pendingFlow.source &&
        previous.target == _pendingFlow.target && previous.nextHop == _pendingFlow.nextHop &&
        previous.sequence == _pendingFlow.sequence && previous.message != _pendingFlow.message &&
        uint32_t(_currentTime - previous.at) < 8000u;
    previous = _pendingFlow;
    previous.at = _currentTime;
    // Never extend a running hold. Check beacon age before opening a new
    // window, so the guard cannot release a HELLO mid-response.
    if ((_repeatedResponses && !repeated) || uint32_t(_currentTime - _responseAt) < _responseMs ||
        uint32_t(_currentTime - _lastBeacon) >= _responseCap) return;

    MAC *mac = MAC::getInstance();
    const bool relayed = previous.target != previous.nextHop || previous.source != mac->getId();
    const uint32_t link = mac->estimateFrameAirtimeMs(
        MAC_OVERHEAD + sizeof(LCMMPacketResponse) + sizeof(uint16_t));
    // Budget a relay exchange and the following data turn. Cap at slow SF.
    _responseAt = _currentTime;
    _responseMs = relayed
        ? std::min<uint32_t>(2200u, 2u * mac->estimateFrameAirtimeMs(MAX_PACKET_SIZE) +
                                    3u * link + 100u)
        : std::min<uint32_t>(300u, 3u * link + 20u);
}
#endif

void DTPK::receiveAck(uint16_t id, bool success)
{
    DTPK *self = DTPK::getInstance();
    if (!self)
        return;

    self->_currentTime = millis();
#ifdef HOST_SIM
    if (id && self->_responseId == id)
        self->finishResponseWindow(success);
#endif
    if (self->_relayTurnId != 0 && self->_relayTurnId == id)
    {
        self->_relayTurnId = 0;
        if (success)
        {
            // Both peers can start at the same instant. Leave time for one
            // forwarded frame, a link ACK and two carrier checks.
            MAC *mac = MAC::getInstance();
            self->_relayTurnStart = self->_currentTime;
            self->_relayTurnMs = mac->estimateFrameAirtimeMs(self->_relayFrameBytes) +
                mac->estimateFrameAirtimeMs(MAC_OVERHEAD + sizeof(LCMMPacketResponse) +
                                            sizeof(uint16_t)) + 80u;
        }
    }
    if (self->_localNoE2ELcmmId == id)
        self->_localNoE2ELcmmId = 0;
    auto multipart = self->_multipartLcmmIds.find(id);
    if (multipart != self->_multipartLcmmIds.end())
    {
        const uint8_t marker = multipart->second;
        self->_multipartLcmmIds.erase(multipart);
        if (self->_multipartSend.active)
        {
            self->_multipartSend.nextQueryAt =
                self->_currentTime + self->multipartQueryDelayMs();
            if (!success)
            {
                DTPKPacketWaiting *waiting = self->findWaitingPacket(
                    self->_multipartSend.id,
                    self->_multipartSend.sourceSequence,
                    self->_multipartSend.target);
                if (waiting)
                {
                    self->repairFailedHop(*waiting);
                    // Preserve the same identity and retry the missing index.
                    if (marker && self->_multipartSend.nextInitialFragment == marker)
                        --self->_multipartSend.nextInitialFragment;
                    else if (marker)
                        self->_multipartSend.retransmit[marker - 1u] = 1;
                }
            }
        }
    }

    auto relayed = self->_relayedLcmmIds.find(id);
    if (relayed != self->_relayedLcmmIds.end())
    {
        const RelayFailureContext context = relayed->second;
        self->_relayedLcmmIds.erase(relayed);
        if (!success)
        {
            self->sendNackPacket(
                context.originalSender,
                context.previousHop,
                context.id,
                context.sourceSequence,
                context.failedDestination,
                false);
        }
    }

    auto single = self->_singleLcmmIds.find(id);
    if (single != self->_singleLcmmIds.end())
    {
        const PacketIdentity identity = single->second;
        self->_singleLcmmIds.erase(single);
        for (DTPKPacketWaiting &waiting : self->_packetWaiting)
        {
            if (waiting.id != identity.id ||
                waiting.sourceSequence != identity.sourceSequence ||
                identity.originalSender != MAC::getInstance()->getId())
                continue;
            waiting.retryQueued = false;
            if (!success)
            {
                self->repairFailedHop(waiting);
            }
            else
            {
                waiting.failedRouter = 0;
                waiting.routeRepairNeeded = false;
                if (static_cast<int32_t>(
                        self->_currentTime - waiting.nextRetryAt) >= 0)
                    waiting.nextRetryAt =
                        self->_currentTime +
                        self->singleRetryDelayMs(waiting.target);
            }
            break;
        }
    }

    auto evidence = self->_directAckNeighborByLcmmId.find(id);
    if (evidence == self->_directAckNeighborByLcmmId.end())
        return;

    const uint16_t neighbor = evidence->second;
    self->_directAckNeighborByLcmmId.erase(evidence);
    if (success)
        self->noteHeard(neighbor);

    // A failed reliable exchange is only absence of evidence on a lossy
    // half-duplex RF link. Hard inactivity remains topology-authoritative.
}
