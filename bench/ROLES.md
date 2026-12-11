# What costs airtime when stations move?

A mobile station can keep a local routing table for its own messages and advertise
only itself. This reduces the number of relays whose routes depend on its position.
Keep relay mode on a mobile station if it is the only bridge between two groups.

## 64-node service test

The 60 fixed and 4 moving stations used the same schedule as [SERVICE.md](SERVICE.md).
Each of three seeds (91–93) has 55 send opportunities, one every 20 seconds.
Four mobile sources and one fixed source send 48 bytes to the same base. The
cross-branch scenario includes handoffs, a 35-second fade, a 200-second outage,
and a fixed relay failure and restart. Nine opportunities have no physical path.
The static control has no changes. The schedule counts rejected and busy sends.
RX means the application at the base received the payload. ACK means the sender
got end-to-end confirmation. RX30 counts receipts within 30 seconds.

| Scenario | Updates | Mobile role | RX / 165 | RX30 | ACK | Mean TX seconds per run |
|---|---|---|---:|---:|---:|---:|
| Static | Full | Relay | 165 | 161 | 164 | 1,276 |
| Static | Full | Endpoint | 163 | 154 | 159 | 1,321 |
| Cross-branch | Full | Relay | 78 | 28 | 27 | 8,355 |
| Cross-branch | Full | Endpoint | 120 | 40 | 46 | 5,720 |
| Cross-branch | Incremental | Relay | 92 | 32 | 33 | 7,676 |
| Cross-branch | Incremental | Endpoint | 132 | 74 | 85 | 4,190 |
| Nearby moves | Incremental | Relay | 117 | 59 | 63 | 4,704 |
| Nearby moves | Incremental | Endpoint | 133 | 77 | 88 | 3,507 |

TX seconds add all radios, including simultaneous activity. They measure transmit
cost, not wall time, channel utilization at one receiver, battery use or wakeups.
Only full updates run on boards. Incremental updates are a host experiment.
The mobile role is set before formation. Initial formation uses ideal conditions,
then requires correct routes and a quiet period with contention enabled. Formation
time and traffic are excluded. The setup uses SF8, a 25 ms tick during service,
no duty throttle and discrete connectivity changes. Timing after formation varies
by run. These are small, correlated samples for one workload, without a direct
managed-flooding baseline or a hardware trial.

## Why the network gets busy

With board-compatible full updates, the biggest cost depends on whether stations
move. Shares below use total transmit time across all three seeds.

| Traffic | Static relays | Cross-branch relays | Cross-branch endpoints |
|---|---:|---:|---:|
| Full tables | 7.1% | 45.6% | 64.2% |
| Destination sequence requests | 0% | 36.2% | 9.4% |
| HELLO | 66.9% | 8.4% | 12.6% |
| Table requests | 0.4% | 3.7% | 3.4% |
| DATA frames | 9.8% | 1.7% | 2.8% |
| End-to-end confirmations | 7.6% | 0.6% | 1.8% |

The remainder includes link ACKs and NACKs. Endpoints cut total TX cost by
31.5% during cross-branch movement. Sequence requests fell from 3,025 to 540
radio-seconds per run. Full tables barely changed (3,808 to 3,673), making them
the next target. Leave fixed stations as relays. Endpoint mode slightly hurt the
static control in this sample. Of 120 received during moves with endpoints, only
46 were confirmed. Treat a missing ACK as uncertain delivery.

For incremental updates in the cross-branch case, full tables still consume
42.6% of TX time and requests for a newer destination sequence number another
35.8%. DATA frames consume 2.1%, including headers and retries. With mobile
endpoints, the table share rises to 52.6% of a much smaller total, about 2,204
radio-seconds per run versus 3,270. The request share drops to 9.6%.
The median collision drop count goes from 15,006 to 5,677.
In static incremental runs, HELLO beacons account for 62.5%.

### What to change next

1. **Keep moves local.** Use fixed relays with independent short backup paths.
   Track the current attachment of a mobile station at one or two nearby relays.
   Test whether active senders can refresh that mapping on demand. Check both
   directions, especially the first message sent *to* a moved endpoint. Current
   trials send payloads toward a base, with only confirmations returning.
2. **Batch route changes and withdrawals.** In `queueRouteDelta`, changes to
   multiple destinations, removals, new direct routes and a missing base version
   can force a full snapshot. Send a small atomic list against a verified base.
   Keep the full snapshot fallback and the strict loop prevention rule. Check
   lost, reordered and incomplete updates in the simulator and a new TLA+ model.
3. **Slow down stable beacons.** Back off after stability and restart discovery
   on evidence of change. Coordinate this with neighbor expiry. Measure idle
   cost and the time to detect a silent failure together.
4. **Protect the return path.** A lost confirmation can trigger a needless
   resend. Test recently observed reverse paths and prioritize confirmations
   over background repairs. Preserve duplicate suppression and distinguish a
   missing confirmation from a known delivery failure.

### Repair experiments

Host-only switches leave route feasibility unchanged. Mode 1 combines same
or older forwarded requests for one destination within five seconds. Mode 2
drops a directed request at a dead end instead of converting it to a broadcast.
Originated fallback floods remain. Mode 3 combines both.

| Mobile role | Mode | RX | RX30 | ACK | Mean TX seconds |
|---|---:|---:|---:|---:|---:|
| Relay | 1 | 90 | 32 | 36 | 7,041 |
| Relay | 2 | 100 | 32 | 33 | 6,654 |
| Relay | 3 | 105 | 33 | 38 | 6,765 |
| Endpoint | 1 | 130 | 78 | 93 | 3,661 |
| Endpoint | 2 | 126 | 71 | 88 | 4,068 |
| Endpoint | 3 | 134 | 78 | 91 | 3,794 |

All rows use incremental updates and cross-branch movement. Mode 1 with
endpoints has the lowest cost but lost two deliveries versus endpoints alone.
There is insufficient evidence to enable it by default. The 12-node trials
also depend on placement. In the incremental tree, endpoint mode improved ACKs
from 172 to 179 of 220. In a line they stayed at 121. Extra relay links have a
cost even if they shorten a path.

## Routing choices and evidence

- [Meshtastic](https://meshtastic.org/docs/overview/mesh-algo/) learns a next hop
  for direct messages and falls back to managed flooding. Test both sparse chats
  and repeated conversations before comparing the cost of maintaining routes.
- [Babel, RFC 8966](https://www.rfc-editor.org/rfc/rfc8966.html#section-3.8)
  limits forwarded sequence requests and suppresses duplicates. DTP's experiment
  retains explicit floods, so it only tests part of that design.
- [Collection Tree Protocol](https://collaborate.princeton.edu/en/publications/collection-tree-protocol/)
  reports 73% fewer beacons than standard beaconing in low-power collection
  networks. That result cannot be assumed for this LoRa mesh.
- [ETX](https://pdos.csail.mit.edu/~decouto/my-papers/mobicom03.pdf) ranks links
  by expected transmissions, including retries and losses in both directions.
  Start by testing this as a tie-breaker among already safe routes.

## Reproduction

Build the simulator C++ host node and set `BIN` to its absolute path. From the
repository root, use the simulator Python environment. The report checks that
replays match prior event records, counts each scenario once, and calculates
airtime shares from the sum of TX milliseconds per frame type.

```sh
export PYTHONPATH=simulator
python3 bench/roles_report.py
python3 bench/mobile_service.py --binary "$BIN" --endpoint
python3 bench/mobile_service.py --binary "$BIN" --layouts static local large --seeds 91 92 93 --endpoint
python3 bench/mobile_service.py --binary "$BIN" --layouts static local --seeds 91 92 93 --delta-only
for role in "" "--endpoint"; do
  python3 bench/mobile_service.py --binary "$BIN" --layouts static large --seeds 91 92 93 --full-only $role
  python3 bench/mobile_service.py --binary "$BIN" --layouts large --seeds 91 92 93 --delta-only --repair 0 1 2 3 $role
done
```

The role is opt-in via [Bluetooth](../BLUETOOTH_PROTOCOL.md). It withdraws
advertised transit routes and stops forwarding sequence requests for others.
It still learns routes, originates repairs for itself and can finish data
forwarding while old routes expire. It does not change board beacon timing.
Reboot restores relay mode. No new formal proof covers this switch.
