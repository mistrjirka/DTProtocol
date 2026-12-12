# Bounded routing checks with TLA+

TLA+ found a real restart defect in the advertised-route feasibility rule.
Persisting the advertised bounds removes that counterexample in the checked
model. This is a bounded safety result, not a proof of the complete firmware.

## Original routing checks

The TLA+ tools 1.7.4 release checked these four original configurations. Exact tool/model fingerprints and
counts are in [results.json](results.json).

| Configuration | Distinct states | Result |
| --- | ---: | --- |
| Strict feasibility, no restart | 35,877 | No routing cycle found |
| Deliberately relaxed `<=` rule | 4,145 before failure | Expected routing cycle |
| Strict rule, restart forgets advertised bounds | 1,795 before failure | Expected routing cycle |
| Strict rule, restart preserves advertised bounds | 107,631 | No routing cycle found |

The negative controls are intentional. The runner fails if either stops finding
its expected counterexample, or if a positive configuration reports an error.

## The defect and its implementation fix

Suppose destination 1 is reached directly by relay 2. Relay 3 learns destination
1 through relay 2. Relay 2 restarts while relay 3 still retains its old route.

If relay 2 forgets what it previously advertised, it can accept relay 3's stale
route back to destination 1. The forwarding chain becomes `2 -> 3 -> 2` until
later control traffic repairs it. A correct-looking cached distance alone does
not detect this cycle.

The model tracks each router's last advertised destination generation and
smallest advertised distance. The production library now saves those bounds
before publishing a CRYST snapshot, restores them before accepting traffic after
restart, and saves an advanced local source generation before using it. It
restores history, not live routes. Active routes must be learned again.

| Model operation/state | Production counterpart |
| --- | --- |
| Candidate table | `CrystDatabase::routesByNeighbor` |
| Feasibility generation/distance | `CrystDatabase::feasibility` |
| Strict comparison | `CrystDatabase::candidateFeasible()` |
| Route choice | Shortest feasible route, then stable node-ID tie-break |
| Advertise and update bound | `noteAdvertisedRoutes()` before `queueCrystSnapshot()` |
| Preserve bound on restart | `getFeasibilityState()` / `restoreFeasibilityState()` |
| Commit before publishing | `DTPK::persistRoutingState()` |
| Origin advance | `applyPendingOriginSequence()` |

`route_restart_repro.cpp` retains the original lost-history example against the
real database. The native `persistent_routing_state_contract` tests both the
original cycle and rejection after restore. The Python
`test_persistent_routing.py` exercises the full C++ process, storage failure,
retry, reboot restoration and the runtime source-generation update.

## Scope of the original loop check

The model explores three nodes, one destination, two destination generations,
at most two distinct in-flight advertisements, and at most one relay restart.
Messages can be delayed, dropped, duplicated and reordered. Candidate expiry is
local. The origin can advance its generation.

The model omits CRYST version filtering and accepts stale advertisements, which
adds message schedules to the abstraction. Route choice follows the current
code: freshness determines feasibility, while distance chooses among feasible
candidates. It does not always choose the newest candidate.

The model does not check all network sizes, liveness under loss, delivery
guarantees, fragmentation, ACK ownership, queue limits, compression, finite-width
sequence ambiguity, physical flash atomicity or radio timing. It models
successful persistence as atomic. Board storage must implement that contract
or stop the radio when recovery cannot establish valid state.

The uint16 source sequence has a half-range comparison rule. The native tests
include ordinary wrap from 65535 to 1. This bounded TLA+ model uses increasing
integers and does not prove behavior after arbitrarily long disconnection or
large sequence jumps.

## Incremental routing experiment

The old loop check never inspects versioned tables. It cannot catch a receiver that labels an incorrect table with the current version. [RouteDelta.tla](RouteDelta.tla) checks this second question on one directed link. See also the [invariant comparison and topology tests](../bench/CHURN.md).

| Configuration | Distinct states | TLC result |
|---|---:|---|
| Single-record reconstruction | 1,010,836 | No violation |
| Batch reconstruction with removals | 2,028,764 | No violation |
| Omit a removal from a batch | 72,272 before failure | Incorrect table |
| Stable link with fair full-table repair after batches | 110,748 | Eventual synchronization |
| Ignore the base version | 93,465 before failure | Incorrect table |
| Ignore the sender generation | 290,031 before failure | Incorrect table |
| Send a patch despite a simultaneous removal | 36,027 before failure | Incorrect table |
| Stable link with fair full-table repair | 65,584 | Eventual synchronization |
| Remove the fairness assumptions | Counterexample | Synchronization can stall forever |

The model tracks two destinations. Each can be absent or have one of two distinct record values. The safety configuration permits three changes, version increments of one or two, one sender restart that reuses version numbers, repeated receiver cache loss and two distinct in-flight messages. Delivery can be delayed, duplicated, reordered or lost. A message carries the full expected answer as reference state for the checker. The original delta reads one changed record. With `Batch = TRUE`, the receiver applies all changed keys together, including removals. The model accepts every non-empty diff, including those that the implementation would replace with a smaller full snapshot. It assumes complete validated frames. The model does not cover the beacon schedule or link acknowledgments.

- **SnapshotEquivalent** requires the installed records to equal the sender's full snapshot at the accepted generation and version. The receiver may still be behind.
- **CurrentConsistent** requires exact equality with the current sender table whenever both identities match.
- **Converges** checks eventual synchronization with up to two changes. After the stable phase starts the sender stops changing and the receiver stops expiring. Fairness requires eventual space for a repair, an offer of the latest full table when needed, and eventual delivery when repeatedly enabled. This assumes a functioning repair path. It gives no time limit or guarantee that real queues, timers and radios provide those conditions.

A full snapshot establishes equality. A correct patch replaces or removes every changed record relative to that same base. Retained records must already equal the target. A mismatched patch cannot affect the table. On that basis, an accepted patch should give the ordinary route selection code the same usable candidate set as the equivalent full snapshot. The [wire tests](../simulator/tests/test_wire_hardening.py) exercise a restart trace from the model, delayed updates during chunk assembly, missed broadcasts and withdrawal.

The two models are separate bounded checks. There is no machine-checked refinement between them or from the C++ implementation. The link model abstracts complete snapshots as atomic, assumes honest immutable versions and omits rollover, real fragment buffers, filtered destinations, HELLO timing, repair queues and replay-cache implementation. A delayed full snapshot after expiry can temporarily restore old information. The invariants do not imply that every physically unreachable destination disappears immediately.

## Storage contract

A successful writer callback means that the entire supplied state is durable
before return. A failed/interrupted write must either preserve the last valid
record or make the next boot refuse protocol startup. The CRC detects damaged
records but does not by itself distinguish a fresh device from erased storage.

The board adapters satisfy this differently:

- ESP32 watch/Heltec use a committed NVS blob.
- RP2040 verifies fresh flash bytes after each write. Because its single EEPROM
  sector is not a journal, blank or invalid state keeps the radio offline and
  requires explicit whole-domain provisioning.

The serialized state uses 14 fixed bytes plus 5 bytes per retained destination.
A 4 KiB record holds 816 historical destinations. Bounds cannot be dropped just
because a node is currently absent. Stable snapshots do not cause repeated
protocol writes, but flash latency and endurance require device measurements.

Integrations that omit the optional persistence callback remain source
compatible, but cannot claim the restart safety result. Upgrading a previously
volatile network requires a coordinated restart of the entire routing domain.
An individual first-time migration has no old bounds to restore.

## Run

Java 11 or newer is required. The runner downloads the pinned jar if absent,
verifies its SHA-256, runs every configuration, and checks expected outcomes.

```sh
python3 formal/check.py
# Or use an existing verified tool installation:
python3 formal/check.py --jar /path/to/tla2tools.jar
```

Per-case logs go under `simulator/results/tla/`. The GitHub workflow includes this
check separately from C++ tests and sanitizers.

## Primary references

- [Lamport: high-level view of TLA+](https://lamport.azurewebsites.net/tla/high-level-view.html)
- [Official TLC command-line documentation](https://github.com/tlaplus/tlaplus/blob/master/USE.md)
- [Pinned TLA+ tools release](https://github.com/tlaplus/tlaplus/releases/tag/v1.7.4)

## Deferred link acknowledgments

`DeferredAck.tla` checks a two-slot FIFO against an independently aged set of
(peer, ID) pairs. The clock wraps every four ticks and entries expire after
two ticks. The model explores duplicate denials, successful repeats, permanent
errors, draining and expiry. The negative control collapses two peers with the
same ID and must violate `QueueMatches`. This model assumes clock ticks and
service opportunities. It does not model radio progress, packet loss, MCU
callbacks, ID reuse across restarts or end-to-end delivery. The host contracts
exercise the four-slot C++ implementation and its unsigned millisecond clock.
