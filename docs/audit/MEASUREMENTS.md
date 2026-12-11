# Measured simulator performance, 2026-12-11

These are model-derived measurements of the production C++ protocol. They are not measurements of physical radios. The host binary is copied once and SHA-pinned for each run.

## Method

- Backend: `TimedSharedCppNetwork`, one C++ process per node. SF9, 125 kHz, coding rate 4/7.
- Seeds: 611 and 612. No collision model or regulatory duty throttling. The timed adapter models clear-channel CCA and radio setup, but not the production busy-CCA handshake. Shared-channel performance can be worse.
- Routing: line, ring and star, 2/4/8/16/32 nodes, 50 ms firmware ticks, 5 s observations, 600 s budget. Three passing samples span a 10 s confirmation period. The corrected audit checks cached distances against breadth-first search, follows every actual next-hop chain over real links, and compares its hop count with the shortest path.
- Transfers: one or three hops, 10 ms ticks, at least 60 s warmup and 10 s of correct routes, then serial requests. Three requests per 64/200/512-byte case and two per 4096-byte case. Results are observed every 100 ms.
- Useful rate = original application bytes correctly received at least once / complete serial transfer window. Each request contributes its payload length once, after decompression, regardless of duplicate deliveries. The denominator includes ACK wait, retries and routing traffic, but excludes routing warmup. Delivery and a successful sender result are checked separately. This is not a saturated multi-source capacity test.
- Capacity runs request 180 s for messages up to 512 B and 600 s for 4096 B. Eight additional cases pass the BLE gateway's requested 60 s budget. Multipart firmware can raise that budget. The corrected cases observe through the derived effective budget plus 10 s, stopping earlier when a result arrives.
- Random payloads use Python `Random(seed + repetition).randbytes(size)`. Text repeats a fixed sensor sentence. Compression remains enabled in real C++.
- Persistence counters count changed successful state saves, not physical flash erase operations. The initial boot save is excluded from routing deltas. Transfer deltas also exclude routing warmup. The host callback has no simulated flash latency or endurance cost.

Raw rows, latencies, payload hashes, traffic by frame type, summed transmitter airtime and per-node persistence counts are in [measurements.json](measurements.json).

## Route synchronization

All 30 cases reached the checked state after rerunning with actual forwarding-hop validation. Confirmed times, traffic and state-save counts were unchanged. There were no loops, missing routes, stale routes, wrong metrics, broken chains or non-shortest chains at the confirmed observations. Temporary longer paths appeared during convergence in six ring runs. Those samples also had wrong cached metrics and had already failed the older audit. Sampling does not exclude transient faults between observations.

Ranges below span two seeds. TX counts include startup and the 10 s confirmation period. Airtime is the sum over transmitters, not channel utilization.

| Topology | Nodes | First confirmed correct state (s) | TX frames | TX airtime sum (s) | Durable commits, all nodes |
| --- | ---: | ---: | ---: | ---: | ---: |
| line | 2 | 5 | 5–17 | 1.3–3.9 | 2 |
| line | 4 | 20–50 | 61–78 | 14.9–19.3 | 9–11 |
| line | 8 | 25–50 | 102–173 | 28.8–47.0 | 30–34 |
| line | 16 | 70–115 | 433–460 | 140.0–147.6 | 90–97 |
| line | 32 | 135–175 | 1408–1676 | 574.6–620.8 | 287–319 |
| ring | 2 | 5 | 5–17 | 1.3–3.9 | 2 |
| ring | 4 | 10–20 | 19–68 | 5.2–16.7 | 9–12 |
| ring | 8 | 20–30 | 98–145 | 28.4–40.4 | 28–36 |
| ring | 16 | 50–80 | 323–451 | 106.1–144.0 | 89–100 |
| ring | 32 | 110 | 1271–1427 | 525.2–577.5 | 293–307 |
| star | 2 | 5 | 5–17 | 1.3–3.9 | 2 |
| star | 4 | 5–20 | 17–48 | 4.5–11.8 | 7–11 |
| star | 8 | 30–35 | 137–143 | 38.3–39.6 | 21–28 |
| star | 16 | 50–60 | 286–328 | 103.7–108.4 | 56–67 |
| star | 32 | 115–405 | 1075–3035 | 351.4–1228.8 | 120–136 |

The 32-node star ranges from 115 to 405 s even with modeled packet loss set to zero. This shows substantial schedule sensitivity in this bounded model. Two seeds do not establish a typical or worst-case convergence time.

## Unique delivered bytes per second

All 176 capacity-run requests were delivered exactly once and received successful end-to-end results. No delivered payload differed from the sent bytes.

### Deterministic random bytes

| Application bytes/request | 1 hop, 0% loss | 1 hop, 5% loss | 3 hops, 0% loss | 3 hops, 5% loss |
| ---: | ---: | ---: | ---: | ---: |
| 64 | 24.9–45.7 | 24.9–45.7 | 11.9–12.2 | 6.8–8.8 |
| 200 | 58.8–90.9 | 16.9–58.3 | 15.5–30.3 | 13.9–15.4 |
| 512 | 96.0–97.2 | 77.2–97.2 | 23.9–26.9 | 18.8–23.6 |
| 4096 | 91.8–114.7 | 85.4–89.7 | 28.5–29.6 | 23.0–24.5 |

### Repeated text with automatic compression

| Application bytes/request | 1 hop, 0% loss | 1 hop, 5% loss | 3 hops, 0% loss | 3 hops, 5% loss |
| ---: | ---: | ---: | ---: | ---: |
| 64 | 24.9–45.7 | 24.9–45.7 | 11.9–12.2 | 6.8–8.8 |
| 200 | 38.5–133.3 | 22.5–133.3 | 28.3–29.3 | 24.1–34.5 |
| 512 | 93.1–301.2 | 89.3–92.5 | 79.6–102.4 | 44.3–60.5 |
| 4096 | 803.1–819.2 | 435.7–476.3 | 229.5–257.6 | 144.2–150.9 |

The larger text rates count the original application bytes after decompression. They do not mean the radio transmits that many physical bytes per second. Variation between seeds includes control traffic and retries. A 5% loss setting does not guarantee that any particular short run loses exactly 5% of its frames.

## Gateway request budget and actual multipart completion

The gateway passes `60000` ms to DTPK. This is a requested budget, not a hard multipart deadline. For `F` transmitted fragments and a selected route of `D` hops, the current C++ policy uses:

```text
minimum_ms = 20000 + (F + 1) * 20000 + (2 * D + 1) * 10000
effective_ms = max(requested_ms, minimum_ms)
```

The implementation caps the result at `INT32_MAX`. The benchmark derives this value from the actual compression-counter change, selected route length and fingerprinted source policy. It does not instrument the firmware's internal timer. All eight payloads below stayed uncompressed: 4096 B requires 18 fragments.

| Path | Configured frame loss | Requested budget (s) | Derived effective budget (s) | Observation cap (s) | Observed result latency (s) | Successful results |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 hop | 0% | 60 | 430 | 440 | 35.69–44.53 | 2/2 |
| 1 hop | 5% | 60 | 430 | 440 | 35.69–44.53 | 2/2 |
| 3 hops | 0% | 60 | 470 | 480 | 145.10–151.09 | 2/2 |
| 3 hops | 5% | 60 | 470 | 480 | 170.14–185.26 | 2/2 |

All eight requests delivered exactly once and reported success. No corrupt delivery was observed. The earlier three-hop runs stopped after 70.1 s without an `APP_ACK`. Those observations were incomplete, not confirmed failures or 60 s firmware timeouts. A mobile client can show its 90 s `UNKNOWN` state before the firmware later succeeds. That UI state does not cancel the underlying transaction.

The audited Android app currently limits outgoing text to one ATT write, normally 237 UTF-8 bytes at MTU247. These 4096 B cases concern direct firmware/laptop clients or future long-write support.

## Persistence work observed

Routing synchronization generated 287–319 changed saves across a 32-node line, 293–307 across a 32-node ring, and 120–136 across a 32-node star. The largest individual count was 25 on the center of the 32-node star with seed 612, over its 125 s startup and confirmation window. This is startup activity, not a measured sustained write rate.

Every transfer row recorded zero additional state saves after warmup. Stable application traffic therefore did not cause routing-state writes in these runs. The counts do not measure erase cycles, flash latency, wear or recovery from a torn write.

## Validation and provenance

The corrected data contains 30 rerun routing cases, 8 rerun gateway-request cases, and 64 unchanged capacity rows containing 176 requests. All groups used the same host binary. The original measurements remain in `simulator/results/measurements-before-routing-validation.json`. The raw JSON records separate source fingerprints for the retained rows and each rerun, plus the old short observation summaries.

The 64 capacity rows were not rerun. Their warmups all ended at 60 s after the original code's successful 10 s confirmation condition, so the former 180 s warmup-limit bug was not exercised. Their transfer outcomes and byte checks remain valid. Their route audit used the older cached-metric plus chain-reachability check. The stricter path-length audit applies to the rerun groups.

Five benchmark regression checks cover a falsely short cached metric with a longer actual forwarding path, insufficient stable warmup at the budget limit, completion after a requested 60 s budget, and the distinction between an unobserved result and a failed callback.

## Reproduce

```bash
.venv/bin/python simulator/benchmark_readiness.py \
  --binary simulator/cpp/build-audit/dtprotocol_host_node \
  --output docs/audit/measurements.json \
  --workers 3
```

Use `--mode convergence` or `--mode gateway` to rerun only those groups.

Binary SHA-256: `f105a8cf656a8daf14b5a8810135f7ce08bb5a594bfababa92886eccaf62c731`. Source fingerprints are saved in the raw metadata. The baseline Git HEAD alone does not identify this audit tree because the run includes uncommitted fixes.

The later route-parser correction accepting advertised distance `254` was not in the measured binary. It leaves the measured paths unchanged because these cases have at most 32 nodes. The original binary/source fingerprints remain intact. The final build separately checks that boundary with the production host regression.

The final review also accepts remote metric 254 without discarding valid sibling
routes, while still rejecting reserved 255. That later parser-boundary change is
covered by two host tests. It was not present in the measured binary and cannot
affect the tested topologies of at most 32 nodes. The scripts reproduce the methodology on the chosen revision. A fresh build
of the final review has a different binary fingerprint; the saved hashes identify
the executable actually used for these measurements, not the later build.
