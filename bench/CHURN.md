# What changes when a route update carries one record?

The simulator keeps the existing route selection, persistence, expiry, link retries and application delivery code. It changes what a node sends to describe its routes and how the receiver reconstructs them. The [join airtime benefit](DELTAS.md) comes with extra state, new failure cases and mixed recovery times. Keep it experimental for now.

## Required invariants

| Rule | Original | Experimental change |
|---|---|---|
| A selected next hop must be feasible | Use a newer destination generation or, for the same generation, a neighbor metric strictly below the local advertised bound. Then choose the shortest eligible route. | Same selection code after reconstruction. |
| A restart must preserve loop prevention | Persist the generation and distance bounds before advertising. Restore those bounds on reboot, discard live routes. | Same persistence gate before a full or incremental advertisement. The replay cache is volatile. |
| Each peer contributes a complete, consistent set of candidates | Only commit an assembled full snapshot. Omission withdraws a route. | A patch can replace or add one record. Other candidate records survive. Any removal or multiple changes require a full snapshot. |
| Older updates cannot roll back a retained peer version | Filter stale versions and sender generations. | Also require exact sender generation and exact nonzero base version. A version jump is safe if the stated base matches. Expiry forgets peer state, so this rule only holds while the peer version is retained. |
| An unknown peer cannot start with a patch | Full tables are self-contained. | Require a full table after cache loss. Never apply a patch to provisional direct-neighbor state. |
| A missed update must be recoverable | A periodic HELLO advertises the version and can trigger a full repair. | A request can identify the receiver's base. Replay the last matching update or return a full table. Eventual recovery requires successful communication. |

The sender generation identifies which incarnation owns the table. The table version identifies a particular advertisement within that incarnation. Each destination record also has a sequence number for route feasibility. These three values serve different purposes.

For example, node A knows B's table version 7 with routes to X and Y. B removes X in version 8. A misses that announcement. A then receives an update for Y from version 8 to 9. Applying it would leave X present while A claims version 9, so later version comparisons might never detect the error. A must reject the patch and request repair.

The sender retains about 5 bytes per destination for one extra sorted table, plus metadata and a 16-byte replay packet. For 64 total nodes the raw table costs 315 bytes. The receiver constructs a temporary vector, then runs the ordinary table processing. This saves radio airtime. CPU time, peak heap and battery impact remain unmeasured. An extended repair request costs 13 bytes instead of 7. A single missed base can require a full refresh. Legacy nodes can miss the new packet type and depend on a later HELLO. There is no negotiated capability rollout.

## Measured recovery

Both versions ran with 8 and 16 existing nodes in binary trees, five paired seeds per size, one joining node, and the same [C++ simulator and RF settings](JOIN.md). Times are medians in seconds from each change to the first of the final uninterrupted series of correct all-pairs audits. One audit per second checks shortest routes and actual next-hop chains. During a partition, unreachable destinations must have no route. The times measure network-wide correctness. A particular message may be usable earlier.

| Event | 8 existing, original → patch | 16 existing, original → patch | Correct by deadline, original / patch |
|---|---:|---:|---:|
| New node at root | 6 → 6 | 15 → 14 | 10/10 and 10/10 |
| Disconnect that node | 131 → 135 | 133 → 133 | 10/10 and 10/10 |
| Reconnect at root | 9 → 14 | 16 → 23 | 10/10 and 10/10 |
| Move immediately from root to node 4, 300 s deadline | 228 → incomplete | incomplete for both | 5/10 and 3/10 |
| Move, same start with 900 s deadline | 228 → 290 | 474 → 381 | 10/10 and 10/10 |
| Split the branch at node 3 | 119 → 123 | 144 → 154 | 10/10 and 10/10 |
| Restore the branch | 22 → 20 | 94 → 36 | 10/10 and 10/10 |
| Restart relay 2 | 21 → 50 | 72 → 75 | 10/10 and 10/10 |

We saw no cycles at the sampled instants. After join, return, branch restoration and reboot, all ten messages per event and version arrived with exact payload and confirmation. After a move the probe sent at 300 seconds succeeded 8/10 times originally and 7/10 with patches. At 900 seconds all probes succeeded in both variants. The slowest observed full recovery after movement took 680 seconds originally and 519 seconds with patches.

The experiment runs those events in order. The mobile leaf uses the original protocol. All established nodes enable the experiment after warm-up, including relay 2 immediately after its reboot in the patch run. The relay is powered down for five seconds and reloads the committed simulated storage. Each probe is sent from the newcomer to node 6 after the stated observation window, followed by 90 seconds to observe the result. The 900-second movement case repeats the sequence through the move, skips the 300-second probe and stops after the later probe. It is not an independent set of seeds. The report checks that the two runs match to 300 seconds. Prior phases can influence subsequent phases.

A move leaves old routes alive until expiry and can increase the distance to many destinations. The default hard timeout is 120 seconds. Strict feasibility may then require newer destination generations before accepting a longer route. The traces show many sequence repair requests and missing routes, including routes from the moving leaf. The traces do not establish which timer or request dominates each delay. Both protocols show this problem. Do not relax the strict inequality to accelerate recovery. The [old negative control](../formal/README.md) shows why.

## Reproduce

Build the host node as in [DELTAS.md](DELTAS.md). The simulator now sends carrier notifications only to active neighbors, so it can also model a powered-off relay.

```sh
PYTHONPATH=simulator python3 bench/churn.py > /tmp/churn.jsonl
PYTHONPATH=simulator python3 bench/churn.py --long-move > /tmp/mobility.jsonl
python3 bench/churn_report.py
```

The report reads the checked-in [event sequence](churn.jsonl) and [extended move](mobility.jsonl). See the [bounded checks](../formal/README.md) for what TLA+ establishes independently.
