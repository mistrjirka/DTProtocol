# Why extra airtime can slow down DTP

At SF8 the per-radio limit changes the spacing between packets. It gives no node an exclusive turn. One simulation error exaggerated the direct-link slowdown. Two separate problems remain when the radios share a channel.

## The simulation error

The host MAC started its timer when it accepted the frame. The simulated radio started about 21 ms later, after channel sensing and setup. Hardware charges after `startTransmit()` succeeds. The environment enforced the later deadline but the host had already committed to transmission, making it unavailable for reception and bypassing a new carrier check during the extra wait.

The timed adapter now passes a deadline in the sender's local clock with the matching `PHYDONE`. The host updates the wait before invoking callbacks. Old completion commands still work. The new regression exercises a nonzero boot time and checks that the environment never has to postpone an accepted send. Rebuild the C++ runner when updating Python. The model still cannot abort an in-progress synthetic clear-channel scan on an arriving packet.

Mean delivered application bytes/s, 20 matched seeds per row. The old runner used the same ACK queue. These results supersede the corresponding [earlier simulation](ACK_DUTY.md) for capacity estimates.

| Limit | Direct before | Direct fixed | Two hops before | Two hops fixed |
|---:|---:|---:|---:|---:|
| 20% | 38.8 | 38.9 | 16.3 | 15.9 |
| 30% | 56.4 | 57.5 | 23.8 | 24.8 |
| 40% | 72.8 | 76.7 | 22.0 | 22.7 |
| 50% | 62.7 | 90.4 | 21.5 | 20.8 |
| 60% | 63.6 | 108.6 | 18.7 | 18.1 |
| 75% | 80.6 | 125.3 | 18.5 | 21.2 |
| 90% | 66.8 | 62.8 | 22.2 | 22.8 |
| 100% | 55.8 | 55.4 | 22.5 | 22.5 |

## Two ways to lose a packet

* **Same start time.** On a direct link at 100%, seed 105, node 4 started a discovery beacon at 7299.8 ms and node 6 started its end-to-end acknowledgment at 7299.9 ms. Both had sampled a clear channel. The next acknowledgment started at 10720.7 ms. The two radios cannot receive while sending. This failure counts as a busy receiver, so a collision counter alone misses it.
* **Hidden terminals.** On two hops, 4 and 6 can both reach relay 1 but cannot hear one another. At 50%, seed 103, data from 4 occupied 9061–9848 ms. A beacon from 6 at 9221–9334 ms cost both receptions. The retry at 13041–13828 ms overlapped the next beacon at 13211–13324 ms. Attempt three started at 16971 ms. A 113 ms beacon delayed one data frame by almost eight seconds.

The ordinary link retry includes 3000 ms, estimated frame and ACK airtime, and 25–250 ms of random delay. That puts retries for this payload near the mobile beacon interval. Higher limits can remove accidental spacing, then a short overlap costs a whole retry. The exact timing on silicon needs measurement.

## Beacon controls

We varied only discovery after the routes formed. The guard keeps a queued HELLO pending for 1.7 s after hearing a neighbor or submitting a DATA_SINGLE or end-to-end ACK. After 16 s since the last beacon submission the guard stops withholding it. Channel contention can still delay it. The burst variant requires two DATA submissions or two ACK submissions within six seconds and stays active for six seconds after a qualifying pair. Muting HELLOs is a diagnostic upper comparison that breaks discovery.

Mean application B/s with two hops. The final column counts failed frame receptions, including beacons. One overlapping pair can cost two receptions.

| Limit | Stock | Guard | Burst only | Muted | Collision losses per 120 s, stock → guard |
|---:|---:|---:|---:|---:|---:|
| 30% | 24.8 | 37.3 | 34.7 | 39.8 | 28.9 → 2.5 |
| 50% | 20.8 | 45.5 | 36.7 | 56.7 | 45.7 → 13.7 |
| 75% | 21.2 | 42.9 | 32.4 | 72.1 | 44.0 → 21.0 |
| 100% | 22.5 | 47.4 | 29.4 | 76.5 | 38.2 → 16.4 |

On the direct link at 100%, the guard raised 55.4 to 117.6 B/s. Muting raised it to 153.3 B/s. The steep drop depends heavily on beacon timing. Even a faster direct link pays for scheduled responses that start together.

At 30% on two hops a shorter 6 s cap gave 30.9 B/s. A 150 ms guard with that cap gave only 24.2 B/s. All 960 controls completed with zero simulator deferrals after submission. [Per-seed results](ack/guards.csv), [paired timing runs](ack/timing.csv) and [two frame traces](ack/overlap.jsonl) cover the measurements. Times in the traces are relative to the first application send. Each RF entry lists start, end, sender, target (0 means broadcast), kind, link ID and two payload bytes. L is a link ACK. Busy entries give sender, receiver and remaining busy time in ms.

The guard also delayed discovery during mobility tests. With one bridge and a move from 2 to 3, timely deliveries to the mobile fell from 8/30 to 5/30 with either cap and 6/30 with the burst variant. Reversing the move gave 28/30 stock, 27/30 with the 16 s cap and 29/30 with the burst variant. Small samples and different collision timing make the exact penalty uncertain. Keep all guards host-only. A follow-up should reserve a short response opportunity after a relay transmission and let urgent route changes bypass it. Test joins and motion under sustained traffic at the same time.

## Two islands with ten nodes

Nodes 1–4 and 6–10 form two fully connected groups. Mobile 5 has one neighbor on the left. The primary bridge is 1–6, with optional backup 4–7. After 240 s of warm-up, we change one link and observe for 180 s. Three flows each attempt a 32-byte confirmed message at 10, 70 and 130 s. Counts are application arrivals within 30 s out of 30 attempts per flow across ten seeds. Route time is the median first complete forwarding chain, sampled every 5 s under load. A usable chain can still lose packets.

| Topology and change | 10 → mobile | 8 → 9 local | 3 → 10 fixed | Route to mobile |
|---|---:|---:|---:|---:|
| One bridge, stationary | 30 | 30 | 30 | 0 s |
| One bridge, 2 → 3 | 8 | 30 | 29 | 140 s |
| One bridge, 3 → 2 | 28 | 30 | 29 | 5 s |
| One bridge, 2 → 3 with handoff experiment | 24 | 30 | 29 | 20 s |
| Two bridges, 2 → 3 | 5 | 30 | 28 | 142.5 s |
| Two bridges, 2 → 3 with handoff experiment | 28 | 30 | 29 | 20 s |
| One dedicated relay, 2 → 3 | 4 | 30 | 27 | 130 s |
| Two relays in series, 2 → 3 | 7 | 30 | 30 | 130 s |

In ten separate idle runs with one bridge, moving 2 → 3 changed **zero** next hops or distances on the far side at the sampling instants. Each far node still learned a new generation for mobile 5. No other destination changed there. Total far-side routing airtime rose from 10.34 to 13.70 s per 180 s, summed across five transmitters and excluding link ACKs. Movement stays local for forwarding, but freshness updates still propagate.

The direction matters because equal-length feasible paths favor the lower router ID. A stale path via 2 can beat the new path via 3 until repair. The host experiment checks every 5 s for an old neighbor silent for 15 s and a replacement heard within 8 s. A mobile endpoint advances its durable origin sequence, with a 60 s cooldown. Routers prefer fresher sequences on equal-length feasible routes. The two changes were measured together. Loss can mislead this detector and the cooldown can miss rapid moves. This is a simulator experiment without a new TLA+ proof.

Removing the only bridge disconnected the groups while all 30 local messages arrived. With a second direct bridge, fixed cross-island service delivered 20/30 and the first valid 3 → 10 chain took a median 125 s. With two parallel dedicated relays it delivered 7/30 and took 117.5 s. A second relay in series adds another point of failure. For faster failover, test a validated standby next hop and targeted repair at the bridge before increasing background discovery.

## Spreading factor

At 30%, 125 kHz and coding rate 4/7, the same strong links stay connected by construction. Echo is a 49-byte DTP request and reply with a 20 ms application delay. The median uses successful replies only. A timeout is 60 s. These results exclude Wi-Fi, TCP and USB.

| SF | Direct B/s | Two hops B/s | Direct echo | Two-hop echo | Two-hop successes |
|---:|---:|---:|---:|---:|---:|
| 5 | 274.8 | 142.1 | 0.28 s | 0.60 s | 50/50 |
| 6 | 167.6 | 46.6 | 0.43 s | 0.93 s | 50/50 |
| 7 | 100.0 | 29.9 | 0.58 s | 1.44 s | 50/50 |
| 8 | 57.3 | 25.0 | 1.03 s | 2.58 s | 50/50 |
| 9 | 32.0 | 12.3 | 1.72 s | 5.40 s | 49/50 |
| 10 | 17.2 | 2.3 | 3.42 s | 13.30 s | 50/50 |
| 11 | 7.5 | 0 | 10.15 s | 43.48 s | 8/50 |
| 12 | 4.6 | 0 | 21.64 s | none | 0/50 |

SF7 is the first candidate for strong links. The [SX126x data sheet, table 6-1](https://cdn.sparkfun.com/assets/6/b/5/1/4/SX1262_datasheet.pdf) gives a typical demodulation threshold of −7.5 dB at SF7, −10 at SF8 and −12.5 at SF9. In a simple path-loss model with exponent 2–4, losing 2.5 dB leaves 75–87% of the distance. Actual range was not measured. Keep SF8 until the weakest bridge is measured both ways. Test all peers on the same setting. Low SF preamble requirements and high SF radio limits vary by device. SF11–12 are especially affected by finite startup and message deadlines.

## Reproduction

Run at repository root with a release runner. All stream tests send one outstanding confirmed 184-byte payload for 120 s. Seeds are 101–120 for the airtime comparison and 101–110 for the SF stream. Each SF echo uses 101–150. No extra random loss is applied in the tables. The stream and echo simulations tick every 10 ms. Island simulations use 50 ms and seeds 501–510.

```sh
cmake -S simulator/cpp -B /tmp/dtp-build -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/dtp-build -j8
export PYTHONPATH=simulator:bench
b=/tmp/dtp-build/dtprotocol_host_node
python3 bench/airtime.py --binary "$b" > airtime.jsonl
python3 bench/ack_echo.py --binary "$b" --sf-sweep > sf.jsonl
python3 bench/islands.py --binary "$b" --changes still equal reverse cut > edges.jsonl
python3 bench/islands.py --binary "$b" --changes still equal reverse --fresh --signal -2 > auto.jsonl
python3 bench/islands.py --binary "$b" --layout relay --changes still equal cut > relay.jsonl
python3 bench/islands.py --binary "$b" --layout series --changes still equal cut > series.jsonl
python3 bench/islands.py --binary "$b" --changes still equal reverse cut --beacon-cap 16000 --bursts --traffic-only > bursts.jsonl
```
