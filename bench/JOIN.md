# Adding one node to a running mesh

In a 32-node tree, the newcomer could submit a 48-byte message after 3.5 s. It arrived after 12.4 s and the sender received confirmation after 19.8 s. The median time for every existing node to have a route back was 50 s. One message took 84.5 s to confirm. All five succeeded.

These are simulations using the actual C++ routing and link code. No new firmware went on the radios. All times start when the new protocol instance starts. They exclude board boot, pairing and initial mesh formation.

## What changes for active users

The new radio joins next to the root and sends one 48-byte message as soon as it has a route to node 2. At the same time, node 3 tries to send 48 bytes to node 2 once every 10 seconds. A sender with a pending message skips that slot. Each run has an identical control without a newcomer. The table shows medians for the newcomer and the aggregate change in existing confirmations. A confirmation that arrives late can count in the next minute.

| Existing nodes | Trials | Submit | Delivered | Confirmed | Existing confirmations in minute 1, control → join | Change over 3 min |
|---|---:|---:|---:|---:|---:|---:|
| 4 tree | 10 | 2.0 s | 3.7 s | 10.7 s | 60 → 37 | −15% |
| 8 tree | 10 | 2.3 s | 8.9 s | 14.8 s | 60 → 39 | −18% |
| 16 tree | 5 | 2.5 s | 6.4 s | 10.3 s | 27 → 12 | −20% |
| 32 tree | 5 | 3.5 s | 12.4 s | 19.8 s | 26 → 5 | −32% |
| 4 mutually audible | 10 | 2.0 s | 3.8 s | 7.0 s | 60 → 51 | −4% |
| 8 mutually audible | 10 | 1.8 s | 9.8 s | 19.6 s | 60 → 27 | −32% |

All 50 first messages in this table were confirmed, 40 within 30 s. The rows use different sample sizes. The nonmonotonic timings reflect queue and collision timing. They are unsuitable as guarantees. These changes apply to the offered traffic above. They do not measure saturated bandwidth.

## Cost of joining even if the new node stays silent

Separate matched idle runs measure just the automatic routing traffic. We summed each radio's transmit duration and subtracted the no-join total for the same seed. Simultaneous transmissions on different branches count separately. A total of 87 radio-seconds in a minute does not mean an 87-second wait. The new radio's own time is part of that total. The "existing traffic" column comes from a second comparison with normal background traffic and no application message from the newcomer.

| Existing nodes | New radio TX in minute 1 | Whole mesh extra TX in minute 1 | Extra TX over 3 min | Existing traffic in minute 1, control → silent join |
|---|---:|---:|---:|---:|
| 4 tree | 1.15 s | 3.47 s | 4.73 s | 60 → 53 |
| 8 tree | 1.54 s | 6.65 s | 7.78 s | 60 → 39 |
| 16 tree | 1.73 s | 20.67 s | 22.37 s | 27 → 18 |
| 32 tree | 3.71 s | 86.98 s | 88.86 s | 26 → 10 |
| 4 mutually audible | 1.84 s | 5.94 s | 7.52 s | 60 → 53 |
| 8 mutually audible | 4.59 s | 37.33 s | 59.38 s | 60 → 34 |

For comparison, existing two-hop traffic on the 32-node tree used about 2.16 extra radio-seconds per confirmed message, estimated from the total difference between loaded and idle controls divided by confirmations. At 8 nodes that was 1.47 radio-seconds in the tree and 0.70 in the fully connected network. This includes retries and any change in background control traffic. It excludes receive energy.

## Why this happens

When a node learns a route it advertises a changed table. A peer with an older version can request a complete copy. See [the snapshot sender](../lib/DTPK/DTPKControl.cpp) and [HELLO processing](../lib/DTPK/DTPKReceive.cpp). In the 32-node tree, full routing snapshots alone accounted for 84.7% of the extra transmit time over three minutes. The median increase was 111 snapshot frames. A silent join already removed 16 of 26 first-minute confirmations. Sending the first message removed another five.

One frame holds 46 route records. The 255-byte limit leaves 233 bytes after the 8-byte MAC, 3-byte LCMM and 11-byte snapshot headers. Each record costs 5 bytes. With complete routing, 48 total nodes means 47 other destinations, so snapshots split across two frames. In a separate ideal-start comparison the median incremental snapshot count went from 161 for 46 → 47 nodes to 414 for 47 → 48. Extra transmit time over 180 s rose from 171 to 312 radio-seconds. Only three seeds per size, so the exact jump can vary.

**Recommendation.** Allow messages as soon as a usable route exists. A 15-second hold after startup pushed the 32-node median confirmation from 19.8 to 35.1 s for just one additional existing confirmation in minute 1 across five runs. The next protocol experiment should send just the changed route to neighbors that have the previous version, with a full snapshot on a version gap. Give the new peer a complete table. See the [follow-up simulation and results](DELTAS.md).

## Larger networks and recovery

None of the five fully connected 16-node trials or three 64-node trees passed the strict readiness check in six minutes. We also let firmware form routes under ideal conditions, then enabled collisions and carrier sensing at least 80 s before the join, requiring the same readiness checks. This worked for the 64-node trees and the 46/47 boundary checks. The dense 16-node case still did not qualify in three attempts. This does not establish a hard node limit.

In that **artificially initialized 64-node tree** all three new messages succeeded. Median submission, delivery and confirmation were 7.0, 18.9 and 25.6 s. Existing confirmations over three minutes fell from 53 to 7, or from 53 to 20 with a silent join. The mesh transmitted an extra 704 radio-seconds for a silent join. Routing snapshots accounted for 93% of that cost.

Ten-minute repeats used the same first three seeds per row. Each cell shows existing confirmations with no join → with one immediate send by the newcomer. The 64-node case remained affected for several minutes. Delayed confirmations can spill into later windows.

| Topology | Minute 1 | Minute 2 | Minute 3 | Minutes 4–5 | Minutes 6–10 |
|---|---:|---:|---:|---:|---:|
| 8 mutually audible | 18 → 5 | 18 → 8 | 18 → 17 | 36 → 36 | 89 → 87 |
| 32 tree | 15 → 2 | 17 → 10 | 16 → 18 | 36 → 33 | 85 → 89 |
| 64 tree, ideal start | 18 → 2 | 18 → 2 | 17 → 3 | 36 → 25 | 89 → 85 |

## Reproduce

From the repository root, build the host node and run the paired cases. The last command summarizes all checked-in [raw results](growth/) when invoked without file arguments.

```sh
cmake -S simulator/cpp -B simulator/cpp/build-audit
cmake --build simulator/cpp/build-audit --parallel 6
PYTHONPATH=simulator python3 bench/join.py --quiet --sizes 32 --kinds tree --scenarios control active idle passive silent alone edge local delay > /tmp/joins.jsonl
python3 bench/join_report.py /tmp/joins.jsonl
python3 bench/join_report.py
```

- The main runs use seeds 91–100 for 4 and 8 nodes, 91–95 for 16 and 32. The 64-node, boundary, sensitivity and long runs use 91–93. Repeated scenarios use the same deterministic warmup per seed. The 360 s gate requires two correct all-pairs path audits 10 s apart and at least 20 s of HELLO-only traffic. A failed gate does not count as a failed message.
- In the tree node i connects to its integer parent floor(i/2). The newcomer connects only to node 1. In the dense case all radios can hear one another. The first usable route can be indirect even when a direct physical link exists. Route availability is sampled every 500 ms, inbound coverage every 2 s. The first DATA goes out through the ordinary firmware queue. Delivery checks both packet identity and exact payload. The 90 s new sender and 60 s background timeouts are firmware inputs. A late delivery after timeout is not a successful acknowledgment.
- Scenarios are paired within each seed. `idle` and `passive` isolate join airtime. `control`, `silent` and `active` compare ongoing traffic alone, with a silent newcomer and with a newcomer sending once. `alone` excludes existing traffic, `edge` joins at the last leaf and sends to the root, `local` targets the root with ongoing traffic, and `delay` waits until at least 15 s after boot. Use `--duration 600` for the long runs and `--bootstrap` for ideal starts.
- The host runs unmodified DTPK and LCMM with SF8, 125 kHz, CR 4/7, k=20, a 25 ms scheduler tick and no duty-cycle throttle. Direct powers are synthetic, −55 to −68 dBm. The capture model uses a 5 dB margin and 2 ms window. Physical neighbors sense an already active transmission at send time, with 20 ms sensing and 25–250 ms backoff. Hidden terminals can collide. This does not reproduce an interrupt in the middle of the real radio's sample window. The host command is opt-in. The existing simulator defaults and device firmware are unchanged.
- At a finer 10 ms tick, the 8-node dense case still showed a large slowdown. Across those three seeds, adding one sender reduced background confirmations over 180 s from 54 to 17 in the dense mesh and from 53 to 48 in the tree. Without sensing, the dense control never reached the quiet gate in those seeds. Exact latency and node limits need physical validation.

The measurements and report use [join.py](join.py) and [join_report.py](join_report.py). Tests passed for all 22 native contracts and 354 simulator tests.
