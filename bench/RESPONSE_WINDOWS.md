# Let the next reply finish before sending a beacon

**Result for a confirmed stream over two hops at 30%:** 24.35 → 30.57 delivered B/s. The repeated-message policy won 47 of 50 paired runs. The mean number of receptions lost to collisions fell from 29.1 to 16.7 per two minutes. The cost was longer gaps between discovery beacons. The policy stays off by default and exists only in the C++ host simulator.

## What changes

After a successful link acknowledgment, a node can postpone its own queued discovery beacon (HELLO). Data, acknowledgments, retransmissions and route repair stay eligible. There is no new packet, shared clock or reservation that other nodes must honor. An unrelated transmitter can still collide.

* Only confirmed single messages and their end-to-end acknowledgments qualify. A failed link attempt opens no window.
* In repeated mode a second distinct message must succeed within eight seconds with the same source, destination, next hop, sequence and packet type. The node keeps one previous success for data and one for acknowledgments. A change of next hop, an intervening flow of the same type or a long retry can break the pattern. This costs constant memory.
* A direct exchange gets up to 300 ms. A relayed exchange gets up to 2200 ms to cover forwarding and the next data turn. The code estimates three link ACK airtimes plus 20 ms for direct traffic, or two maximum frame airtimes plus three link ACK airtimes and 100 ms for relayed traffic, then applies the cap. These are experimental budgets.
* A window cannot be extended while active. A beacon submitted at least 10 s ago prevents a new window. This age check happens when the window opens. An earlier version interrupted it at the deadline, sometimes placing the beacon inside the reply.
* Ten seconds is **not** a guarantee of beacon delivery or even submission. After the window, other frames, duty limits and contention can still delay a beacon. At 30% on two hops the median longest observed gap at the destination grew from 6.2 to 14.5 s across the 50 fixed-link trials.

## Discovery under load

A fourth node starts next to the busy destination at 15 s, then loses that link and moves next to the source at 65 s. The three-node stream continues. We sample every 250 ms until both new neighbors have direct routes to each other. These are local route times. They do not measure end-to-end delivery to the moving peer. All 50 runs per configuration found both direct routes before the respective observation windows closed.

| Repeated policy | Stream without newcomer B/s | Stream with newcomer B/s | Median join | Median after move | 90th percentile after move | Within 10 s of move |
|---|---:|---:|---:|---:|---:|---:|
| Off | 24.35 | 17.73 | 1.75 s | 3.75 s | 12.75 s | 41/50 |
| 6 s age limit | 26.89 | 19.11 | 1.75 s | 4.25 s | 14.25 s | 42/50 |
| 10 s age limit | 30.57 | 19.60 | 2.00 s | 4.13 s | 14.75 s | 39/50 |

These runs use seeds 301–350. The 10 s policy gained 6.23 B/s on average without the newcomer and 1.87 B/s with it. Paired differences have approximate two-standard-error margins of 0.84 and 1.10 B/s. Two fewer fast reconnections in this sample do not establish a population failure rate.

## Other conditions

Independent seeds 201–220, 20 runs per setting. Mean delivered application bytes/s, with one outstanding confirmed 184-byte message. Unless marked otherwise, the limit is 30%, SF8 and no added loss. All rows use the same 10 s age limit for both variants.

| Test | Off | Every eligible exchange | Repeated only |
|---|---:|---:|---:|
| Direct | 57.42 | 58.11 | 58.27 |
| Direct, 50% | 91.62 | 95.99 | 94.91 |
| Direct, 100% | 56.27 | 95.60 | 86.48 |
| Two hops | 24.23 | 32.20 | 30.36 |
| Two hops, 50% | 20.70 | 34.19 | 27.45 |
| Two hops, 100% | 22.92 | 38.56 | 31.36 |
| Two hops, 32 bytes | 7.17 | 10.05 | 9.45 |
| Two hops, 5% independent added loss | 18.71 | 24.23 | 20.62 |
| Two hops, SF7 | 26.60 | 41.09 | 40.40 |
| Two hops, SF9 | 12.04 | 10.35 | 12.11 |
| Three hops | 16.33 | 16.02 | 16.33 |

The SF9 and three-hop results give no useful evidence of a speedup for repeated mode. The [earlier activity guard](ISLANDS.md) also achieved higher peak rates in some tests but interfered with isolated messages.

## Ten-node check

We repeated the [island experiment](ISLANDS.md) with one and two bridges, stationary devices, moves in both directions and a severed primary bridge. All 80 paired runs with repeated mode matched the baseline on every recorded measurement, including sampled route changes, delivery counts, timing and routing airtime. Sparse messages 60 s apart deliberately leave the repeated mode inactive. This tests that those operations are preserved. It cannot establish how ten simultaneous streams scale.

With one bridge and movement from node 2 to node 3, activating the window for every eligible exchange reduced timely deliveries to mobile 5 from 8/30 to 4/30. Repeated mode kept 8/30. The original stale-route problem remains. No handoff experiment was enabled here.

## Reproduce

The C++ host runs the routing and link code with simulated radio timing and contention. Use 125 kHz and coding rate 4/7. Each stream runs for 120 s after route warm-up. The additional 720-run parameter sweep uses seeds 101–120, separate from the reported checks. The experiments do not establish hardware performance, TCP throughput or formal protocol properties.

```sh
cmake -S simulator/cpp -B /tmp/dtp-build -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/dtp-build -j8
export PYTHONPATH=simulator:bench
b=/tmp/dtp-build/dtprotocol_host_node
python3 bench/response_windows.py --binary "$b" --sweep > sweep.jsonl
python3 bench/response_windows.py --binary "$b" > profiles.jsonl
python3 bench/response_windows.py --binary "$b" --mobility --seeds 50 > mobility.jsonl
python3 bench/islands.py --binary "$b" --changes still equal reverse cut --traffic-only > baseline.jsonl
python3 bench/islands.py --binary "$b" --changes still equal reverse cut --traffic-only --window 10000 > single.jsonl
python3 bench/islands.py --binary "$b" --changes still equal reverse cut --traffic-only --window 10000 --repeated > repeated.jsonl
```

[Stream results by seed](ack/windows.csv) and [island results by seed](ack/window-islands.csv). The window column stores the beacon age limit in milliseconds, with zero disabling the experiment. Stream bytes count distinct payloads at the destination. The maximum beacon gap includes partial gaps at each edge of the observation. Island delivery counts use a 30 s deadline.
