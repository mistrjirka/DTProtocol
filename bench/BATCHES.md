# Batched route changes and lower idle traffic

For the moving 64-node network, use the new firmware option on fixed relays
and set each of the four moving stations to **Mobile endpoint**. Keep relay
mode on any station that is the only bridge between two groups.

## Results on fresh seeds

Seeds 94–96 were held out until after testing the individual changes on
91–93. Each row has 165 scheduled sends of 48 bytes to the base station.
The sender requests end-to-end confirmation. A missing confirmation does
not tell the sender whether a message arrived. RX30 is the count of messages
received within 30 seconds. TX is mean total radio transmit time per run.

| 60 fixed and 4 moving | Received | RX30 | Confirmed | Confirmed in 30 s | TX seconds |
|---|---:|---:|---:|---:|---:|
| Original full tables, all relays | 72 | 29 | 32 | 25 | 8,221 |
| New firmware option, all relays | 77 | 36 | 40 | 29 | 7,435 |
| Earlier single changes, mobile endpoints | 126 | 79 | 92 | 66 | 3,887 |
| New firmware option, mobile endpoints | 144 | 118 | 130 | 108 | 1,974 |

The last two rows isolate the changes with identical roles. Mean full-table
transmit time fell from 2,075 to 352 seconds. The batches used 157 seconds.
Sequence requests still cost 317 seconds, slightly more than the earlier 300.
Beacon cost fell from 774 to 598. Nine scheduled sends lacked a physical path
at submission. They remain in the denominator, as do rejected and busy sends.
The all-relay results show why the role matters. Moving relays still generate
large repair waves even when table updates are cheap.

## Individual changes on seeds 91–93

All rows here have four endpoints and the same three seeds per scenario.

| Scenario | Configuration | Received | RX30 | Confirmed | TX seconds |
|---|---|---:|---:|---:|---:|
| Cross-branch | Single changes | 132 | 74 | 85 | 4,190 |
| Cross-branch | Batch only | 129 | 96 | 108 | 3,231 |
| Cross-branch | Batch + skip matching replies | 142 | 115 | 123 | 2,672 |
| Cross-branch | Both + slower stable beacons | 145 | 113 | 123 | 1,943 |
| Nearby moves | Single changes | 133 | 77 | 88 | 3,507 |
| Nearby moves | All three | 136 | 119 | 123 | 2,718 |
| Static | Single changes | 165 | 159 | 162 | 1,318 |
| Static | All three | 165 | 164 | 164 | 752 |

The slower beacons saved another 27% in the cross-branch runs but cost two
on-time deliveries versus just skipping matching replies. Time to discover
a silent new neighbor may increase. Long intervals can also trigger a probe
after one missed beacon. The option leaves neighbor expiry unchanged. It does
not enable the separate host-only experiments in sequence request forwarding.

## What runs on a board

Build the whole firmware with `-DDTP_BATCH_ROUTES` to opt in. With the flag
absent the board retains the original full-table behavior. The role switch
uses the earlier [Bluetooth contract](../BLUETOOTH_PROTOCOL.md) and returns
to relay on reboot. No phone change is needed for the new firmware option.

- **Batch.** A frame of type `0x4B` carries a 12-byte header with sender
  generation, new version, base version and count. Each edit is a five-byte
  route record. Zero sequence and zero distance together withdraw a route.
  The sender keeps one previous broadcast table and one replayable patch.
  A full table is sent if the patch is too large, would not save space or
  cannot use the receiver's base. New arrivals can request a full table.
  A receiver validates length, strictly increasing IDs and every record
  before applying all edits in one route rebuild. Wrong or missing bases
  trigger repair. Old firmware can ignore the batch and request a full table
  after the next HELLO. Mixed deployments can therefore be slower.
- **Matching probe.** A reliable table request already gets a link ACK.
  A receiver reporting the exact current generation and version would
  discard another copy. The relay skips this redundant reply. A missing
  or different digest still allows repair.
- **Beacons.** After 60 seconds without a local routing change, connected
  stationary relays schedule their next beacon every 16–24 seconds instead
  of 8–12. A change restores the normal schedule at the next timer reset.
  Suspicion starts at 30 seconds and normal hard expiry at 120 seconds.
  Mobile hints, endpoints and duty-cycle minimum intervals take precedence.

## Test conditions and limits

These are C++ host simulations using [the previous service schedule](ROLES.md).
SF8, 125 kHz, 25 ms service ticks, simulated contention and no duty throttle.
Initial formation is idealized. For the service comparison, roles are set
before warm-up and new routing features are switched on after the same
route and quiet checks. The fixed relay loss lasts 200 seconds. The protocol
restarts on that relay. Roles and the simulated radio topology are independent.
Airtime adds all transmitters, including overlapping transmissions. No device
battery, RF collision or actual wakeup costs were measured in these runs.

[The bounded TLA+ checks](../formal/README.md) cover atomic reconstruction
on one link and eventual convergence given fair full repairs. They do not
prove the firmware correct or bound delivery time. Wire tests exercise
truncation, duplicates, malformed withdrawals, loss, reordering, stale
bases, mixed receivers, expiry and reconnection.

## What still fails

Over all six cross-branch runs using the new option and mobile endpoints,
the base received 289 of 330 messages. Of those, 231 arrived within 30 seconds.
Senders saw 253 confirmations. The 41 missing messages include 15 submitted
without a physical path, four busy senders, six rejections while a physical
path existed and 16 other attempts that did not arrive.

All six messages submitted the instant a mobile switched branches failed.
All six submitted on an overlapping handoff were confirmed. After a
200-second outage, the first message at reconnection was rejected in all
six runs. The events involve different sources and paths. These observations
identify where to test a bounded sender queue and local route refresh.
Deferring a message must still count time from the original button press.

## Permanent loss of relay 16

The 64 fixed nodes here use a different [service test](SERVICE.md). Each run
loses relay 16 permanently. The application tries from node 32 to 8, retries
on the next available ten-second slot after failure and stops on confirmation.
The new build uses the firmware option from boot, including during formation.
The earlier single-change control switches on after warm-up. These three-seed
medians include the time until a sender can submit a message.

| Alternate path | Single changes, first receipt | New option, first receipt | New option, runs confirmed |
|---|---:|---:|---:|
| Same hop count | 22.2 s | 18.8 s | 3/3 |
| One extra hop | 353.8 s | 337.4 s | 2/3 |

All equal-path runs with the new option settled within 180 seconds. With
the longer detour, none of the three configurations had 60 seconds of
consistently correct network-wide routes by 900 seconds. The earlier
single-change configuration confirmed in all three trials. The new option
still generated 24,661–27,940 sequence requests per detour trial.

Two simulator-only experiments tested whether less repair traffic solves this.
Combining repeated forwarded requests for the same destination within five
seconds reduced the median count from 27,136 to 22,443 but increased time
to first receipt from 337 to 395 seconds. Also preventing failed directed
requests from turning into broadcasts reduced the count to 16,148 and
increased time to 479 seconds. Both variants got confirmations in all three
runs. Neither restored all routes within the test window. They remain off.

The Heltec build grew from 993,217 to 997,117 flash bytes. The reported static
RAM footprint was unchanged. The table copy and patch vectors also use heap
memory at runtime. Peak heap use was not measured. The watch and RP2040
builds also compiled. These were build checks only.

## Reproduction

Run from the repository root with the simulator Python environment.
The first binary lets the harness switch on improvements after warm-up.
The second compiles them in from boot, as on a board. Each benchmark prints
JSON lines. The report reads the [saved trials](batches/) and earlier controls.

```sh
export PYTHONPATH=simulator
cmake -S simulator/cpp -B /tmp/dtp-test -DCMAKE_CXX_FLAGS=-O2
cmake --build /tmp/dtp-test --parallel 8
export DTP_CPP_NODE=/tmp/dtp-test/dtprotocol_host_node
ctest --test-dir /tmp/dtp-test --output-on-failure
python3 -m pytest simulator/tests -q
python3 formal/check.py
python3 bench/batch_report.py

for opts in "--full-only" "--endpoint --delta-only" "--batch --maintenance 3" "--endpoint --batch --maintenance 3"; do
  python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts large --seeds 94 95 96 $opts
done
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts large static --seeds 91 92 93 --endpoint --batch --maintenance 0 1 3
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts local --seeds 91 92 93 --endpoint --batch --maintenance 0 3
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts large --seeds 91 92 93 --batch
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts large --seeds 91 92 93 --endpoint --batch --repair 1 3
cmake -S simulator/cpp -B /tmp/dtp-boot -DCMAKE_CXX_FLAGS="-O2 -DDTP_BATCH_ROUTES"
cmake --build /tmp/dtp-boot --target dtprotocol_host_node --parallel 8
python3 bench/batch_recovery.py --binary /tmp/dtp-boot/dtprotocol_host_node
python3 bench/batch_recovery.py --binary /tmp/dtp-boot/dtprotocol_host_node --cases detour --repair 1 3
```
