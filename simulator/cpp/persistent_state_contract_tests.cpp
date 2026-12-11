#include <CrystDatabase.h>
#include <DTPKState.h>

#include <cassert>
#include <iostream>

int main()
{
    DTPKPersistentState state;
    state.originSequence = 21;
    state.feasibility = {{1, 7, 1}, {3, 5, 2}};
    std::vector<uint8_t> bytes;
    assert(encodeDTPKState(state, bytes));
    assert(bytes.size() == 24);
    DTPKPersistentState decoded;
    assert(decodeDTPKState(bytes.data(), bytes.size(), decoded));
    assert(decoded.originSequence == 21 && decoded.feasibility.size() == 2);
    for (size_t offset = 0; offset < bytes.size(); ++offset)
    {
        auto corrupt = bytes;
        corrupt[offset] ^= 0x40;
        assert(!decodeDTPKState(corrupt.data(), corrupt.size(), decoded));
    }
    for (size_t size = 0; size < bytes.size(); ++size)
        assert(!decodeDTPKState(bytes.data(), size, decoded));
    auto padded = bytes;
    padded.resize(4096, 0xff);
    assert(decodeDTPKState(padded.data(), padded.size(), decoded));
    state.feasibility.push_back({3, 6, 1});
    assert(!encodeDTPKState(state, bytes)); // Duplicate destination.

    // A advertised a direct route to D. B still selects A when A reboots.
    CrystDatabase a(2), b(3);
    a.updateDirectNeighbor(1, 7);
    assert(a.noteAdvertisedRoutes());
    assert(!a.noteAdvertisedRoutes()); // Unchanged snapshots need no flash write.
    const auto saved = a.getFeasibilityState();
    const auto advertisedA = a.getListOfRoutesV2();
    b.updateFromCrystPacket(2, 20, advertisedA.data(), advertisedA.size());
    b.noteAdvertisedRoutes();
    const auto advertisedB = b.getListOfRoutesV2();

    CrystDatabase volatileA(2);
    volatileA.updateFromCrystPacket(3, 30, advertisedB.data(), advertisedB.size());
    assert(volatileA.getRouting(1)->router == 3);
    assert(b.getRouting(1)->router == 2); // Original restart cycle.

    CrystDatabase restoredA(2);
    assert(restoredA.restoreFeasibilityState(saved));
    restoredA.updateFromCrystPacket(3, 30, advertisedB.data(), advertisedB.size());
    assert(restoredA.getRouting(1) == nullptr); // Old loop cannot be installed.
    const auto repairs = restoredA.takeSequenceRequests();
    assert(repairs.size() == 1 && repairs[0].destination == 1 &&
           repairs[0].requestedSequence == 8);

    // Normal recovery still works when the origin supplies a fresh generation.
    const NeighborRecordV2 fresh[] = {{1, 8, 1}};
    restoredA.updateFromCrystPacket(3, 30, fresh, 1);
    assert(restoredA.getRouting(1)->router == 3);
    assert(restoredA.getRouting(1)->sequence == 8);
    assert(!restoredA.restoreFeasibilityState(saved)); // No live overwrite.

    CrystDatabase invalid(2);
    assert(!invalid.restoreFeasibilityState({{2, 1, 1}}));
    assert(invalid.restoreFeasibilityState({{1, 65535, 1}}));
    invalid.updateDirectNeighbor(1, 1); // Ordinary uint16 sequence rollover.
    assert(invalid.getRouting(1)->sequence == 1);
    std::cout << "Persistent routing state contracts passed\n";
}
