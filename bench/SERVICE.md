# How long until a message arrives?

These are C++ host simulations. A short packet can arrive long before all routes are correct. Conversely, a physical detour may exist for minutes before a sender can use it. The two most useful measurements are elapsed time to verified application delivery and the fraction of attempts delivered within a user deadline.

## 64 stationary nodes, one sender at a time

All packets contain 48 pseudorandom bytes and request end-to-end confirmation. The sender waits for its callback, then pauses for 2–5 seconds before the next submission. The route lengths are shuffled in each round. Each row has 30 attempts per protocol, five per seed across six seeds. Times start at submission. The 90th percentile is the nearest rank among received messages. Delivery and confirmation medians use their own successful samples. A packet can arrive after the sender reports failure.

| Hops | Original delivery, s | Incremental delivery, s | Incremental 90th percentile, s | Incremental confirmation, s | Delivered / confirmed, incremental |
|---:|---:|---:|---:|---:|---:|
| 1 | 0.44 | 0.44 | 4.02 | 0.71 | 30 / 30 |
| 2 | 0.88 | 0.88 | 4.91 | 1.42 | 30 / 30 |
| 4 | 5.74 | 4.57 | 15.09 | 6.58 | 30 / 30 |
| 6 | 6.33 | 6.08 | 42.65 | 14.27 | 29 / 29 |
| 8 | 7.13 | 11.04 | 61.40 | 12.85 | 30 / 27 |
| 11 | 8.50 | 8.51 | 32.58 | 18.07 | 30 / 30 |

The original protocol delivered 180 of 180 and confirmed 172. The incremental experiment delivered 179 and confirmed 176. It did not consistently accelerate established traffic. Each distance uses one particular path from node 64 in a binary tree. The destinations are 32, 16, 4, 1, 7 and 63 respectively. Interference, queue timing and retries vary along these paths. The 11-hop result does not imply that adding hops helps.

## One radio permanently disappears

A radio loses power at time zero. We immediately submit a message. After an unsuccessful callback the application tries a fresh message at the next 10-second slot, until a confirmation or the final 90 seconds of the 900-second test. The cut with no physical backup gets one attempt. First receipt and first confirmation may be for different messages. A periodic audit checks every pair, including removal of stale destinations. We record the start of the final correct series sampled every 10 seconds, with a 60-second settling period before early exit. Times below are medians, in seconds since failure, for the incremental experiment.

| Failure | First receipt | First confirmation | All routes correct |
|---|---:|---:|---:|
| Leaf 64. Probe 33 to 4 stays connected | 4.85 | 5.65 | 290 |
| Relay 16. Two hops remain two | 22.21 | 26.37 | 300 |
| Relay 16. Two hops become three | 353.84 | 387.42 | None of 3 by 900 s |
| Relay 16. No physical backup | Impossible | Impossible | 390 with the split correctly recognized |
| Relay 2. Two hops remain two | 18.74 | 22.61 | 380 |
| Relay 2. Two hops become three | 636.46 | Only 1 of 3, at 662 s | None of 3 by 900 s |

The relay 16 trials used the same three seeds. In the equal-length case the old path was 32 → 16 → 8 and the backup was 32 → 17 → 8. In the longer case the backup was 32 → 33 → 17 → 8. Each network had two extra links. The original implementation also showed this difference, with 22.41 versus 423.15 seconds to first receipt. In the no-backup case nodes 32, 33 and 64 were cut off from the larger component.

For relay 2 the probe was 4 → 2 → 1, with either 4 → 3 → 1 or 4 → 5 → 3 → 1 as a backup. Only four of seven equal-length trials passed the quiet-start gate. Their seeds were 92, 95, 96 and 97. The other three had correct tables but lacked a complete quiet interval. The longer detour used seeds 91–93. This second comparison has weaker pairing.

**Why path length matters.** A neighbor already one hop from the destination can meet a previously advertised two-hop bound. A neighbor reporting two hops fails the strict less-than check at that same generation. It may take a newer destination sequence to qualify the longer path. In the relay 16 tests, the equal backup became visible at 18 s in every run. The longer path triggered 19,574–27,416 sequence-request transmissions across the mesh over 900 seconds, versus 498–724 during the shorter equal-path runs. The counts include forwarded frames and retries. The longer runs still had 1,575–2,107 missing source-destination routes at the deadline. The [strict test prevents loops](../formal/README.md). Relaxing it would trade a delay for a correctness problem.

## What happens during everyday movement?

We scheduled one 48-byte message to the base every 20 seconds across four moving endpoints and one fixed sender. Each run has 55 opportunities, with a 60-second transaction timeout. If a sender is still busy it skips the slot. A missing route can reject a message synchronously. A late delivery can succeed without confirmation. The denominator includes all of these cases and attempts during physical outages. There is no application queue in the main test.

| Time from start | Event | Expected behavior |
|---|---|---|
| 0–100 s | All stations attached | Ordinary delivery and return confirmation |
| 100 s | First station immediately changes parent | Old next hop can remain cached while the new route propagates |
| 200–230 s | Second station has both old and new contact, then loses the old link | The two links offer a temporary alternate path |
| 300–335 s | Third station briefly loses contact | Link and application retries can span the gap |
| 400–600 s | Fourth station goes completely out of range | Existing transactions can time out. Old routes expire |
| 600 s | Fourth station returns through another relay and sends immediately | Hearing a relay and having a usable route are separate events |
| 700–900 s | A fixed relay loses power | Some layouts split. Others have an alternative |
| 900–1100 s | Relay restarts with persistent state | Refresh routes while the ordinary send schedule continues |

A slot with no physical path records reachability at submission. A later retry can still get through. The workload is an explicit scenario, not an estimate of how often real users move.

## Eight fixed stations and four mobile endpoints

Each layout uses the same fixed IDs, base 1, fixed sender 4, failed relay 2 and four mobile endpoints attached to stations 5–8. We rotate their initial assignments across four seeds. The table shows counts for the incremental experiment over 220 slots per layout. The outage column covers 40 slots submitted while relay 2 was down. A delivery or acknowledgment can occur later. Each mobile is normally attached to one relay, including in the dense layout.

| Fixed layout | No path at send | Delivered by 30 s | Ever delivered | Confirmed | Confirmed from outage slots |
|---|---:|---:|---:|---:|---:|
| Shallow tree | 36 | 155 | 176 | 172 | 16 |
| Tree with two targeted cross-links | 12 | 130 | 183 | 139 | 22 |
| Ring | 12 | 122 | 170 | 141 | 19 |
| Tree with three lateral links | 12 | 120 | 181 | 145 | 20 |
| Star with relay 2 at center | 52 | 119 | 147 | 124 | 0 |
| Line | 52 | 98 | 152 | 121 | 1 |
| All fixed stations mutually audible | 12 | 94 | 155 | 129 | 25 |
| Four access stations each linked to both relays 2 and 3 | 12 | 65 | 154 | 66 | 17 |

The tree won on quick delivery and confirmations across this schedule. Targeted redundancy kept all fixed stations connected through the tested failure and delivered the most messages eventually. Adding still more links made some outcomes worse. For example, the median collision-drop count grew from 612 on the tree to 1,062 with two backups and 1,588 with four. More listening neighbors create more opportunities to count drops. These are counts across receivers, not independent packet loss probabilities. The line and center-dependent star lost physical connectivity for every send during relay failure. The dual-relay layout had the fewest quick deliveries and confirmations. The ranking depends on the identity of the failed relay, traffic direction and relative frequency of failures.

Across the eight layouts, 28 of 32 messages sent at the instant of an immediate move reached the base. With 30 seconds of overlap it was 31 of 32. These operations involved different endpoints and ran in sequence, so the difference does not isolate the effect of overlap. Of 32 messages sent at the start of a 35-second fade, 17 reached the base. None of the 64 messages attempted during the 200-second outage reached it. All 32 submitted exactly as the station returned were rejected immediately.

## 60 fixed stations and four mobile endpoints

The 64-node tree has extra links 32–17 and 33–17, so losing relay 16 still leaves a two-hop alternative for 32 to 8. Base 1 receives from fixed station 32 and four leaves initially attached as 64→32, 40→20, 52→26 and 60→30. The same seeds and scheduled users run three times. Static keeps all links unchanged. Local moves replace parents 32, 20 and 30 with their siblings 33, 21 and 31. Cross-branch moves use parents 20, 26 and 32 instead. The brief fade occurs at relay 26 in both movement scenarios. Both also include the same outage and relay reboot. Results cover 165 opportunities per row.

| Conditions | By 30 s | Delivered | Confirmed | Median arrival among deliveries | Median sequence-request transmissions per run |
|---|---:|---:|---:|---:|---:|
| Static, original | 161 | 165 | 164 | 2.45 s | 0 |
| Static, incremental | 154 | 165 | 156 | 2.65 s | 0 |
| Local moves, original | 45 | 97 | 48 | 40.0 s | 2,286 |
| Local moves, incremental | 59 | 117 | 63 | 28.7 s | 2,282 |
| Cross-branch moves, original | 28 | 78 | 27 | 54.5 s | 23,872 |
| Cross-branch moves, incremental | 32 | 92 | 33 | 63.4 s | 17,199 |

Only nine slots in each movement schedule lacked a physical path at submission. With incremental updates and cross-branch movement, 25 were rejected immediately, 5 were skipped for a pending transaction and 135 were accepted. Of the 92 received, 59 lacked sender confirmation. Even among the 15 slots in the 100 seconds **after the mobile reconnected and before the fixed relay failed**, four arrived and none were confirmed. In the static control all 15 arrived and 14 were confirmed. The 64-node problem extends beyond the time physically out of range. The recovery traffic is a major suspect. This workload does not separate every cause.

### Can the application wait for a route?

In a separate incremental replay of the original 200-second outage, the application held just the returning station's message instead of trying at the instant of contact. It checked the sender's route to the base every five seconds for up to one minute, submitted at most once and continued observing. This is a simulator experiment. No firmware or phone app behavior changed.

- Across the 32 small-network trials, 29 found a route, 25 delivered and 20 were confirmed. Median receipt was 30.65 seconds from contact among successes, versus zero deliveries with immediate submission.
- None of the three 64-node cross-branch trials found a route in that minute. A short queue alone cannot address prolonged route repair.

### Design implications

Keep stationary paths short. Add an equal-length backup at critical relay cuts and check actual message deadlines after adding each link. The extra links can increase contention. Avoid depending on a moving station for transit. For users who can disappear completely, consider a bounded outbox with explicit pending and expiry status. Distinguish an unconfirmed transmission from an unsent message, since the destination might already have it. The next protocol experiment should measure whether keeping mobile location changes local reduces sequence repairs without weakening feasibility.

## Scope and reproduction

Runs use actual C++ routing and link code with the [radio assumptions of the join benchmark](JOIN.md), including SF8, 125 kHz, CR 4/7, randomized strong links, carrier sensing, collisions, hidden terminals and a 25 ms scheduler tick. There is no duty-cycle throttle. Initial route formation uses ideal conditions, followed by at least 80 seconds with contention. The gate requires two correct audits ten seconds apart and twenty seconds of HELLO-only transmissions. The failure tests discard trials that miss the gate. The mixed schedule reports readiness and would retain unready trials. All mixed trials qualified. Only the experimental runs enable one-record updates after warm-up. These results concern this simulator and traffic schedule. A physical installation can differ in signal quality, interference, duty limits, neighbor count and movement frequency.

From the repository root build the C++ host as described in [DELTAS.md](DELTAS.md). The last command checks the [recorded runs](service/) and prints per-protocol counts, including missed callbacks. Capture standard output to a different directory to compare fresh runs. The 64-node jobs run a separate host process per node. Lower the worker count on smaller machines.

```sh
export PYTHONPATH=simulator
python3 bench/service64.py --cases steady detour hub leaf cut > /tmp/network.jsonl
python3 bench/service64.py --cases steady --seeds 94 95 96 > /tmp/repeat.jsonl
python3 bench/service64.py --cases equal hub_equal > /tmp/equal.jsonl
python3 bench/service64.py --cases hub_equal --seeds 94 95 96 97 > /tmp/hub-extra.jsonl
python3 bench/mobile_service.py --layouts tree mesh ring star line dense > /tmp/mobile.jsonl
python3 bench/mobile_service.py --layouts dual > /tmp/dual.jsonl
python3 bench/mobile_service.py --layouts selective > /tmp/selective.jsonl
for layout in static local large
do
    python3 bench/mobile_service.py --layouts "$layout" --seeds 91 92 93 > "/tmp/$layout.jsonl"
done
python3 bench/mobile_service.py --hold > /tmp/held.jsonl
python3 bench/mobile_service.py --hold --layouts large --seeds 91 92 93 > /tmp/held-large.jsonl
python3 bench/service_report.py
```
