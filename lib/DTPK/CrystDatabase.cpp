#include <CrystDatabase.h>

#include <limits>

CrystDatabase::CrystDatabase(uint16_t id) : myId(id) {}

RoutingRecord *CrystDatabase::getRouting(uint16_t id)
{
    auto it = routeCache.find(id);
    return it == routeCache.end() ? nullptr : &it->second;
}

const RoutingRecord *CrystDatabase::getRouting(uint16_t id) const
{
    auto it = routeCache.find(id);
    return it == routeCache.end() ? nullptr : &it->second;
}

bool CrystDatabase::hasKnownDestination(uint16_t id) const
{
    for (const auto &neighborEntry : routesByNeighbor)
    {
        for (const Candidate &candidate : neighborEntry.second)
        {
            if (candidate.destination == id)
                return true;
        }
    }
    return false;
}

bool CrystDatabase::hasNewerKnownSequence(
    uint16_t destination,
    uint16_t sequence) const
{
    const auto selected = routeCache.find(destination);
    if (selected != routeCache.end() &&
        sequenceNewer(selected->second.sequence, sequence))
        return true;

    const auto feasible = feasibility.find(destination);
    if (feasible != feasibility.end() &&
        sequenceNewer(feasible->second.sequence, sequence))
        return true;

    for (const auto &neighborEntry : routesByNeighbor)
    {
        for (const Candidate &candidate : neighborEntry.second)
        {
            if (candidate.destination == destination &&
                sequenceNewer(candidate.sequence, sequence))
                return true;
        }
    }
    return false;
}

bool CrystDatabase::getRepairNextHop(uint16_t destination,
                                     uint16_t avoidedRouter,
                                     uint16_t &result) const
{
    std::vector<Candidate> candidates;
    for (const auto &neighborEntry : routesByNeighbor)
    {
        if (neighborEntry.first == avoidedRouter)
            continue;
        for (const Candidate &candidate : neighborEntry.second)
        {
            if (candidate.destination == destination &&
                candidate.distance < DTPK_ROUTE_INFINITY)
                candidates.push_back(candidate);
        }
    }
    if (candidates.empty())
        return false;

    // Prefer an ordinary feasible successor. Only if none exists may repair
    // traverse an unfeasible candidate: the request itself cannot create a
    // selected-route loop, and its purpose is to reach the origin for a newer
    // destination generation.
    std::vector<Candidate> feasible;
    for (const Candidate &candidate : candidates)
    {
        if (candidateFeasible(candidate))
            feasible.push_back(candidate);
    }
    if (!feasible.empty())
    {
        std::sort(
            feasible.begin(),
            feasible.end(),
            [](const Candidate &a, const Candidate &b) {
                if (a.distance != b.distance)
                    return a.distance < b.distance;
                return a.router < b.router;
            });
        result = feasible.front().router;
        return true;
    }

    uint16_t newest = candidates.front().sequence;
    for (const Candidate &candidate : candidates)
    {
        if (sequenceNewer(candidate.sequence, newest))
            newest = candidate.sequence;
    }
    std::sort(
        candidates.begin(),
        candidates.end(),
        [newest](const Candidate &a, const Candidate &b) {
            const bool aFresh = a.sequence == newest;
            const bool bFresh = b.sequence == newest;
            if (aFresh != bFresh)
                return aFresh;
            if (a.distance != b.distance)
                return a.distance < b.distance;
            return a.router < b.router;
        });

    result = candidates.front().router;
    return true;
}

bool CrystDatabase::getFeasibleAlternateRoute(
    uint16_t destination,
    uint16_t avoidedRouter,
    RoutingRecord &result) const
{
    bool found = false;
    for (const auto &neighborEntry : routesByNeighbor)
    {
        if (neighborEntry.first == avoidedRouter)
            continue;
        for (const Candidate &candidate : neighborEntry.second)
        {
            if (candidate.destination != destination ||
                candidate.distance >= DTPK_ROUTE_INFINITY ||
                !candidateFeasible(candidate))
                continue;
            const RoutingRecord route{
                candidate.router,
                candidate.distance,
                candidate.sequence};
            if (!found || route.distance < result.distance ||
                (route.distance == result.distance &&
                 route.router < result.router))
            {
                result = route;
                found = true;
            }
        }
    }
    return found;
}

bool CrystDatabase::sequenceNewer(uint16_t a, uint16_t b)
{
    if (a == b)
        return false;
    return static_cast<uint16_t>(a - b) < 0x8000u;
}

uint16_t CrystDatabase::nextSequence(uint16_t value)
{
    value = static_cast<uint16_t>(value + 1u);
    return value == 0 ? 1 : value;
}

bool CrystDatabase::candidateEqual(const Candidate &a, const Candidate &b)
{
    return a.destination == b.destination &&
           a.router == b.router &&
           a.sequence == b.sequence &&
           a.distance == b.distance &&
           a.neighborMetric == b.neighborMetric;
}

bool CrystDatabase::routeEqual(const RoutingRecord &a, const RoutingRecord &b)
{
    return a.router == b.router &&
           a.distance == b.distance &&
           a.sequence == b.sequence;
}

void CrystDatabase::sortCandidates(std::vector<Candidate> &records)
{
    std::sort(records.begin(), records.end(), [](const Candidate &a, const Candidate &b) {
        if (a.destination != b.destination)
            return a.destination < b.destination;
        if (a.sequence != b.sequence)
            return a.sequence < b.sequence;
        if (a.distance != b.distance)
            return a.distance < b.distance;
        return a.router < b.router;
    });
}

bool CrystDatabase::candidateFeasible(const Candidate &candidate) const
{
    if (candidate.distance >= DTPK_ROUTE_INFINITY)
        return false;

    auto stateIt = feasibility.find(candidate.destination);
    if (stateIt == feasibility.end())
        return true;

    const FeasibilityRecord &state = stateIt->second;
    if (sequenceNewer(candidate.sequence, state.sequence))
        return true;
    if (candidate.sequence != state.sequence)
        return false;

    // The feasibility test is against the metric reported by our neighbour,
    // not our local +1 metric.
    return candidate.neighborMetric < state.feasibleDistance;
}

void CrystDatabase::queueSequenceRequest(uint16_t destination, uint16_t requestedSequence)
{
    for (auto &request : pendingSequenceRequests)
    {
        if (request.destination != destination)
            continue;
        if (sequenceNewer(requestedSequence, request.requestedSequence))
            request.requestedSequence = requestedSequence;
        return;
    }
    pendingSequenceRequests.push_back({destination, requestedSequence});
}

bool CrystDatabase::rebuildCache()
{
    std::unordered_map<uint16_t, RoutingRecord> nextCache;
    std::unordered_map<uint16_t, bool> blocked;

    for (const auto &neighborEntry : routesByNeighbor)
    {
        for (const Candidate &candidate : neighborEntry.second)
        {
            if (candidate.destination == myId || candidate.distance >= DTPK_ROUTE_INFINITY)
                continue;

            if (!candidateFeasible(candidate))
            {
                blocked[candidate.destination] = true;
                continue;
            }

            RoutingRecord candidateRoute{
                candidate.router,
                candidate.distance,
                candidate.sequence};

            auto existing = nextCache.find(candidate.destination);
            bool betterTie = false;
            if (existing != nextCache.end() && candidateRoute.distance == existing->second.distance)
            {
                const auto &old = existing->second;
                betterTie = candidateRoute.router < old.router;
#ifdef HOST_SIM
                // Experiment only. Preserve strict feasibility and shortest distance.
                if (preferFresh)
                {
                    if (sequenceNewer(candidateRoute.sequence, old.sequence)) betterTie = true;
                    if (sequenceNewer(old.sequence, candidateRoute.sequence)) betterTie = false;
                }
#endif
            }
            if (existing == nextCache.end() ||
                candidateRoute.distance < existing->second.distance || betterTie)
            {
                nextCache[candidate.destination] = candidateRoute;
            }
        }
    }

    // If feasibility is the only reason a known destination disappeared, ask
    // its origin for a newer generation. DTPK handles flooding/cooldown.
    for (const auto &entry : blocked)
    {
        const uint16_t destination = entry.first;
        if (nextCache.find(destination) != nextCache.end())
            continue;
        auto state = feasibility.find(destination);
        if (state != feasibility.end())
            queueSequenceRequest(destination, nextSequence(state->second.sequence));
    }

    bool changed = nextCache.size() != routeCache.size();
    if (!changed)
    {
        for (const auto &entry : nextCache)
        {
            auto old = routeCache.find(entry.first);
            if (old == routeCache.end() || !routeEqual(old->second, entry.second))
            {
                changed = true;
                break;
            }
        }
    }

    routeCache.swap(nextCache);
    return changed;
}

bool CrystDatabase::updateDirectNeighbor(uint16_t from,
                                         uint16_t originSequence,
                                         bool invalidateIndirect)
{
    std::vector<Candidate> &records = routesByNeighbor[from];
    if (invalidateIndirect)
        records.clear();

    Candidate direct{from, from, originSequence, 1, 0};
    bool found = false;
    bool contributionChanged = invalidateIndirect;
    for (Candidate &candidate : records)
    {
        if (candidate.destination != from)
            continue;
        found = true;
        if (!candidateEqual(candidate, direct))
        {
            candidate = direct;
            contributionChanged = true;
        }
        break;
    }
    if (!found)
    {
        records.push_back(direct);
        contributionChanged = true;
    }

    if (!contributionChanged)
        return false;
    sortCandidates(records);
    return rebuildCache();
}

bool CrystDatabase::updateFromCrystPacket(uint16_t from,
                                          uint16_t originSequence,
                                          const NeighborRecordV2 *records,
                                          size_t count)
{
    std::vector<Candidate> incoming;
    incoming.reserve(count + 1);
    incoming.push_back({from, from, originSequence, 1, 0});

    for (size_t i = 0; i < count; ++i)
    {
        const NeighborRecordV2 &record = records[i];
        if (record.id == myId || record.id == from)
            continue;
        if (record.distance >= DTPK_ROUTE_INFINITY - 1)
            continue;

        const uint8_t localDistance = static_cast<uint8_t>(record.distance + 1u);
        if (localDistance >= DTPK_ROUTE_INFINITY)
            continue;

        incoming.push_back({
            record.id,
            from,
            record.sequence,
            localDistance,
            record.distance});
    }

    sortCandidates(incoming);
    std::vector<Candidate> old = routesByNeighbor[from];
    sortCandidates(old);

    bool contributionChanged = incoming.size() != old.size();
    if (!contributionChanged)
    {
        for (size_t i = 0; i < incoming.size(); ++i)
        {
            if (!candidateEqual(incoming[i], old[i]))
            {
                contributionChanged = true;
                break;
            }
        }
    }

    if (!contributionChanged)
        return false;

    routesByNeighbor[from] = std::move(incoming);
    return rebuildCache();
}

#ifdef DTP_ROUTE_UPDATES
bool CrystDatabase::updateFromDelta(uint16_t from, uint16_t origin,
                                    const NeighborRecordV2 *edits, size_t count)
{
    // Rebuild only once, including all non-selected candidates. The receiver
    // validated the complete list and checked our base before calling here.
    std::vector<NeighborRecordV2> merged;
    const auto &previous = routesByNeighbor.at(from);
    merged.reserve(previous.size() + count);
    for (const auto &candidate : previous)
    {
        const auto *pos = std::lower_bound(edits, edits + count, candidate.destination,
            [](const NeighborRecordV2 &e, uint16_t dest) { return e.id < dest; });
        if (candidate.destination != from &&
            (pos == edits + count || pos->id != candidate.destination))
            merged.push_back({candidate.destination, candidate.sequence,
                              candidate.neighborMetric});
    }
    for (size_t i = 0; i < count; ++i)
        if (edits[i].distance)
            merged.push_back(edits[i]);
    return updateFromCrystPacket(from, origin, merged.data(), merged.size());
}
#endif

bool CrystDatabase::removeNeighbor(uint16_t from)
{
    auto it = routesByNeighbor.find(from);
    if (it == routesByNeighbor.end())
        return false;
    routesByNeighbor.erase(it);
    return rebuildCache();
}

bool CrystDatabase::noteAdvertisedRoutes()
{
    bool changed = false;
    for (const auto &entry : routeCache)
    {
        const uint16_t destination = entry.first;
        const RoutingRecord &route = entry.second;
        if (route.distance >= DTPK_ROUTE_INFINITY)
            continue;

        auto state = feasibility.find(destination);
        if (state == feasibility.end() || sequenceNewer(route.sequence, state->second.sequence))
        {
            feasibility[destination] = {route.sequence, route.distance};
            changed = true;
        }
        else if (route.sequence == state->second.sequence &&
                 route.distance < state->second.feasibleDistance)
        {
            state->second.feasibleDistance = route.distance;
            changed = true;
        }
    }
    return changed;
}

std::vector<NeighborRecordV2> CrystDatabase::getFeasibilityState() const
{
    std::vector<NeighborRecordV2> records;
    records.reserve(feasibility.size());
    for (const auto &entry : feasibility)
        records.push_back({entry.first, entry.second.sequence,
                           entry.second.feasibleDistance});
    std::sort(records.begin(), records.end(),
              [](const NeighborRecordV2 &a, const NeighborRecordV2 &b) {
                  return a.id < b.id;
              });
    return records;
}

bool CrystDatabase::restoreFeasibilityState(
    const std::vector<NeighborRecordV2> &records)
{
    // Restore only at startup. Live candidates must never lose safety history.
    if (!routesByNeighbor.empty() || !routeCache.empty() || !feasibility.empty())
        return false;
    uint16_t previous = 0;
    for (const NeighborRecordV2 &record : records)
    {
        if (record.id <= previous || record.id == myId ||
            record.sequence == 0 || record.distance == 0 ||
            record.distance >= DTPK_ROUTE_INFINITY)
            return false;
        previous = record.id;
    }
    for (const NeighborRecordV2 &record : records)
        feasibility.emplace(record.id, FeasibilityRecord{
            record.sequence, record.distance});
    return true;
}

std::vector<NeighborRecordV2> CrystDatabase::getListOfRoutesV2() const
{
    std::vector<NeighborRecordV2> records;
    records.reserve(routeCache.size());
    for (const auto &entry : routeCache)
    {
        const RoutingRecord &route = entry.second;
        records.push_back({
            entry.first,
            route.sequence,
            route.distance});
    }
    std::sort(records.begin(), records.end(), [](const NeighborRecordV2 &a, const NeighborRecordV2 &b) {
        return a.id < b.id;
    });
    return records;
}

std::vector<NeighborRecord> CrystDatabase::getListOfNeighbours() const
{
    std::vector<NeighborRecord> records;
    records.reserve(routeCache.size());
    for (const auto &entry : routeCache)
    {
        records.push_back({
            entry.first,
            entry.second.router,
            entry.second.distance});
    }
    std::sort(records.begin(), records.end(), [](const NeighborRecord &a, const NeighborRecord &b) {
        return a.id < b.id;
    });
    return records;
}

std::vector<CrystSequenceRequest> CrystDatabase::takeSequenceRequests()
{
    std::vector<CrystSequenceRequest> result;
    result.swap(pendingSequenceRequests);
    return result;
}
