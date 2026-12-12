#include "mathextension.h"
#include <DTPK.h>

#include <algorithm>
#include <cstring>

DTPK *DTPK::dtpk = nullptr;

bool DTPK::initialize(uint8_t KLimit, uint16_t originSequence, bool mobileHint,
                      PersistentStateWriter writer,
                      const std::vector<NeighborRecordV2> &restoredFeasibility)
{
    // KLimit belonged to the pre-v2 crystallization-session algorithm. Keep the
    // parameter for source compatibility, but v4 has no session window.
    (void)KLimit;
    MAC *mac = MAC::getInstance();
    if (!mac || !mac->isReady())
        return false;
    if (dtpk)
        return true;
    if (writer && originSequence == 0)
        return false;
    DTPK *candidate = new DTPK(originSequence, mobileHint);
    candidate->_stateWriter = std::move(writer);
    if (!candidate->_crystDatabase.restoreFeasibilityState(restoredFeasibility) ||
        !candidate->persistRoutingState(candidate->_originSequence))
    {
        delete candidate;
        return false;
    }
    dtpk = candidate;
    return true;
}

DTPKPersistentState DTPK::getPersistentState() const
{
    DTPKPersistentState state;
    state.originSequence = _originSequence;
    state.feasibility = _crystDatabase.getFeasibilityState();
    return state;
}

bool DTPK::persistRoutingState(uint16_t sequence)
{
    if (!_stateWriter)
    {
        _routingStateDirty = false;
        return true; // Volatile integrations cannot claim reboot loop freedom.
    }
    const uint32_t now = millis();
    if (_persistenceRetryPending &&
        static_cast<uint32_t>(now - _lastPersistenceFailure) < 1000u)
        return false;
    DTPKPersistentState state = getPersistentState();
    state.originSequence = sequence;
    if (!_stateWriter(state))
    {
        ++_persistenceFailures;
        _lastPersistenceFailure = now;
        _persistenceRetryPending = true;
        return false;
    }
    _persistenceRetryPending = false;
    _routingStateDirty = false;
    return true;
}

DTPK *DTPK::getInstance()
{
    return dtpk;
}

bool DTPK::sequenceNewer(uint16_t a, uint16_t b)
{
    if (a == b)
        return false;
    return static_cast<uint16_t>(a - b) < 0x8000u;
}

bool DTPK::packetIdNewer(uint16_t a, uint16_t b)
{
    if (a == b)
        return false;
    return static_cast<uint16_t>(a - b) < 0x8000u;
}

bool DTPK::versionNewer(uint32_t a, uint32_t b)
{
    if (a == b)
        return false;
    return static_cast<uint32_t>(a - b) < 0x80000000u;
}

bool DTPK::maySendDuringEndToEndWait(DTPKPacketType type)
{
    // A second independent application transaction is gated. Route-state
    // broadcasts and sequence repair must continue because the active DATA may
    // itself need a replacement route. Response traffic remains highest
    // priority, LCMM waits are independently bounded, and repair bursts are
    // capped by MAX_REPAIR_BURST.
    // CRYST_REQ is the exception: it is a reliable neighbor-sync request and
    // can consume five full silence intervals when that peer is unavailable.
    // Deferring one request is safe because the already-known active route and
    // SEQ_REQ/CRYST repair remain live; the queued request is coalesced and sent
    // immediately after the application transaction closes.
#ifdef DTP_ROUTE_UPDATES
    if (type == CRYST_DELTA || type == CRYST_BATCH)
        return true;
#endif
    return type == CRYST || type == HELLO || type == SEQ_REQ ||
           type == ACK || type == NACK_NOTFOUND ||
           type == DATA_FRAGMENT || type == FRAGMENT_STATUS ||
           type == FRAGMENT_QUERY;
}

bool DTPK::hasOutstandingEndToEndAck() const
{
    if (_multipartSend.active)
        return true;
    return std::any_of(
        _packetWaiting.begin(),
        _packetWaiting.end(),
        [](const DTPKPacketWaiting &waiting) { return !waiting.gotAck; });
}

size_t DTPK::pendingLocalApplicationTransactions() const
{
    // Every source-side E2E or multipart transaction owns one waiting record.
    // A queued same-identity DATA_SINGLE can be its message-level retry and must
    // not be counted twice. No-ACK local DATA has no waiting record, so count
    // its queued source packet directly.
    size_t count = _packetWaiting.size();
    if (_localNoE2ELcmmId != 0)
        ++count;
    MAC *mac = MAC::getInstance();
    const uint16_t localId = mac ? mac->getId() : 0;
    for (const DTPKPacketRequest &request : _packetRequests)
    {
        if (!request.packet || request.packet->type != DATA_SINGLE)
            continue;
        const DTPKPacketGeneric *generic =
            reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
        if (generic->originalSender != localId)
            continue;

        const bool representedByWaiting = std::any_of(
            _packetWaiting.begin(),
            _packetWaiting.end(),
            [generic](const DTPKPacketWaiting &waiting) {
                return waiting.id == generic->id &&
                       waiting.sourceSequence == generic->sourceSequence &&
                       waiting.target == generic->finalTarget;
            });
        if (!representedByWaiting)
            ++count;
    }
    return count;
}

bool DTPK::hasUrgentRouteRepair() const
{
    return std::any_of(
        _packetWaiting.begin(),
        _packetWaiting.end(),
        [](const DTPKPacketWaiting &waiting) {
            return !waiting.gotAck && waiting.routeRepairNeeded;
        });
}

bool DTPK::canAdvanceOriginSequence() const
{
    return !_multipartSend.active && _packetWaiting.empty() &&
           !LCMM::getInstance()->isSending();
}

void DTPK::requestOriginSequenceAdvance(uint16_t requestedSequence)
{
    const uint16_t normalized = requestedSequence == 0 ? 1 : requestedSequence;
    const uint16_t baseline =
        _pendingOriginSequence != 0 &&
                sequenceNewer(_pendingOriginSequence, _originSequence)
            ? _pendingOriginSequence
            : _originSequence;
    if (sequenceNewer(normalized, baseline))
        _pendingOriginSequence = normalized;
    applyPendingOriginSequence();
}

void DTPK::applyPendingOriginSequence()
{
    if (_pendingOriginSequence == 0 ||
        !sequenceNewer(_pendingOriginSequence, _originSequence))
    {
        _pendingOriginSequence = 0;
        return;
    }
    if (!canAdvanceOriginSequence())
        return;

    if (!persistRoutingState(_pendingOriginSequence))
        return;

    _originSequence = _pendingOriginSequence;
    _pendingOriginSequence = 0;
    ++_routeVersion;
    if (_routeVersion == 0)
        _routeVersion = 1;

    const uint16_t localId = MAC::getInstance()->getId();
    for (DTPKPacketRequest &request : _packetRequests)
    {
        if (!request.packet ||
            (request.packet->type != DATA_SINGLE &&
             request.packet->type != DATA_FRAGMENT &&
             request.packet->type != FRAGMENT_QUERY))
            continue;
        DTPKPacketGeneric *generic =
            reinterpret_cast<DTPKPacketGeneric *>(request.packet);
        if (generic->originalSender != localId)
            continue;
        generic->sourceSequence = _originSequence;
        rememberData(localId, _originSequence, generic->id);
    }

    sendHello();
    sendCrystPacket();
}

bool DTPK::hasKnownDirectNeighbor() const
{
    // _lastHeard contains only directly received neighbours and entries are
    // removed by the normal hard-liveness expiry. Reusing that ownership avoids
    // a second, arbitrary "recent" timeout for mobile cadence.
    return !_lastHeard.empty();
}

uint32_t DTPK::effectiveHelloPeriodMs() const
{
    uint32_t period = HELLO_PERIOD_MS;
#ifdef DTP_ROUTE_UPDATES
    // Maximum interval with jitter is 24 seconds, below suspicion at 30.
    if ((_maintenanceMode & BACK_OFF_STABLE_HELLO) && !_mobileHint && !_mobileEndpoint &&
        hasKnownDirectNeighbor() && uint32_t(_currentTime - _lastRouteChange) >= 60000u)
        period = 20000u;
#endif
    if (_mobileHint)
        period = hasKnownDirectNeighbor()
                     ? MOBILE_HELLO_PERIOD_MS
                     : MOBILE_DISCOVERY_HELLO_PERIOD_MS;

    const uint8_t duty = MAC::getInstance()->getFallbackDutyCyclePercent();
    if (duty > 0 && duty <= 1)
        period = std::max<uint32_t>(period, 60000u);
    return period;
}

DTPK::DTPK(uint16_t originSequence, bool mobileHint)
    : _crystDatabase(MAC::getInstance()->getId())
{
    _packetCounter = 0;
    _currentTime = millis();
    _lastTick = _currentTime;
    _mobileHint = mobileHint;

    const uint64_t seed = MathExtension.murmur64(
        (static_cast<uint64_t>(MAC::getInstance()->random()) << 32) |
        MAC::getInstance()->random());
    randomSeed(seed);

    if (originSequence == 0)
    {
        originSequence = static_cast<uint16_t>(MAC::getInstance()->random());
        if (originSequence == 0)
            originSequence = 1;
        Serial.println(
            "[DTPK] WARNING: non-persistent random boot incarnation; "
            "persist a monotonic sequence in production");
    }
    _originSequence = originSequence;
    _pendingOriginSequence = 0;
    _routeVersion = 1;
    const uint32_t helloPeriod = effectiveHelloPeriodMs();
    _helloRemaining = static_cast<int32_t>(
        random(100, static_cast<long>(helloPeriod + 1u)));
    _maintenanceRemaining = static_cast<int32_t>(MAINTENANCE_PERIOD_MS);

    LCMM::initialize(DTPK::receivePacket, DTPK::receiveAck);
    MAC::getInstance()->setMode(RECEIVING, true);

    sendCrystPacket();
}

void DTPK::setPacketReceivedCallback(PacketReceivedCallback callback)
{
    _recieveCallback = callback;
}

uint16_t DTPK::nextPacketId()
{
    ++_packetCounter;
    if (_packetCounter == 0)
        ++_packetCounter;
    return _packetCounter;
}

bool DTPK::hasSeenData(uint16_t originalSender, uint16_t sourceSequence,
                       uint16_t id) const
{
    if (originalSender == 0 || sourceSequence == 0 || id == 0)
        return true;

    for (const ReplayWindow &window : _replayWindows)
    {
        if (window.originalSender != originalSender)
            continue;

        if (window.sourceSequence == sourceSequence)
        {
            if (window.newestId == 0)
                return false;
            if (id == window.newestId)
                return (window.seenIds & 1ull) != 0;
            if (packetIdNewer(id, window.newestId))
                return false;
            if (packetIdNewer(window.newestId, id))
            {
                const uint16_t offset =
                    static_cast<uint16_t>(window.newestId - id);
                if (offset >= REPLAY_WINDOW_BITS)
                    return true; // too old to be a new in-window packet
                return (window.seenIds & (1ull << offset)) != 0;
            }
            // Exactly half the serial space is ambiguous. Reject rather than
            // risking a duplicate application delivery.
            return true;
        }

        if (sequenceNewer(window.sourceSequence, sourceSequence))
            return true; // delayed packet from an older boot incarnation
        if (sequenceNewer(sourceSequence, window.sourceSequence))
            return false; // newer incarnation starts a fresh replay window
        // Exactly half the serial space is ambiguous in RFC-1982 arithmetic.
        // Reject rather than risking a second application delivery.
        return true;
    }
    return false;
}

void DTPK::rememberData(uint16_t originalSender, uint16_t sourceSequence,
                        uint16_t id)
{
    if (originalSender == 0 || sourceSequence == 0 || id == 0)
        return;

    ReplayWindow *slot = nullptr;
    ReplayWindow *oldest = nullptr;
    uint32_t oldestAge = 0;
    for (ReplayWindow &window : _replayWindows)
    {
        if (window.originalSender == originalSender)
        {
            slot = &window;
            break;
        }
        if (window.originalSender == 0 && !slot)
            slot = &window;
        const uint32_t age =
            static_cast<uint32_t>(_currentTime - window.lastUpdate);
        if (!oldest || age > oldestAge)
        {
            oldest = &window;
            oldestAge = age;
        }
    }
    if (!slot)
        slot = oldest;
    if (!slot)
        return;

    if (slot->originalSender != originalSender ||
        slot->sourceSequence == 0 ||
        sequenceNewer(sourceSequence, slot->sourceSequence))
    {
        slot->originalSender = originalSender;
        slot->sourceSequence = sourceSequence;
        slot->newestId = id;
        slot->seenIds = 1ull;
        slot->lastUpdate = _currentTime;
        return;
    }
    if (slot->sourceSequence != sourceSequence)
        return; // stale or serially ambiguous incarnation

    if (slot->newestId == 0)
    {
        slot->newestId = id;
        slot->seenIds = 1ull;
    }
    else if (id == slot->newestId)
    {
        slot->seenIds |= 1ull;
    }
    else if (packetIdNewer(id, slot->newestId))
    {
        const uint16_t advance =
            static_cast<uint16_t>(id - slot->newestId);
        slot->seenIds =
            advance >= REPLAY_WINDOW_BITS
                ? 1ull
                : static_cast<uint64_t>((slot->seenIds << advance) | 1ull);
        slot->newestId = id;
    }
    else if (packetIdNewer(slot->newestId, id))
    {
        const uint16_t offset =
            static_cast<uint16_t>(slot->newestId - id);
        if (offset < REPLAY_WINDOW_BITS)
            slot->seenIds |= 1ull << offset;
    }
    slot->lastUpdate = _currentTime;
}

bool DTPK::hasSeenSeqRequest(uint16_t originalSender, uint16_t id,
                             uint16_t destination, uint16_t requestedSequence) const
{
    for (const SeqRequestIdentity &entry : _recentSeqRequests)
    {
        if (entry.originalSender == originalSender &&
            entry.id == id &&
            entry.destination == destination &&
            entry.requestedSequence == requestedSequence)
            return true;
    }
    return false;
}

void DTPK::rememberSeqRequest(uint16_t originalSender, uint16_t id,
                              uint16_t destination, uint16_t requestedSequence)
{
    if (hasSeenSeqRequest(originalSender, id, destination, requestedSequence))
        return;
    SeqRequestIdentity &entry = _recentSeqRequests[_recentSeqRequestNext];
    entry.originalSender = originalSender;
    entry.id = id;
    entry.destination = destination;
    entry.requestedSequence = requestedSequence;
    _recentSeqRequestNext =
        (_recentSeqRequestNext + 1) % RECENT_SEQ_REQ_CACHE_SIZE;
}

void DTPK::setMobileEndpoint(bool enabled)
{
    if (_mobileEndpoint == enabled)
        return;
    _mobileEndpoint = enabled;
    // Withdraw earlier advertisements even from an already queued repair.
    // In-flight older snapshots are covered by normal version filtering.
    auto end = std::remove_if(_packetRequests.begin(), _packetRequests.end(),
        [](DTPKPacketRequest &r) {
            if (!r.packet || (r.packet->type != CRYST && r.packet->type != HELLO
#ifdef DTP_ROUTE_UPDATES
                && r.packet->type != CRYST_DELTA && r.packet->type != CRYST_BATCH
#endif
                ))
                return false;
            free(r.packet);
            r.packet = nullptr;
            return true;
        });
    _packetRequests.erase(end, _packetRequests.end());
#ifdef DTP_ROUTE_UPDATES
    _broadcastBase = {};
    _broadcastRoutes.clear();
    _replay = {};
#endif
    if (++_routeVersion == 0)
        _routeVersion = 1;
    sendCrystPacket();
}

void DTPK::markRoutingChanged(const char *reason)
{
    (void)reason;
#ifdef DTP_ROUTE_UPDATES
    _lastRouteChange = _currentTime;
#endif
    // An endpoint's advertised list is always empty. Local route changes
    // must not generate new versions, otherwise peers request useless repairs.
    if (_mobileEndpoint)
    {
        processSequenceRequests();
        return;
    }
    ++_routeVersion;
    if (_routeVersion == 0)
        _routeVersion = 1;
    sendCrystPacket();
    processSequenceRequests();
}

#ifdef HOST_SIM
void DTPK::checkAttachment()
{
    if (!_mobileEndpoint || !_mobileHint) return;
    if (attachment)
    {
        const auto old = _lastHeard.find(attachment);
        if (old != _lastHeard.end() && uint32_t(_currentTime - old->second.heardAt) < 15000u)
            return;
        if (switches && uint32_t(_currentTime - lastSwitch) < 60000u) return;
    }
    uint16_t best = 0;
    uint32_t bestAge = 8001;
    for (const auto &entry : _lastHeard)
    {
        const uint32_t age = _currentTime - entry.second.heardAt;
        if (age < bestAge || (age == bestAge && entry.first < best))
        {
            best = entry.first;
            bestAge = age;
        }
    }
    if (!best || best == attachment) return;
    if (attachment)
    {
        ++switches;
        lastSwitch = _currentTime;
        signalHandoff();
    }
    attachment = best;
}
#endif

void DTPK::noteHeard(uint16_t neighbor)
{
    if (neighbor == 0 || neighbor == MAC::getInstance()->getId())
        return;
#ifdef HOST_SIM
    _lastActivity = _currentTime;
#endif
    _lastHeard[neighbor] = {_currentTime, 0};
    _lastLivenessProbe.erase(neighbor);
}

void DTPK::expireNeighbours()
{
    std::vector<uint16_t> stale;
    stale.reserve(_lastHeard.size());

    for (const auto &entry : _lastHeard)
    {
        const uint16_t neighbor = entry.first;
        const uint32_t age =
            static_cast<uint32_t>(_currentTime - entry.second.heardAt);
        // In a lossy half-duplex network, even several unanswered reliable
        // probes are not proof that the neighbour disappeared.  Probes repair
        // state and can prove liveness when they succeed; only sustained lack
        // of any valid packet is allowed to withdraw topology.
        if (age >= _neighborHardExpiryMs)
        {
            stale.push_back(neighbor);
            continue;
        }

        if (age < NEIGHBOR_SUSPECT_MS)
            continue;

        const auto last = _lastLivenessProbe.find(neighbor);
        if (last == _lastLivenessProbe.end() ||
            static_cast<uint32_t>(_currentTime - last->second) >=
                LIVENESS_PROBE_COOLDOWN_MS)
        {
            // CRYST_REQ is already a tiny reliable direct-neighbor packet. Its
            // LCMM ACK proves liveness, while its CRYST response repairs any
            // indirect state that may have gone stale during the quiet period.
            sendCrystRequest(neighbor);
            _lastLivenessProbe[neighbor] = _currentTime;
        }
    }

    for (uint16_t neighbor : stale)
    {
        _lastHeard.erase(neighbor);
        _lastLivenessProbe.erase(neighbor);
        _neighborState.erase(neighbor);
        _crystAssemblies.erase(neighbor);

        // Remove stale outstanding LCMM-id mappings to this neighbor.
        for (auto it = _directAckNeighborByLcmmId.begin();
             it != _directAckNeighborByLcmmId.end();)
        {
            if (it->second == neighbor)
                it = _directAckNeighborByLcmmId.erase(it);
            else
                ++it;
        }

        if (_crystDatabase.removeNeighbor(neighbor))
            markRoutingChanged("neighbor expired");
    }
}

void DTPK::expireAssemblies()
{
    std::vector<uint16_t> stale;
    for (const auto &entry : _crystAssemblies)
    {
        if (static_cast<uint32_t>(_currentTime - entry.second.lastUpdate) >=
            CRYST_ASSEMBLY_EXPIRY_MS)
            stale.push_back(entry.first);
    }
    for (uint16_t neighbor : stale)
        _crystAssemblies.erase(neighbor);
}

void DTPK::processSequenceRequests()
{
    for (const CrystSequenceRequest &request : _crystDatabase.takeSequenceRequests())
    {
        auto existing = _pendingSeqRequests.find(request.destination);
        if (existing == _pendingSeqRequests.end())
        {
            _pendingSeqRequests.emplace(
                request.destination,
                PendingSeqRequest{request.requestedSequence, 0, 0});
            continue;
        }
        if (sequenceNewer(request.requestedSequence,
                          existing->second.requestedSequence))
        {
            existing->second.requestedSequence = request.requestedSequence;
            existing->second.lastSent = 0;
            existing->second.attempts = 0;
        }
    }
}

void DTPK::retrySequenceRequests()
{
    const bool paced = (_roaming & PACE_REPAIRS) && _pendingSeqRequests.size() > 1;
    const uint32_t interval = (_roaming & SLOW_REPAIRS) ? 5000u : 2000u;
    const bool available = !_repairCursor || uint32_t(_currentTime - _repairSentAt) >= interval;
    // Exempt at most one application destination from the extra delay.
    // Preserve normal backoff for that destination and a separate fair
    // turn for the background queue, even with continuous user traffic.
    uint16_t demand = 0;
    if (paced && (_roaming & DEMAND_REPAIR))
    {
        if (!_packetWaiting.empty())
            demand = _packetWaiting.front().target;
        else
            for (const auto &queued : _packetRequests)
                if (awaitsRoute(queued.queueClass))
                {
                    demand = reinterpret_cast<const DTPKPacketGeneric *>(queued.packet)->finalTarget;
                    break;
                }
    }
    uint16_t next = 0;
    auto transmit = [this](uint16_t destination, PendingSeqRequest &pending) {
        const bool flood =
            ((static_cast<uint32_t>(pending.attempts) + 1u) % SEQ_REQ_FLOOD_INTERVAL) == 0u;
        sendSeqRequest(destination, pending.requestedSequence, flood);
        pending.lastSent = _currentTime;
        if (pending.attempts < 0xffffu)
            ++pending.attempts;
        else
            pending.attempts = 0;
    };
    for (auto it = _pendingSeqRequests.begin(); it != _pendingSeqRequests.end();)
    {
        const uint16_t destination = it->first;
        PendingSeqRequest &pending = it->second;

        RoutingRecord *route = _crystDatabase.getRouting(destination);
        if (route != nullptr)
        {
            // A sequence request is a liveness repair for the state in which no
            // feasible route can be selected. Once any feasible route exists,
            // continuing to chase the originally requested generation is both
            // unnecessary and harmful: an older lower-metric route may quite
            // correctly win route selection while a newer candidate remains
            // available. Repeatedly advancing the destination in that state
            // creates a self-sustaining generation/CRYST storm.
            const uint16_t localId = MAC::getInstance()->getId();
            auto queuedEnd = std::remove_if(
                _packetRequests.begin(),
                _packetRequests.end(),
                [destination, localId](DTPKPacketRequest &request) {
                    if (!request.packet || request.packet->type != SEQ_REQ)
                        return false;
                    DTPKPacketSeqRequest *packet =
                        reinterpret_cast<DTPKPacketSeqRequest *>(request.packet);
                    if (packet->destination != destination ||
                        packet->originalSender != localId)
                        return false;
                    free(request.packet);
                    request.packet = nullptr;
                    return true;
                });
            _packetRequests.erase(queuedEnd, _packetRequests.end());
            it = _pendingSeqRequests.erase(it);
            continue;
        }

        // If all contributions disappeared, the destination is no longer a
        // feasibility-blocked known route. Stop repairing it. Otherwise retry
        // until a sufficiently fresh generation is actually learned: a finite
        // fire-and-forget burst is not a liveness guarantee on lossy RF.
        if (route == nullptr &&
            !_crystDatabase.hasKnownDestination(destination))
        {
            it = _pendingSeqRequests.erase(it);
            continue;
        }

        uint32_t retryDelay = 0;
        if (pending.attempts > 0)
        {
            const uint8_t shift = std::min<uint8_t>(
                static_cast<uint8_t>(pending.attempts - 1u), 4u);
            const uint32_t scaled = SEQ_REQ_RETRY_MIN_MS << shift;
            retryDelay = std::min<uint32_t>(
                scaled, SEQ_REQ_RETRY_MAX_MS);
        }
        const bool due =
            pending.attempts == 0 ||
            static_cast<uint32_t>(_currentTime - pending.lastSent) >=
                retryDelay;
        if (due)
        {
            // A single lost parent can block a whole subtree. Spread this
            // node's background waves over time, retaining the usual full
            // flood on every fourth attempt. The circular cursor prevents
            // a permanently unreachable low ID from monopolizing retries.
            if (!paced || destination == demand)
                transmit(destination, pending);
            else if (available && (!next ||
                     uint16_t(destination - _repairCursor - 1u) <
                     uint16_t(next - _repairCursor - 1u)))
                next = destination;
        }
        ++it;
    }
    if (next)
    {
        transmit(next, _pendingSeqRequests.at(next));
        _repairCursor = next;
        _repairSentAt = _currentTime;
    }
}

void DTPK::addPacketToSendingQueue(
    DTPKPacketUnknown *packet,
    size_t size,
    uint16_t target,
    int32_t timeout,
    int32_t timeLeftToSend,
    bool lcmmAck,
    bool dtpkAck,
    PacketAckCallback callback,
    bool priority,
    uint16_t failurePreviousHop)
{
    if (!packet)
        return;

    if (size > DATASIZE_LCMM)
    {
        if (callback)
            callback(0, 0);
        free(packet);
        return;
    }

    uint8_t queueClass = TX_NORMAL;
    if (packet->type == ACK || packet->type == NACK_NOTFOUND ||
        packet->type == FRAGMENT_STATUS)
        queueClass = TX_RESPONSE;
    else if (priority || packet->type == CRYST_REQ ||
             packet->type == SEQ_REQ || packet->type == FRAGMENT_QUERY)
        queueClass = TX_REPAIR;

    _packetRequests.push_back(DTPKPacketRequest{
        packet,
        size,
        target,
        timeout,
        timeLeftToSend,
        lcmmAck,
        dtpkAck,
        callback,
        queueClass,
        failurePreviousHop,
        0});
}

void DTPK::sendingDeamon()
{
    if (_packetRequests.empty())
        return;

    const uint32_t elapsed = _currentTime - _lastTick;
    for (DTPKPacketRequest &request : _packetRequests)
    {
        if (request.timeLeftToSend <= 0)
            continue;
        request.timeLeftToSend =
            elapsed >= static_cast<uint32_t>(request.timeLeftToSend)
                ? 0
                : request.timeLeftToSend - static_cast<int32_t>(elapsed);
    }

    if (LCMM::getInstance()->isSending())
        return;

    if (static_cast<uint32_t>(_currentTime - _relayTurnStart) >= _relayTurnMs)
        _relayTurnMs = 0;
#ifdef HOST_SIM
    if (uint32_t(_currentTime - _responseAt) >= _responseMs)
        _responseMs = 0;
#endif
    const size_t none = _packetRequests.size();
    size_t response = none;
    size_t repair = none;
    size_t normal = none;
    for (size_t i = 0; i < _packetRequests.size(); ++i)
    {
        const DTPKPacketRequest &request = _packetRequests[i];
        if (request.timeLeftToSend > 0)
            continue;
        const DTPKPacketType type = request.packet->type;
        if (_relayTurnMs && request.queueClass != TX_RESPONSE &&
            request.failurePreviousHop == 0)
            continue;
        bool relayedApplication = false;
        bool immediateApplicationResponse = false;
        if (type == DATA_SINGLE)
        {
            const DTPKPacketGeneric *generic =
                reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
            relayedApplication =
                generic->originalSender != MAC::getInstance()->getId();
            immediateApplicationResponse =
                (generic->flags & DTPK_FLAG_DEBUG_ECHO) != 0;
        }
#ifdef HOST_SIM
        if (type == HELLO && _responseMs)
            continue;
        // Leave the replaceable HELLO queued during a burst. Zero cap with
        // a nonzero guard mutes HELLOs for the diagnostic control only.
        if (type == HELLO && _beaconGuard &&
            (!_burstOnly || (_burstAt && uint32_t(_currentTime - _burstAt) < BURST_MS)) &&
            (!_beaconCap || (uint32_t(_currentTime - _lastActivity) < _beaconGuard &&
                             uint32_t(_currentTime - _lastBeacon) < _beaconCap)))
            continue;
        // Dense-network experiment. Keep queued peers in order and allow
        // unrelated work through during the quiet interval.
        if (type == CRYST_REQ && _tableRequestInterval && _lastHeard.size() >= 6 &&
            _lastTableRequest && uint32_t(_currentTime - _lastTableRequest) < _tableRequestInterval)
            continue;
#endif
        const bool urgentCrystRequest =
            type == CRYST_REQ && hasUrgentRouteRepair() &&
            !_lastLivenessProbe.count(request.target);
        if (hasOutstandingEndToEndAck() &&
            !maySendDuringEndToEndWait(type) &&
            !urgentCrystRequest &&
            !isActiveSingleRetry(request) &&
            !relayedApplication &&
            !immediateApplicationResponse)
            continue;
        if (awaitsRoute(request.queueClass))
        {
            // Held packets do not block healthy destinations or control traffic.
            if (normal == none)
            {
                const auto *held = reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
                RoutingRecord route{};
                bool reverse = false;
                if (resolveRoute(held->finalTarget, 256u, route, reverse))
                    normal = i;
            }
            continue;
        }
        if (request.queueClass == TX_RESPONSE && response == none)
            response = i;
        else if (request.queueClass == TX_REPAIR && repair == none)
            repair = i;
        else if (request.queueClass == TX_NORMAL && normal == none)
            normal = i;
    }

    size_t selected = none;
    if (response != none)
        selected = response;
    else if (repair != none && (normal == none || _repairBurst < MAX_REPAIR_BURST))
        selected = repair;
    else if (normal != none)
        selected = normal;
    else if (repair != none)
        selected = repair;
    if (selected == none)
        return;

    DTPKPacketRequest &request = _packetRequests[selected];
    bool repeatingFailedHop = false;
    if (request.packet->type == DATA_SINGLE ||
        request.packet->type == DATA_FRAGMENT ||
        request.packet->type == FRAGMENT_QUERY)
    {
        // A packet can wait behind another end-to-end transaction or radio
        // policy for long enough that its originally selected next hop becomes
        // stale. Resolve the final destination again immediately before LCMM
        // takes ownership; ACK/NACK/status packets deliberately retain their
        // reverse breadcrumb instead.
        DTPKPacketGeneric *generic =
            reinterpret_cast<DTPKPacketGeneric *>(request.packet);
        RoutingRecord fresh{};
        bool reversePath = false;
        bool haveFresh = false;
        DTPKPacketWaiting *waiting = nullptr;
        if (generic->originalSender == MAC::getInstance()->getId())
            waiting = findWaitingPacket(
                generic->id,
                generic->sourceSequence,
                generic->finalTarget);
        if (waiting)
            haveFresh = resolveRetryRoute(*waiting, fresh, reversePath);
        else
        {
            const uint16_t maxDistance =
                generic->hopLimit == DTPK_DEFAULT_HOP_LIMIT
                    ? 256u
                    : static_cast<uint16_t>(generic->hopLimit) + 1u;
            haveFresh = resolveRoute(
                generic->finalTarget,
                maxDistance,
                fresh,
                reversePath);
        }
        if (!haveFresh && awaitsRoute(request.queueClass))
            return;
        if (haveFresh)
        {
            request.target = fresh.router;
            // Re-routing changes only the next hop. hopLimit records hops
            // already travelled from the packet's original source.
        }
        // A direct best-effort single may have gained a relay while queued.
        if (request.packet->type == DATA_SINGLE && request.target != generic->finalTarget)
            request.lcmmAck = true;
        // The retry scheduler can already have chosen a fallback before
        // advancing the retry timer. Check the actual submitted hop too.
        repeatingFailedHop = waiting && waiting->failedRouter == request.target;
    }
    const uint32_t age = awaitsRoute(request.queueClass)
        ? uint32_t(_currentTime - request.admittedAt) : 0;
    if (age && age >= uint32_t(request.timeout))
        return;
    const int32_t remaining = request.timeout - static_cast<int32_t>(age);
    const bool mobileSingle = (_roaming & SHORT_MOBILE_RETRY) &&
        (_mobileEndpoint || _mobileHint) && request.packet->type == DATA_SINGLE &&
        (request.dtpkAck || ((_roaming & SHORT_FAILED_RETRY) && repeatingFailedHop)) &&
        !MAC::getInstance()->getFallbackDutyCyclePercent();
    // A one-way link can keep requesting the same table indefinitely.
    // Yield to queued user traffic between the periodic repair opportunities.
    const bool mobileRepair = (_roaming & SHORT_MOBILE_REPAIR) &&
        (_mobileEndpoint || _mobileHint) && request.packet->type == CRYST_REQ &&
        !MAC::getInstance()->getFallbackDutyCyclePercent();
    const uint32_t lcmmTimeout = request.lcmmAck
        ? static_cast<uint32_t>(std::min<int32_t>(
              (mobileSingle || mobileRepair) ? 1200u : LCMM_LINK_ACK_WAIT_MS,
              std::max<int32_t>(1, remaining)))
        : static_cast<uint32_t>(std::max<int32_t>(1, request.timeout));
    // One stale probe can block the radio longer than its 10 s cooldown.
    // Yield to other peers between probes. Keep all retries on isolated links.
    const bool backgroundProbe =
        request.packet->type == CRYST_REQ && _lastHeard.size() > 1 &&
        _lastLivenessProbe.count(request.target);
    const uint16_t lcmmId = LCMM::getInstance()->sendPacketSingle(
        request.lcmmAck,
        request.target,
        reinterpret_cast<unsigned char *>(request.packet),
        static_cast<uint8_t>(request.size),
        DTPK::receiveAck,
        lcmmTimeout,
        (backgroundProbe || mobileRepair) ? 1 : (mobileSingle ? 2 : 5));

    if (lcmmId == 0)
    {
        const uint8_t sendResult = LCMM::getInstance()->getLastSendResult();
        const bool fatal =
            sendResult == MAC_SEND_ALLOC_FAILED ||
            sendResult == MAC_SEND_TOO_LARGE ||
            sendResult == MAC_SEND_RADIO_ERROR;

        if (!fatal)
        {
            const uint32_t wait = MAC::getInstance()->getTransmitWaitMs();
            const uint32_t bounded = std::min<uint32_t>(
                wait > 0 ? wait : 1u,
                0x7fffffffu);
            request.timeLeftToSend = static_cast<int32_t>(bounded);
            return;
        }

        RelayFailureContext relayFailure{};
        bool reportRelayFailure = false;
        if (request.packet->type == DATA_SINGLE ||
            request.packet->type == DATA_FRAGMENT)
        {
            DTPKPacketGeneric *generic =
                reinterpret_cast<DTPKPacketGeneric *>(request.packet);
            if (request.packet->type == DATA_SINGLE && !request.dtpkAck)
            {
                DTPKPacketWaiting *waiting = findWaitingPacket(
                    generic->id,
                    generic->sourceSequence,
                    generic->finalTarget);
                if (waiting)
                {
                    waiting->retryQueued = false;
                    waiting->routeRepairNeeded = true;
                    waiting->failedRouter = request.target;
                    waiting->nextRetryAt =
                        _currentTime +
                        singleLinkFailureBackoffMs(waiting->retryCount);
                }
            }
            if (request.failurePreviousHop != 0)
            {
                relayFailure.originalSender = generic->originalSender;
                relayFailure.sourceSequence = generic->sourceSequence;
                relayFailure.id = generic->id;
                relayFailure.failedDestination = generic->finalTarget;
                relayFailure.previousHop = request.failurePreviousHop;
                reportRelayFailure = true;
            }
        }

        // Drop all references into the vector before enqueueing a NACK or
        // invoking application code; either action may grow _packetRequests.
        PacketAckCallback failureCallback = request.callback;
        DTPKPacketUnknown *failedPacket = request.packet;
        request.packet = nullptr;
        _packetRequests.erase(
            _packetRequests.begin() + static_cast<long>(selected));
        free(failedPacket);

        if (reportRelayFailure)
        {
            sendNackPacket(
                relayFailure.originalSender,
                relayFailure.previousHop,
                relayFailure.id,
                relayFailure.sourceSequence,
                relayFailure.failedDestination,
                false);
        }
        if (failureCallback)
            failureCallback(0, 0);
        return;
    }

#ifdef HOST_SIM
    if (_responseCap && request.lcmmAck && request.size >= sizeof(DTPKPacketHeader) &&
        (request.packet->type == ACK || request.packet->type == DATA_SINGLE))
    {
        DTPKPacketHeader header;
        memcpy(&header, request.packet, sizeof(header));
        if (header.type == ACK || (header.flags & DTPK_FLAG_E2E_ACK_REQUESTED))
        {
            _responseId = lcmmId;
            _responseAck = header.type == ACK;
            _pendingFlow = {header.originalSender, header.finalTarget, request.target,
                            header.id, header.sourceSequence, 0};
        }
    }
    if (request.packet->type == HELLO)
        _lastBeacon = _currentTime;
    else if (request.packet->type == DATA_SINGLE || request.packet->type == ACK)
    {
        _lastActivity = _currentTime;
        // A single forwarded message includes both DATA and ACK. Require
        // repeated transmissions of the same kind before delaying discovery.
        auto &previous = request.packet->type == DATA_SINGLE ? _dataAt : _ackAt;
        if (previous && uint32_t(_currentTime - previous) < BURST_MS)
            _burstAt = _currentTime;
        previous = _currentTime;
    }
    if (_tableRequestInterval && request.packet->type == CRYST_REQ && _lastHeard.size() >= 6)
        _lastTableRequest = _currentTime;
#endif
    if (request.queueClass == TX_REPAIR)
    {
        if (_repairBurst < 0xffu)
            ++_repairBurst;
    }
    else if (request.queueClass == TX_NORMAL || awaitsRoute(request.queueClass))
    {
        _repairBurst = 0;
    }

    if (request.lcmmAck && request.target != BROADCAST)
        _directAckNeighborByLcmmId[lcmmId] = request.target;

    bool yieldToRelay = request.packet->type == CRYST_REQ && hasUrgentRouteRepair();
    if (request.packet->type == DATA_SINGLE)
    {
        // Streams with their own transport ACKs can have the next datagram
        // queued already. Interactive echo and reliable singles wait elsewhere.
        const auto *data = reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
        yieldToRelay = data->originalSender == MAC::getInstance()->getId() &&
                       request.target != data->finalTarget &&
                       !(data->flags & (DTPK_FLAG_E2E_ACK_REQUESTED | DTPK_FLAG_DEBUG_ECHO));
    }
    if (request.packet->type == ACK)
    {
        const auto *ack = reinterpret_cast<const DTPKPacketHeader *>(request.packet);
        yieldToRelay = ack->originalSender == MAC::getInstance()->getId() &&
                       request.target != ack->finalTarget;
    }
    if (request.packet->type == SEQ_REQ && request.target != BROADCAST &&
        hasUrgentRouteRepair())
    {
        // A pending HELLO otherwise starts as the repair request is relayed.
        const auto *seq = reinterpret_cast<const DTPKPacketSeqRequest *>(request.packet);
        yieldToRelay = seq->originalSender == MAC::getInstance()->getId() &&
                       seq->destination != request.target;
    }
    if (_multipartSend.active &&
        (request.packet->type == DATA_FRAGMENT ||
         request.packet->type == FRAGMENT_QUERY))
    {
        const DTPKPacketGeneric *multipart =
            reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
        if (request.packet->id == _multipartSend.id &&
            multipart->sourceSequence == _multipartSend.sourceSequence &&
            multipart->originalSender == MAC::getInstance()->getId() &&
            multipart->finalTarget == _multipartSend.target)
        {
            uint8_t marker = 0; // zero identifies a status query
            if (request.packet->type == DATA_FRAGMENT)
            {
                const DTPKPacketFragment *fragment =
                    reinterpret_cast<const DTPKPacketFragment *>(
                        request.packet);
                marker = static_cast<uint8_t>(fragment->fragmentIndex + 1u);
                yieldToRelay = request.target != multipart->finalTarget;
            }
            auto *waiting = findWaitingPacket(multipart->id, multipart->sourceSequence,
                                              multipart->finalTarget);
            if (waiting)
                waiting->lastRouter = request.target;
            _multipartLcmmIds[lcmmId] = marker;
        }
    }
    if (yieldToRelay)
    {
        _relayTurnId = lcmmId;
        _relayFrameBytes = MAC_OVERHEAD + LCMM_OVERHEAD + request.size;
    }

    if (request.failurePreviousHop != 0 &&
        (request.packet->type == DATA_SINGLE ||
         request.packet->type == DATA_FRAGMENT))
    {
        const DTPKPacketGeneric *generic =
            reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
        RelayFailureContext context{};
        context.originalSender = generic->originalSender;
        context.sourceSequence = generic->sourceSequence;
        context.id = generic->id;
        context.failedDestination = generic->finalTarget;
        context.previousHop = request.failurePreviousHop;
        _relayedLcmmIds[lcmmId] = context;
    }

    const DTPKPacketGeneric *sentGeneric =
        request.packet->type == DATA_SINGLE
            ? reinterpret_cast<const DTPKPacketGeneric *>(request.packet)
            : nullptr;
    if (request.dtpkAck)
    {
        const DTPKPacketGeneric *generic =
            reinterpret_cast<const DTPKPacketGeneric *>(request.packet);
        DTPKPacketWaiting waiting{};
        waiting.id = request.packet->id;
        waiting.sourceSequence = generic->sourceSequence;
        waiting.target = generic->finalTarget;
        waiting.timeout =
            request.timeout > 0 ? static_cast<uint32_t>(request.timeout) : 1u;
        waiting.timeLeft = remaining > 0 ? remaining : 1;
        waiting.gotAck = false;
        waiting.success = false;
        waiting.callback = request.callback;
        waiting.lastRouter = request.target;
        waiting.retryQueued = request.packet->type == DATA_SINGLE;
        if (request.packet->type == DATA_SINGLE)
        {
            waiting.retryPacket = static_cast<DTPKPacketUnknown *>(
                malloc(request.size));
            if (waiting.retryPacket)
            {
                memcpy(waiting.retryPacket, request.packet, request.size);
                waiting.retrySize = request.size;
                waiting.nextRetryAt =
                    _currentTime + singleRetryDelayMs(waiting.target);
            }
        }
        _packetWaiting.push_back(waiting);
        if (request.packet->type == DATA_SINGLE)
        {
            PacketIdentity identity{};
            identity.originalSender = generic->originalSender;
            identity.sourceSequence = generic->sourceSequence;
            identity.id = generic->id;
            _singleLcmmIds[lcmmId] = identity;
        }
    }
    else if (sentGeneric && sentGeneric->originalSender == MAC::getInstance()->getId())
    {
        DTPKPacketWaiting *waiting = findWaitingPacket(
            sentGeneric->id,
            sentGeneric->sourceSequence,
            sentGeneric->finalTarget);
        if (waiting)
        {
            // scheduleSingleRetries marked this copy queued. Keep the marker
            // until LCMM reports success/failure so a route change cannot queue
            // another same-identity retry while this one is still in flight.
            waiting->lastRouter = request.target;
            waiting->nextRetryAt =
                _currentTime + singleRetryDelayMs(waiting->target);
            PacketIdentity identity{};
            identity.originalSender = sentGeneric->originalSender;
            identity.sourceSequence = sentGeneric->sourceSequence;
            identity.id = sentGeneric->id;
            _singleLcmmIds[lcmmId] = identity;
        }
        else
        {
            _localNoE2ELcmmId = lcmmId;
        }
    }

    free(request.packet);
    _packetRequests.erase(
        _packetRequests.begin() + static_cast<long>(selected));
}
