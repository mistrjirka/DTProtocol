# The airtime cost of adding one node

The full-table protocol nearly quadrupled the cost of a late join from 16 to 32 nodes. The experimental version grew by 1.75× for the same doubling. It keeps the full table on the first hop and normally sends a single changed route on subsequent hops.

## Results

Airtime is the median extra transmit time across all radios over 180 seconds, with a silent newcomer versus no join. Overlapping transmissions count separately. The last two columns come from separate trials with one 48-byte message from the new node plus traffic from node 3 to node 2 every 10 seconds when free. Each cell compares the original with the experiment. Confirmation time starts at protocol startup. The existing traffic loss compares each protocol to its own no-join control.

| Existing tree nodes | Seeds | Extra radio-seconds | Full frames added | First confirmation, s | Existing confirmations lost |
|---:|---:|---:|---:|---:|---:|
| 4 | 10 | 4.73 → 4.21 | 10 → 4 | 10.7 → 10.7 | 15% → 15% |
| 8 | 10 | 7.78 → 6.72 | 17 → 5 | 14.8 → 13.1 | 18% → 17% |
| 16 | 5 | 22.37 → 11.76 | 39 → 5 | 10.3 → 13.6 | 20% → 16% |
| 32 | 5 | 88.86 → 20.52 | 111 → 3 | 19.8 → 14.9 | 32% → 10% |
| 46* | 3 | 170.53 → 30.17 | 161 → 8 | 31.6 → 17.8 | 59% → 17% |
| 47* | 3 | 312.44 → 29.37 | 414 → 13 | 16.7 → 20.5 | 51% → 15% |
| 64* | 3 | 703.90 → 43.00 | 848 → 15 | 25.6 → 26.2 | 87% → 31% |

\* These trees formed with contention disabled. We restored contention at least 80 seconds before the join, then required stable, correct routes. The [original test](JOIN.md) could not reliably form the 64-node tree under contention. The experiment changes nothing during initial formation.

- All 39 first messages in the tree trials were confirmed. At 32 nodes, median submission, delivery and confirmation took 3.5, 8.8 and 14.9 seconds. At 64 nodes they took 7.0, 18.9 and 26.2 seconds. The slowest of the three 64-node confirmations took 62.7 seconds.
- At 32 nodes existing traffic went from 81 to 55 confirmations on the original protocol and 81 to 73 with the change. At 64 nodes it went from 53 to 7 and 52 to 36. Separate controls matter because repair packets also affect traffic without a join.
- The 32-node airtime ranges across seeds were 76.0–100.7 seconds originally and 11.9–30.4 with the experiment. At 64 they were 688.0–902.4 and 22.9–43.4. The sample sizes are small. A three-minute window may undercount prolonged recovery.
- In the fully connected 4- and 8-node cases the experiment leaves all nodes on the original protocol. Costs stayed at 7.52 and 59.38 radio-seconds. Dense meshes still need a separate solution.
- Every one of the 236 experimental runs ended with correct shortest paths between all pairs. This measures final routing state. It cannot rule out transient failures.

## Matching the starting conditions

The 16- and 32-node trees also ran with the same ideal startup as the larger cases and seeds 91–93. This avoids comparing different startup methods across the size range. The table shows median extra radio-seconds per silent join. See the [additional runs](delta_checks/).

| Nodes | Original | Experiment | Experiment per existing node |
|---:|---:|---:|---:|
| 16 | 43.25 | 16.09 | 1.01 |
| 32 | 75.26 | 19.31 | 0.60 |
| 46 | 170.53 | 30.17 | 0.66 |
| 47 | 312.44 | 29.37 | 0.62 |
| 64 | 703.90 | 43.00 | 0.67 |

From 32 through 64 nodes the experimental result stays between 0.60 and 0.67 radio-seconds per existing node. A doubling cost 2.23× in these matched runs. The exact ratio depends on the initialization and seed. The structural reason for quadratic cost is stronger evidence than any single timing ratio.

At 128 nodes, seed 91 never reached the stable starting state. After 600 simulated seconds without contention and another 360 with contention the audit found 11,271 missing routes. All four scenarios share that same starting sequence. This is one failed initialization. No join or experimental routing update occurred.

## Why this scales better

In a tree, roughly N nodes advertise N routes each after one addition. Even without retries this sends order N² bytes. A full table takes 11 bytes plus 5 per destination at the routing layer. With MAC and link headers, 46 records fit in a frame. The join from 47 to 48 nodes forces a second frame.

The [sender](../lib/DTPK/DTPKControl.cpp) now has an opt-in host experiment. The direct neighbor advertises its full table so the new node can learn all destinations. Elsewhere a single indirect addition or metric/sequence change fits in 16 routing bytes. This keeps the ideal cost at order N on bounded-degree trees. Loss, simultaneous changes and repeated repairs can still make it worse. Local CPU and memory do not have this scaling guarantee.

The [receiver](../lib/DTPK/DTPKReceive.cpp) requires an exact sender incarnation and base version. It merges the record with that neighbor's saved candidates before ordinary route selection. Stale and duplicate versions are ignored. A missed broadcast can be replayed via a reliable request carrying the receiver's known incarnation and version. If that base is unavailable, the response is a full table. Withdrawals, restarts and multiple changed destinations also use full tables.

The sender retains one sorted table of 5-byte records, a version and one replay packet. The receiver builds a temporary vector during a merge. We have not measured MCU memory or runtime. This uses experimental type 0x4A and extends some repair requests from 7 to 13 bytes. No capability negotiation is implemented. Device builds exclude the experimental packet handling.

Two pilot results drove the design. Sending a small update even on the first hop left a newcomer without a base and raised the 32-node median confirmation to 35.5 seconds. Enabling longer repair requests everywhere raised median airtime in the 8-node fully connected case to 95.6 seconds. The final harness enables the experiment once after stabilization, only on existing nodes whose local table contains an indirect route. The newcomer keeps the original protocol. This is a one-join experiment. Repeated joins, mobility and mixed-version deployments need separate validation.

## Reproduce

Use the [original radio model and traffic definitions](JOIN.md). This is C++ host simulation with synthetic links and no regulatory throttling. Use the same binary without the delta flag to reproduce the original behavior. The comparison script reads the [original runs](growth/) and [new runs](deltas/), verifies pairing and prints individual airtime costs.

```sh
cmake -S simulator/cpp -B simulator/cpp/build-audit
cmake --build simulator/cpp/build-audit --parallel 8
export PYTHONPATH=simulator
python3 bench/join.py --quiet --delta --sizes 4 8 --seeds 91 92 93 94 95 96 97 98 99 100 > /tmp/small.jsonl
python3 bench/join.py --quiet --delta --sizes 16 32 --kinds tree > /tmp/tree.jsonl
python3 bench/join.py --quiet --delta --bootstrap --sizes 46 47 64 --kinds tree --seeds 91 92 93 > /tmp/boundary.jsonl
python3 bench/join.py --quiet --delta --bootstrap --sizes 16 32 --kinds tree --seeds 91 92 93 --scenarios idle passive > /tmp/ideal.jsonl
python3 bench/join.py --quiet --delta --bootstrap --sizes 128 --kinds tree --seeds 91 > /tmp/delta128.jsonl
python3 bench/delta_report.py
ctest --test-dir simulator/cpp/build-audit --output-on-failure
DTP_CPP_NODE="$PWD/simulator/cpp/build-audit/dtprotocol_host_node" python3 -m pytest simulator/tests -q
```
