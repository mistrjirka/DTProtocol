// Concrete replay of the route-restart counterexample against the real C++
// routing database. This is a known limitation reproducer, not a passing
// assertion that routes are loop free after reboot.
#include <CrystDatabase.h>

#include <cassert>
#include <iostream>

int main() {
    constexpr uint16_t destination = 1;
    CrystDatabase a(2);
    CrystDatabase b(3);

    a.updateDirectNeighbor(destination, 1);
    a.noteAdvertisedRoutes();
    const auto aSnapshot = a.getListOfRoutesV2();
    b.updateFromCrystPacket(2, 20, aSnapshot.data(), aSnapshot.size());

    b.noteAdvertisedRoutes();
    const auto delayedB = b.getListOfRoutesV2();

    // A reboots, loses its feasible-distance history and receives B's
    // advertisement before B receives A's new incarnation.
    CrystDatabase rebootedA(2);
    rebootedA.updateFromCrystPacket(3, 30, delayedB.data(), delayedB.size());

    const RoutingRecord* aRoute = rebootedA.getRouting(destination);
    const RoutingRecord* bRoute = b.getRouting(destination);
    assert(aRoute != nullptr && bRoute != nullptr);
    assert(aRoute->router == 3 && aRoute->distance == 3);
    assert(bRoute->router == 2 && bRoute->distance == 2);
    std::cout << "KNOWN RESTART COUNTEREXAMPLE: destination 1: "
              << "A(2)->3, distance " << unsigned(aRoute->distance)
              << "; B(3)->2, distance " << unsigned(bRoute->distance)
              << ". Selected routes form A->B->A.\n";

    // Fresh boot information eventually repairs this particular cycle.
    b.updateDirectNeighbor(2, 21, true);
    assert(b.getRouting(destination) == nullptr);
    return 0;
}
