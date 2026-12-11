# DTPK v4.1 complexity and measured behavior

Updated 2026-12-11. This describes the current implementation, including durable routing bounds. The on-wire version remains `0x40`.

**CPU work, stored state, radio traffic and elapsed convergence time are different quantities.** A constant-time route lookup does not imply constant-time packet handling. A finite retry count does not guarantee delivery. The measurements below use the production C++ DTPK and LCMM with a simulated MAC and radio timing.

## Notation and scope

| Symbol | Meaning |
| --- | --- |
| `N` | Nodes/destinations in the fixed mesh being analyzed |
| `d_v`, `d` | Degree of node `v`, and maximum degree |
| `E` | Undirected physical links, so `sum(d_v) = 2E` |
| `D` | Actual hop count of a particular forwarding path |
| `H_v` | Distinct destinations retained in node `v`'s durable feasibility history |
| `L`, `L_c` | Original application bytes, and transmitted bytes after optional compression, including its envelope |
| `F` | DATA fragments: one for `L_c <= 233`, otherwise `ceil(L_c / 230)` |
| `C` | CRYST chunks in a complete snapshot: `max(1, ceil(selected_routes / 46))` |
| `Q` | Queued protocol packets at one node |
| `r` | LCMM transmission attempts per reliable hop, normally 5 from DTPK |
| `R` | Number of logical snapshot rounds in an illustrative round-based accounting model |

A loop-free path has `D <= N - 1`. Only a shortest path is bounded by the graph diameter. During recovery a valid path can be longer than the shortest path.

Hash-table operations below use their expected/amortized constant cost. `unordered_map` lookup can become linear in the table size. These are operation-count bounds, not hard MCU timing guarantees. Allocation costs, storage latency, radio waits and task scheduling need separate measurements.

## Current wire and resource limits

| Item | Default/current value |
| --- | ---: |
| Complete MAC frame | 255 B |
| MAC + LCMM prefix | 8 + 3 B |
| DTPK single DATA header | 11 B |
| Single application payload | 233 B |
| Multipart DATA header / payload | 14 B / 230 B |
| CRYST header / route record | 11 B / 5 B |
| CRYST records per chunk | `floor((255 - 8 - 3 - 11) / 5) = 46` |
| CRYST chunk limit | 16, at most 736 advertised records |
| Application message size | 16 KiB, at most 72 uncompressed DATA fragments |
| Wire fragment-count limit | 255 |
| Route infinity / initial packet hop limit | 255 / 255 |
| Active source multipart messages | 1 |
| Destination multipart assembly slots | 2 |
| Local pending application transactions | 8 |
| Replay-source slots / seen IDs per slot | 256 / 64 |
| Recent sequence-request identities | 64 |
| Reverse-path breadcrumb entries | 128 |

The 16-chunk cap rejects larger full snapshots. Chunking therefore removes the old single-frame route-table limit, but does not make the implementation scale without limit. Wire ceilings and replay-slot counts are not evidence of tested support at those sizes. This measurement set reaches 32 nodes.

A remote metric of `254` is accepted in a snapshot, then skipped locally because adding one hop reaches infinity. The reserved value `255` remains invalid on the advertisement wire.

The local limit of eight transactions does not impose a total cap on relayed DATA, responses, routing packets or the receive queue. `Q` remains a separate resource variable.

Sources: [generalsettings.h](../include/generalsettings.h), [DTPKDefinitions.h](../include/DTPKDefinitions.h), [DTPK.h](../include/DTPK.h).

## CPU work and stored state

### Routing database

The database stores each direct neighbor's complete contribution. It selects a route from candidates that pass the destination-generation and feasible-distance test. Among feasible candidates, it prefers the lower local distance, then lower router ID. It does not always select the newest candidate generation.

| Operation at node `v` | Expected CPU work |
| --- | --- |
| Selected-route lookup | `O(1)` |
| Receive and compare a complete neighbor snapshot | `O(N log N)` for copies/sorts |
| Rebuild selected routes | `O(d_v N)` candidate scan, plus repair-request work below |
| Scan candidates for an alternate route | `O(d_v N)` |
| Find a repair next hop | `O(d_v N + d_v log d_v)` |
| Build a selected-route advertisement | `O(N log N + Q)` for sorting and queued-snapshot replacement |
| Prepare a changed durable snapshot | `O(H_v log H_v)` for sorted history, then `O(H_v)` encoding and CRC |

A completed CRYST assembly also sorts all records and rejects duplicate destinations. Per-chunk duplicate checks examine at most 46 records. Checking assembly completeness scans up to `C` flags on each received chunk, adding `O(C^2)` over a complete snapshot. `C <= 16` in the current build.

**Repair can add quadratic work.** `rebuildCache()` calls `queueSequenceRequest()` for blocked destinations. That function linearly scans a vector. Queuing `O(N)` distinct blocked destinations can therefore cost `O(N^2)`. A changed snapshot costs `O(N log N + d_v N + N^2)` in this repair case, rather than only `O(d_v N)`.

The periodic retry pass can scan all neighbor contributions for each pending destination. With `O(N)` pending repairs, its candidate-search work can reach `O(d_v N^2)`, with additional queue scans. Expiring several neighbors invokes separate rebuilds, rather than one combined rebuild.

Stored routing contributions and partial CRYST assemblies each use `O(d_v N)` records. The selected-route cache uses `O(N)`. Durable safety history uses `O(H_v)`. Thus routing state is:

```text
per node:      O(d_v N + N + H_v)
whole network: O(E N + N^2 + sum(H_v))
```

For a fixed set of node IDs, `H_v <= N - 1`. If IDs change over a deployment's lifetime, retained history can exceed the currently active node count.

Sources: [CrystDatabase.cpp](../lib/DTPK/CrystDatabase.cpp), [DTPKReceive.cpp](../lib/DTPK/DTPKReceive.cpp), [DTPK.cpp](../lib/DTPK/DTPK.cpp).

### DATA and queues

Copying one transmitted payload across a `D`-hop route takes `O(D L_c)` byte-copy work, plus headers, lookups, replay checks and queue processing. The scheduler scans the packet vector. With the fixed local transaction limit, that scan is `O(Q)`. Single-frame relay deduplication also scans queued packets. Retry paths may scan the candidate database.

Replay and breadcrumb searches scan their configured fixed arrays. If those capacities are increased, their CPU and memory costs increase too. The fixed Heatshrink window/lookahead makes compression and verification linear in `L` for the configured codec, with an `O(L)` candidate buffer. Relays forward encoded fragments. They do not recompress each hop.

Packet queues require `O(Q * frame_size)` bytes. Multipart source and destination buffers add storage proportional to message size. The two assembly slots bound one part of memory use, not the whole process. No MCU heap high-water mark or CPU-cycle result is reported by the benchmark.

Sources: [DTPKApi.cpp](../lib/DTPK/DTPKApi.cpp), [DTPKFragment.cpp](../lib/DTPK/DTPKFragment.cpp), [DTPKPayload.cpp](../lib/DTPK/DTPKPayload.cpp).

## Radio message counts

### One DATA transaction

On an unchanged route with no loss or retry:

| Transaction | Radio frames |
| --- | ---: |
| Single DATA, reliable hops, no end-to-end ACK | `2D`: DATA and link ACK at each hop |
| Single DATA plus reliable end-to-end ACK returning along `D` hops | `4D` |
| Initial multipart DATA pass | `2DF`, plus routed queries, status and completion responses |

Forwarded DATA and routed responses request reliable LCMM delivery. The historical claim that relays omit link ACKs is no longer true. A single pass with at most `r` attempts per reliable hop has `O(rDF)` DATA/link-ACK work. End-to-end retries, selective fragment repair and route repair add more passes. The five-attempt LCMM limit is not a five-attempt limit for the entire application transaction.

For an idealized link with independent complete-attempt success probability `p`, the expected attempts within an `r`-attempt transaction are:

```text
E[attempts] = (1 - (1 - p)^r) / p
```

This expression counts failed as well as successful bounded transactions. It is not a measured model for correlated half-duplex gaps, collision bursts or queue delays.

The hop limit bounds the forwarding depth of one packet copy. Retries create more attempts/copies, so this does not bound total recovery traffic or promise delivery.

### Full-vector control traffic

One CRYST snapshot contains `O(N)` selected-route entries in `C` radio chunks. Default advertisements are broadcasts. A requested unicast snapshot adds reliable link transactions for its chunks.

The following is accounting for **one hypothetical round in which each node broadcasts one complete snapshot**, excluding retries, HELLOs and repair:

| Quantity | One logical round |
| --- | ---: |
| Logical snapshots | `N` |
| Radio transmissions | `O(NC)` |
| Advertised route bytes | `O(N^2)` |
| Neighbor frame-receive events | `O(EC)` |
| Route entries processed across receivers | `O(EN)` |
| Routine receiver CPU work | `O(EN log N + N * sum(d_v^2))` |

Multiply these by `R` if that artificial schedule lasts `R` rounds. If all receivers incur the quadratic blocked-destination repair path, another `O(EN^2)` CPU term can appear per round.

At fixed 46-record chunk capacity, `C` grows with route-table size until the chunk cap. Logical-snapshot count and physical-frame count must not be interchanged. An ideal Bellman-Ford round argument is not a proof that this asynchronous, feasibility-gated implementation finishes in a fixed number of rounds or seconds.

A single sequence-request flood, while every node retains its duplicate-suppression entry, uses `O(N)` broadcasts and `O(E)` receive events. Concurrent repair identities can evict the finite cache, so that bound needs the stated retention assumption. Persistent repair retries and periodic HELLOs make total traffic over unlimited uptime unbounded even without a routing loop.

## Convergence time and loss

No finite topology-only wall-clock bound follows from `N`, `E` or `D` under unbounded loss, unavailable storage, continuous topology changes or a sender that cannot obtain radio service. Even independent nonzero delivery probability permits arbitrarily long loss runs.

The implementation uses triggered, coalesced CRYST snapshots, HELLO digests, reliable neighbor synchronization, destination-generation repair, bounded hop retries and packet hop limits. Recovery still depends on successful future delivery, resources and persistence. Default static HELLO cadence is about 10 s. Neighbor suspicion begins at 30 s, with a default hard-expiry floor of 120 s. Strict radio duty policy can extend that expiry. These timers are not end-to-end convergence guarantees.

Model elapsed time includes simulated airtime, setup, half-duplex receive gaps, waits and retries. It does not include physical flash latency or calibrated MCU compression/processing time. The benchmark's host `wall_seconds` is execution cost on the development machine, not firmware convergence time.

## Durable state and flash work

A safety record stores a destination ID, destination generation and minimum advertised feasible distance. The serialized state contains the local source generation and `H_v` records:

```text
serialized bytes = 14 + 5 * H_v
4096-byte capacity -> at most 816 records
```

Before advertising a changed bound or using a newer local source generation, DTPK must receive successful durable-writer completion. A failed write blocks those changes. Restart restores bounds, not selected routes or live neighbor contributions. The node rediscovers routes normally.

Removing a neighbor does not remove its safety history. The 816-record board limit therefore applies to distinct retained destinations, not simultaneous live neighbors. Exhaustion must remain visible and must not silently erase bounds. The writer must make success durable before return. After an interrupted write, startup must recover a valid safe state or refuse operation.

Stable advertisements do not repeatedly save unchanged bounds. Application DATA does not inherently cause a routing save. A changed snapshot still serializes the whole retained history. How many physical erase/program operations that causes depends on the board storage implementation. The one-second failure retry interval is not a rate limit on successful commits.

Sources: [DTPKState.h](../include/DTPKState.h), [DTPK.cpp](../lib/DTPK/DTPK.cpp), [DTPKControl.cpp](../lib/DTPK/DTPKControl.cpp).

## Observed measurements

The data set is [measurements.json](../docs/audit/measurements.json). Full tables and provenance are in [MEASUREMENTS.md](../docs/audit/MEASUREMENTS.md).

Configuration: production C++ protocol, SF9, 125 kHz, coding rate 4/7, seeds 611 and 612. Line, ring and star graphs are fixed by their names and sizes. The seeds change scheduling/random draws, not those graph families. Collision detection and regulatory duty throttling are disabled. Configured frame loss is 0% or 5%, including link ACKs. Half-duplex/setup receive gaps still apply, so a 0% setting is not a loss-free radio schedule. Two seeds do not establish population statistics or worst cases.

### Routing synchronization

All 30 cases passed the corrected audit. It checks every reachable source/destination pair against breadth-first-search distance, follows the actual forwarding chain, rejects loops/broken links, and compares actual chain length with shortest distance. No stored route maps existed for retrospective validation, so all 30 cases were rerun with the stronger check.

| Nodes | Line: first confirmed sample (s) | Ring (s) | Star (s) |
| ---: | ---: | ---: | ---: |
| 2 | 5 | 5 | 5 |
| 4 | 20–50 | 10–20 | 5–20 |
| 8 | 25–50 | 20–30 | 30–35 |
| 16 | 70–115 | 50–80 | 50–60 |
| 32 | 135–175 | 110 | 115–405 |

A passing state is sampled every 5 s and confirmed by two more passing samples across 10 s. The table reports the first sample in that confirmed sequence. It is not an exact transition time or continuous proof between samples. Times, traffic and state-save counts were unchanged by the stronger audit. Temporary longer paths appeared during six ring runs, before confirmed convergence. No sampled loop pair was observed.

| 32-node topology | TX frames through confirmation | Changed state saves, all nodes | Saves per individual node across the two seeds |
| --- | ---: | ---: | ---: |
| Line | 1408–1676 | 287–319 | 7–13 |
| Ring | 1271–1427 | 293–307 | 8–13 |
| Star | 1075–3035 | 120–136 | 2–25 |

The initial boot save is excluded. The largest individual value was 25 on the star center, seed 612, over 125 s of startup and confirmation. This is measured startup activity, not a sustained wear rate. Every transfer row recorded zero additional state saves after warmup. Host saves are instantaneous and count changed blobs, not hardware erase cycles.

### Useful application rate and completion

Useful bytes are the original payload after decompression, counted once per correctly delivered request. Goodput divides those bytes by the whole serial-transfer observation window, including responses, retries and routing traffic. Routing warmup is excluded. This is not a saturated multi-source throughput experiment.

| 4096 B payload | 1 hop, 0% configured loss (B/s) | 3 hops, 0% (B/s) | 1 hop, 5% (B/s) | 3 hops, 5% (B/s) |
| --- | ---: | ---: | ---: | ---: |
| Deterministic random bytes | 91.8–114.7 | 28.5–29.6 | 85.4–89.7 | 23.0–24.5 |
| Repeated text, automatic compression | 803.1–819.2 | 229.5–257.6 | 435.7–476.3 | 144.2–150.9 |

Text rates count the original bytes represented by compressed traffic. They do not mean that many physical bytes crossed the radio. All 176 capacity-run requests delivered once and reported success. Those 64 rows were preserved without rerunning. Their warmups all confirmed at 60 s, so the former warmup-budget fallback bug was not exercised.

The eight additional gateway-request cases were rerun. Passing `60000` ms is not a hard multipart deadline. For 4096 uncompressed bytes, `F = 18`; the C++ minimum budget is `20000 + (F + 1) * 20000 + (2D + 1) * 10000`, or 430 s at one hop and 470 s at three hops. The benchmark derives this from observed transmitted size and source route distance, then observes for that budget plus 10 s.

All eight cases delivered once and reported success. Results arrived in 35.69–44.53 s at one hop, 145.10–151.09 s at three hops with 0% configured loss, and 170.14–185.26 s at three hops with 5% configured loss. Earlier three-hop observations stopped at 70.1 s without a result. They were incomplete, not failed callbacks. An unobserved result must remain unknown.

### Reproducibility and limits

[benchmark_readiness.py](benchmark_readiness.py) records the copied binary hash, source fingerprints, seeds, payload hashes, traffic counters and sample windows. The raw JSON separates unchanged capacity provenance from the corrected routing and gateway reruns. Five regression checks in [test_benchmark_readiness.py](tests/test_benchmark_readiness.py) cover actual chain length, warmup confirmation and requested-versus-effective observation budgets.

The measured values characterize these bounded scenarios. They do not prove asymptotic convergence, resistance to arbitrary churn, continuous loop freedom, maximum supported node count, physical RF capacity, MCU timing or flash lifetime.
