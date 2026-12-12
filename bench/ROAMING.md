# Roaming and four-board replay, 12 December 2026

The experiment uses two 433 MHz Heltecs (1, 4), a watch (6) and a weak RP2040 (2). All four were flashed with dedicated bench firmware. These builds start silent, require a USB lease and stop on command. The radio settings are 433.425 MHz, SF8, 125 kHz, 4/7, −5 dBm and sync word 0x56. The bench sets a 110 s transmit budget per boot. The hardware logs use synthetic messages.

## What the simulation can predict

All replay modes run the C++ DTPK and LCMM code, each node in a separate process. The simulated MAC models timing and is not a full SX1262. The channel is shared. The software masks discard decoded frames, so masked peers can still sense and interfere with each other. These are controlled changes in connectivity on a single desk. They exclude real walking, antenna rotation, Doppler and outdoor coverage.

The first 394 seconds of run 11 supplied the response-loss estimates. We recorded the initial predictions before run 12, the bridge predictions before run 13 and the console timing variant during run 13, before run 14. Run 15 uses a separate forecast. Each prediction uses eight seeds, 41 through 48. For each scheduled press we compare the median simulated time to a successful destination acknowledgment with the observed time. An unconfirmed send scores 60 seconds, including rejection and a busy queue. Mean absolute error gives every press the same weight. This is a deadline score, not the latency of successful packets alone. The score for confirming within 30 seconds is the mean squared difference between the predicted probability and the observed 0 or 1. Lower is better.

- **legacy** uses the original timed adapter, software masks and a symmetric weak station, without busy-channel feedback to C++.
- **carrier** feeds the end of an ongoing strong transmission to the C++ MAC. The three healthy boards sense each other. None can decode node 2. Its transmissions can still interfere.
- **measured** adds synthetic busy indications at some immediate link replies. This sometimes worsens accuracy. The observations do not establish why some replies were missing.
- **bench** uses the reusable optional carrier sensing in the simulator. It distinguishes a software filter from a direction below detection. It assumes node 2 cannot interfere with the healthy receivers and cannot hear the watch. This is a limiting case for that board. Failure to decode is insufficient to establish absence of RF energy.
- **usb** includes the 25 ms spacing of 96-byte serial chunks. Two simultaneous button presses issued by the same computer can reach the radios 25 ms apart.

Clear-channel assessment already in progress is still approximate. The simulator does not jointly sample overlapping carriers in the C++ busy indication. Capture uses the existing two-sender model with 5 dB margin and a 2 ms lead window. No external interferer was used. We left generic defaults unchanged.

## Firmware options

The control uses the existing `DTP_BATCH_ROUTES` option. Build the four-board experiment with `-DDTP_BATCH_ROUTES -DDTP_ROAMING=1407`. Enable the endpoint role only when a node need not relay other people's data. The stationary or mobile hint and forwarding role remain separate. A node can return to forwarding without a reboot. There is no new wire format or weaker route acceptance rule in this change. The existing [batch compatibility limits](BATCHES.md) still apply.

| Bit | Behavior when enabled |
|---:|---|
| 1 | Hold at most two nonempty, confirmed, single-frame local messages to unicast IDs with no route. Other traffic can pass. No new discovery flood. |
| 2 | A valid destination success retires the matching pending first-hop retry without manufacturing a link acknowledgment. A transmission already in progress can finish. |
| 4 | A mobile source initially attempts a confirmed single twice, waiting 1.2 s plus radio time per attempt. Normal later recovery remains available. |
| 8 | A newly seen relay requesting a table can trigger a reciprocal request before its first beacon. |
| 16 | A mobile table request gets one attempt with a 1.2 s wait. Later periodic repair remains possible. Bits 4 and 16 retain ordinary behavior under strict duty limiting. |
| 32 | Charge local confirmed singles for time in the queue, including when initially routed. Cancel outstanding link retries on expiry. This is an application budget, not a guaranteed hard RF cutoff. |
| 64 | Do not repeat a sequence request when its sender is the only known direct neighbor. A new, as yet unheard neighbor can miss that wave. |
| 128 | Exploratory only. Limit a failed directed search to two further hops. Disabled in 1407. |
| 256 | With multiple destinations pending, issue one background sequence request every two seconds in circular order. Preserve each destination's retry backoff and every fourth full escape flood. |
| 512 | Exploratory five-second interval with bit 256. Disabled in 1407. |
| 1024 | Exempt one current application destination from the additional pacing delay. The background queue still gets its turn. |

The hold is volatile and uses existing local slots. A packet ID means accepted for processing. The send may still time out. Unconfirmed, broadcast and multipart sends do not gain offline storage. Time limits and packet identity remain per transaction. Shorter retries risk abandoning a noisy first hop earlier. Pacing can delay repairs for destinations with no active traffic. Each queued request now has a 32-bit admission time and the stack adds a 16-bit cursor and 32-bit clock, subject to alignment. No extra per-destination table is allocated by the scheduler.

## Test design

Runs 11, 12 and 15 use the same timed presses. The watch switches between the two Heltecs abruptly and with overlap, spends 150 seconds disconnected, then sends immediately on reconnection. The last phase enables the weak station. Runs 13 and 14 use [one shared schedule](roaming_plan.py). The watch is initially the sole bridge. It stops relaying for 103 seconds and resumes 18 seconds after a queued press. Later both the watch and Heltec 4 are endpoints. We test direct and relayed bulk data, loss of direct contact, a weak sender and two competing sends. A contended press does not imply a collision. The radios may defer one transmission.

The serial parser checks the exact bytes, sender and recipient at delivery, rejects duplicate application deliveries and requires delivery before counting success. Radio time sums TX to DONE on each local microsecond clock, excluding preflight probes. This includes small driver costs. Simulator totals sum modeled frame airtime. Overlapping transmitters count separately. Run 11 stopped with one unfinished 18-byte frame. Its TX is counted but its duration is missing. Node 2 had no callback by shutdown in runs 11, 12 and 14. Those attempts count as failures.

The 64-node service workload uses four moving stations, one fixed sender and 55 scheduled 48-byte presses over 1,100 seconds plus drain time. All presses count, including those during outages. Local moves switch to a sibling relay, larger moves cross branches. A relay vanishes at 700 s and returns at 900 s. The static control has no moves or failures. The peer trial directs mobile sends to the next mobile station. The separate failure experiment removes node 16 permanently. Source 32 retries toward node 8 at the next 10 s slot after failure. Recovery measures elapsed time from loss, including retries. A table audit checks every remaining ordered pair every 10 seconds.

The service and join comparisons bootstrap initial routes without contention and then enable contention and check stability. This isolates incremental work and is unsuitable for estimating cold start in the field. The join fixture adds one station to the root of a binary tree. It reports the difference in summed transmit time between a passive join and matched idle run over 180 seconds. Normal sends poll every 500 ms for a route, while early sends submit once at insertion. Background send opportunities occur every ten seconds. Results for small graphs do not prove an asymptotic scaling law.

## Independent hardware checks

The values below are seconds. Deadline error averages across all sends, including the weak uplink. The legacy and carrier columns use the same firmware as the associated physical trial. The firmware options differ across trials. Initial forecasts were made with the corresponding development revision. The later timeout fix can affect replays of earlier revisions.

| Trial | Options | Confirmed | Legacy error | Carrier error | USB error | Real summed TX | Carrier TX |
|---|---:|---:|---:|---:|---:|---:|---:|
| 11, calibration | 0 | 12/14 | 7.95 | 0.56 | | 73.75 | 71.44 |
| 12, handoff | 15 | 13/14 | 8.33 | 1.14 | | 68.73 | 69.37 |
| 13, relay switch | 55 | 12/13 | 16.36 | 2.12 | 1.49 | 73.14 | 72.57 |
| 14, relay switch | 0 | 10/13 | 11.60 | 5.13 | 3.45 | 73.18 | 69.80 |
| 15, handoff | 1407 | 13/14 | 9.78 | 2.59 | 2.86 | 77.35 | 70.45 |

On trial 14, even the adjusted model predicted a successful send after a direct link disappeared. The physical message failed at 60 s. This is the most important remaining prediction error. In trial 13 the same message succeeded at 36.02 s, versus 36.10 s predicted by the carrier model. The two senders' competing messages in trial 13 took 0.78 and 1.71 s. Treating both as simultaneous predicted 7.82 and 9.29 s. Modeling the console narrowed that to 1.05 and 3.60 s. The trial 13 USB results are calibration, since that variant was added after the competing presses. Trial 14 tests it independently.

On the radios, trial 13 held a message while the only relay was an endpoint. It was confirmed at 27.34 s, 9.34 s after the relay resumed forwarding. Trial 14 rejected it immediately. The first mobile-to-mobile message took 7.65 vs 24.34 s. A 512-byte transfer via the watch took 10.89 vs 6.83 s, and a direct one took 3.40 vs 3.27 s. These times include console input and destination confirmation. Each is one observation. The bridge tests do not demonstrate a bulk speedup. No board decoded the RP2040's probes. Its send was still pending at shutdown in trial 14. Trial 13 reported failure 60.03 s after the press.

## 64-node results

The initial development sweeps used seeds 91–96. The selected configuration was evaluated on additional seeds. The tables use the same seeded setup for each control and treatment. Counts below are scheduled application sends, not independent statistical samples. Retry timing changes later interference. A faster handoff can therefore coexist with fewer confirmations over the full workload.

### One permanent relay failure

These are nine paired simulations per condition, seeds 100–108. A detour replaces 32 → 16 → 8 with 32 → 33 → 17 → 8. The equal alternative has the same two-hop length. `SEQ_REQ` is a request for a destination to advertise a fresh route generation. Medians count transmissions over the observation period including all forwarding. They are distinct from the number of requests originally generated.

| Metric | Batch control | Options 1407 |
|---|---:|---:|
| Longer detour, first receipt | 433.31 s | 247.34 s |
| Longer detour, first confirmed message | 461.86 s | 285.22 s |
| Longer detour, sequence requests in 900 s | 24,066 | 4,197 |
| Longer detour, all frames in 900 s | 35,939 | 15,515 |
| Longer detour, all routes correct by 900 s | 0/9 | 0/9 |
| Longer detour, all routes correct and stable by 3,600 s | 7/9 | 9/9 |
| Equal alternative, first confirmed message | 19.50 s | 19.50 s |
| Equal alternative, all routes correct from | 180 s | 170 s |

Each build confirmed the first application transaction or a later retry in every 900 s trial. Options 383, without the demand exception, gave 344.48 s median confirmation on the longer detour. At 900 s the median missing-route count fell from 1,536 to 514, but the median count of broken chains rose from 132 to 291. Extending the horizon gives median start times of observed stable correctness of 3,110 vs 2,510 s with the two censored control trials ranked last. Individual trials can still regress. Seed 102 took 1,770 vs 2,510 seconds. Prefer an equal-length alternative where possible.

### Delivery, latency and airtime

Six paired scenarios per row, seeds 106–111. Each has 330 send opportunities. TX seconds are mean cumulative airtime across all 64 stations per scenario, so they can exceed elapsed wall time. The first number is the control and the second uses 1407.

| Workload | Delivered | Confirmed | Confirmed within 30 s | TX seconds |
|---|---:|---:|---:|---:|
| Static | 330 → 330 | 330 → 330 | 328 → 330 | 745 → 731 |
| Local moves to fixed target | 287 → 294 | 260 → 261 | 232 → 227 | 1,996 → 1,742 |
| Distant moves to fixed target | 292 → 291 | 273 → 255 | 222 → 215 | 2,182 → 1,892 |
| Moving peers plus fixed control | 234 → 234 | 173 → 180 | 128 → 132 | 2,040 → 1,923 |

After a distant move the first send at the change was confirmed in 5/6 trials versus 0/6. But 18 fewer messages were confirmed across the full workload. In a follow-up on those same seeds, repair scheduling alone (1344) gave 275 confirmations, 241 within 30 s, and 1,842 TX seconds. It failed all six instant sends. Adding the queue, deadline and cancellation options (1379) reduced that to 263 confirmations. The result implicates changed traffic timing and several interacting options. It does not identify a single cause. These configurations remain experiments. A queue acceptance is not a delivery guarantee.

### Adding one more station

The two builds had identical median incremental passive airtime and median confirmation time if the caller waited for a route. Only the opt-in build accepted one immediate press before any route existed. The background columns count completed confirmations over the available test windows, including the delay imposed by joining. The 128-node comparison includes just two initial networks because one of three seeds did not reach the readiness requirement.

| Existing stations | Passive extra TX s | Wait for route then send, s from insertion | Submit immediately, s from insertion with 1407 | Background control → active join with 1407 |
|---:|---:|---:|---:|---:|
| 16 | 15.99 | 31.40 | 48.34 | 54 → 47 |
| 32 | 24.18 | 48.84 | 38.72 | 53 → 42 |
| 64 | 53.42 | 31.51 | 44.24 | 54 → 49 |
| 96 | 91.49 | 64.61 | 47.41 | 54 → 41 |
| 128 | 100.62 | 25.19 | 22.81 | 35 → 31 |

All 14 immediate sends on ready networks were confirmed within the 90 s budget with 1407. The 14 control submissions without a route were rejected. An early press does not guarantee earlier delivery. At 64 nodes the background count during the early send was 45, versus 49 when the caller waited. This is not evidence that all topologies scale linearly.

Separately, starting every station concurrently with contention and no ideal bootstrap, both configurations had the same readiness counts by 360 s. The tree succeeded 3/3 at 16, 32 and 64, then 0/3 at 96 and 128. The fully connected graph succeeded 3/3 at 8, 1/3 at 16 and 0/3 at 24 and 32. Readiness here means two correct audits ten seconds apart. It does not require an idle network.

## TCP on the radios

Trial 15 continued after the 855-second comparison window. Two isolated Linux stacks exchanged synthetic data via the radios on the desk and verified both the bytes and the returned SHA-256 digest. Only the client payload counts toward goodput. The elapsed times include TCP setup and the digest response.

| Path | Bridge | Bytes | Handshake | Total | Payload per second |
|---|---|---:|---:|---:|---:|
| Heltec 1 → Heltec 4 | Transparent | 480 | 1.12 s | 18.13 s | 26.48 B |
| Heltec 4 → Heltec 1 → watch | Transparent | 160 | 2.10 s | 54.18 s | 2.95 B |
| Same two hops | Suppress duplicate SYNs for 5 s | 160 | 2.12 s | 7.55 s | 21.19 B |

The existing optional bridge coalesced three repeated SYN or SYN-ACK packets in the last trial. Suppressing a retransmission can also delay recovery if the initial packet is lost. These were sequential trials with one flow each. The different sizes and small sample preclude a stable speedup or sustained capacity claim.

## Follow-up on switching relays

Trial 15 confirmed the immediate return after isolation in 1.49 s, but the abrupt switch took 32.44 s versus the 20.38 s control. The watch sent seven 70-byte frames to the old relay. In a simulated trace a different failure was visible. A new relay had already accepted a packet. Clearing the failed-hop marker then made the original path look usable again. The sender transmitted another copy before the accepted one could return an acknowledgment.

The first implementation of bit 2048 in options 3455 attempted to shorten retries on a previously failed first hop. It checked only freshly selected routes. The timing sweep showed no change from 1407. Options 5503 instead add bit 4096 to 1407. After link success, a routing-table change alone no longer bypasses the normal end-to-end retry timer. There is a cost if the accepting relay immediately disappears. Explicit failure evidence still permits repair.

For 35 switch times at 80–114 s and three seeds per time, the median confirmation at the switch dropped from 15.1 to 10.1 s. Both confirmed 98/105 within 30 seconds and 105/105 within 60 seconds. Across all seven presses per trial, the number of transmitted single-frame DATA packets fell from 3,207 to 2,757. This sweep ends before the weak station joins. It uses the USB timing model.

| 64 stations, six paired seeds | Confirmed, control → 5503 | Confirmed in 30 s | Mean TX seconds |
|---|---:|---:|---:|
| Static | 330 → 330 | 328 → 330 | 745 → 731 |
| Local moves | 260 → 265 | 232 → 235 | 1,996 → 1,707 |
| Distant moves | 273 → 268 | 222 → 222 | 2,182 → 1,936 |
| Moving peers plus fixed control | 173 → 181 | 128 → 140 | 2,040 → 1,914 |

The remaining loss of five confirmations during distant moves matters. For these 330 sends the receiving application got 299 messages versus 292 on the control. A sender without confirmation cannot tell a lost reply from a lost message. The nine-seed 900 s relay failure tests with 5503 gave the same medians as 1407. The extended hour-long check used 1407 only.

## Verification and boundaries

- 374 simulator tests and 23 native tests passed. The sanitizer build also passed 23 native and 11 targeted simulator tests. These are functional checks, independent of radio performance.
- All 15 bounded TLA+ cases behaved as expected, including negative controls. [RepairPacing](../formal/RepairPacing.tla) checks one sender and three destination IDs including wrap-around. Under arbitrary changes in the due set, a continuously due background destination waits fewer than three other scheduling choices. Always taking the smallest ID fails the check. This excludes radio losses, elapsed time and the demand exemption. The existing route and batch models have their original scope. None proves implementation equivalence, end-to-end delivery or correctness of the complete 64-node protocol.
- The ordinary Heltec, watch and RP2040 applications compiled both with default settings and with batches plus 1407. Selected flash use grew by 5,396, 5,504 and 4,928 bytes respectively compared with the current default. Linker-reported static RAM did not change. Heap consumption and battery life were not measured. Hardware trials used the dedicated console builds.

## Why a switch can still take 30 seconds

The simulation reproduced seven consecutive sends to the old relay on 13 of 105 switch times and seeds, in both 1407 and 5503. Those cases had a median 30.53 s delay. Both runs 15 and 16 on hardware hit this pattern. That makes the tail of the distribution important even though the overall median was low. The sample is too small to infer how frequently this happens outside the bench.

The first version of option 2048 missed these cases. The scheduler had already selected the fallback and advanced its timer. A second lookup before transmission could then find no fresh route, leaving the already selected fallback in use. The final version checks the actual submitted next hop, even when the lookup returns nothing. Build 7551 combines this corrected option with 5503. The archived 3455 results describe the earlier implementation in commit ff0c5b4.

In the same 105 simulations, 92 cases still sent twice to the old relay. The remaining 13 sent four times instead of seven. The 95th percentile of the first confirmation fell from 32.00 to 19.31 seconds using the nearest-rank definition. All 735 scheduled messages across the sweep still confirmed within 60 seconds. These runs are short and do not include the damaged station. Reduced retry persistence can hurt a noisy route that remains usable. No setting was enabled by default.

The 45 active, immediate and background-control insertion tests with 5503 matched 1407 on readiness, first-message times, background completions, final route audit and airtime. This comparison includes failures to warm up. It does not test churn with 128 moving nodes.
## Short radio follow-ups

Only the two Heltecs and the watch took part in the final switch tests. The RP2040 stayed stopped on build 15. The switch was scheduled at 95 seconds in both runs. Run 16 uses 5503, and run 17 uses 7551 with the corrected fallback check. The four-board results and all Linux TCP measurements above were made before these short trials. They should not be attributed to the later builds.

Run 16 confirmed all seven sends. Its switch took 29.28 s and the reverse message took 21.89 s. The carrier model predicted 12.63 and 33.27 s. Its mean absolute deadline error of 4.21 s was worse than the legacy model's 3.05 s on this particular schedule. The model more accurately predicts ordinary data transfers than the exact moment of route recovery.

The corrected fallback (7551) got 248/330 distant-move confirmations within 30 s versus 222 for the control. Total confirmations were 271 vs 273. Delivery was 297 vs 292 and mean TX seconds fell to 1,828 from 2,182. For local moves the corresponding figures were 242 vs 232 timely confirmations, 274 vs 260 total confirmations, 297 vs 287 deliveries and 1,658 vs 1,996 TX seconds. These are follow-up results on the same six seeds used to diagnose the issue. The peer-to-peer, hour-long and large insertion tests have not been repeated with 7551.

Run 17 confirmed all three messages, including the abrupt handoff in 22.40 seconds. The watch sent four copies to the old relay, then one to the new relay. The preceding two runs sent seven to the old relay. Time to confirmation was lower than the 29.28 s of run 16 and 32.44 s of run 15 but higher than the 20.38 s of run 11. The corrected firmware used fewer transmissions. Single trials do not establish faster handoffs than the original control.

The final three-radio test used `-DDTP_BATCH_ROUTES -DDTP_ROAMING=7551`. This is a bench candidate. Keep the defaults for production. The acquisition timing, number of usable neighbors and whether the mobile station is the only relay all matter. The watch and both Heltecs run the test console. Node 2 runs the earlier 1407 test console. Every participating board acknowledged STOP in each trial. The final run measured 13.80 s of TX versus 13.74 s predicted by the carrier model. Its handoff prediction was still too optimistic at 12.63 s.

## Startup noise observation

The watch reported −101, −58, −101, −93, −101, −100 and −57 dBm in trials 11–17. A Heltec transmitted between the watch's start command and READY event in both trials with the highest readings. That timing is consistent with a contaminated calibration sample, but the console does not identify the exact per-channel sample times. The MAC compares measured signal power with the stored noise floor plus 15 dB. A value of −57 dBm therefore gives a −42 dBm threshold, above the typical −53 to −59 dBm received signals. The receive interrupt can still defer transmission. The optional replay input `--watch-floor` changes the energy threshold in the bench and USB variants. It does not recreate every interrupt or establish the cause.

Use `--modes bench usb --watch-floor -58 --options 15` to compare `noise12` with `noise12-control`. For run 17, compare `noise17` to `short-157` with `--three --duration 157 --options 7551 --modes bench usb --watch-floor -57`. These checks used the logs after observing the high readings and are separate from the predictions. In run 12, inserting the higher reading increased mean absolute error from 0.91 to 2.23 s in the bench mode and from 1.35 to 2.27 s in the USB mode. Treat this as a sensitivity check. The reading alone did not explain the timing.

## Reproduction

Run from the repository root with the simulator dependencies installed. Use two binaries because the service experiments enable route updates after warmup, while the failure and insertion experiments use batches from boot. The binary built for the physical radios also sets the roaming options at compile time. The simulator sends them to the same C++ logic through its host control command.

```sh
export PYTHONPATH=simulator
cmake -S simulator/cpp -B /tmp/roam -DCMAKE_CXX_FLAGS=-O2
cmake --build /tmp/roam --parallel 8
cmake -S simulator/cpp -B /tmp/boot -DCMAKE_CXX_FLAGS="-O2 -DDTP_BATCH_ROUTES"
cmake --build /tmp/boot --target dtprotocol_host_node --parallel 8
export DTP_CPP_NODE=/tmp/roam/dtprotocol_host_node
boot=/tmp/boot/dtprotocol_host_node
ctest --test-dir /tmp/roam --output-on-failure
python3 -m pytest simulator/tests -q
python3 formal/check.py --timeout 550 --output /tmp/roaming-tla.json
python3 bench/roaming_summary.py
python3 bench/reality_report.py 15 1407 final-predict.jsonl --details
python3 bench/reality.py --binary "$DTP_CPP_NODE" --options 1407
python3 bench/reality.py --binary "$DTP_CPP_NODE" --options 5503 --duration 394 --three
python3 bench/reality.py --binary "$DTP_CPP_NODE" --options 7551 --duration 157 --three
python3 bench/reality.py --binary "$DTP_CPP_NODE" --options 0 55 --bridge
python3 bench/reality.py --binary "$DTP_CPP_NODE" --duration 394 --move {80..114} --seeds 41 42 43 --options 1407 5503 7551 --modes usb
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts static local large --endpoint --batch --maintenance 3 --roaming 0 1407 5503 --seeds {106..111}
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts local large --endpoint --batch --maintenance 3 --roaming 7551 --seeds {106..111}
python3 bench/mobile_service.py --binary "$DTP_CPP_NODE" --layouts large --peer --endpoint --batch --maintenance 3 --roaming 0 1407 5503 --seeds {106..111}
python3 bench/batch_recovery.py --binary "$boot" --roaming 0 383 1407 5503 --seeds {100..108}
python3 bench/batch_recovery.py --binary "$boot" --cases detour --limit 3600 --roaming 0 1407 --seeds {100..108}
for opt in 0 1407; do
  python3 bench/join.py --binary "$boot" --batch --from-boot --roaming "$opt" --kinds tree --bootstrap --quiet --sizes 16 32 64 96 128 --seeds 91 92 93 --scenarios idle passive control active early
  python3 bench/join.py --binary "$boot" --batch --from-boot --roaming "$opt" --kinds tree --sizes 16 32 64 96 128 --seeds 91 92 93 --scenarios warm
  python3 bench/join.py --binary "$boot" --batch --from-boot --roaming "$opt" --kinds dense --sizes 8 16 24 32 --seeds 91 92 93 --scenarios warm
done
```

Hardware uses [the bench projects](README.md) generated with `python3 bench/prepare.py heltec watch rp2040`. Provide the correct board aliases and add the corresponding `-DBENCH_REV=N`, `-DDTP_BATCH_ROUTES` and `-DDTP_ROAMING=options` flags. The programmed revision must match the console argument. Boot each board with the USB console available. Runs 11/12 use `python3 roaming_rf.py N`, runs 13/14 add `--bridge`. For runs 16 and 17 add `--three --duration 394` or `--three --duration 157`, respectively. For run 15, capture line-buffered standard output to a fresh `v15/trace.log`, use `--tcp` and run `bash roaming_tcp.sh 15` on the same host with that working directory. The TCP test needs Linux user and network namespaces and a TUN device. The harness limits the traffic to the two synthetic endpoints. The three healthy radios use the original masks during the TCP phase, so 1 and 4 are direct and 4 and 6 communicate through 1. Physical settings, board identities, local operating constraints and suitability of each antenna need to be checked on any other installation. No original flash dumps are in the repository.

[Raw records](roaming/) include exploratory sweeps. The primary results use `mobile-final`, `peer-final`, `insert-*`, `cold-*`, `recovery-final` and `recovery-long*`. `validation` predates cancellation of expired link retries. The earlier `scale-*` runs enabled updates only after warmup. Their readiness figures cannot establish startup behavior with batching enabled. Each raw hardware log is named for its bench revision. `predict` contains the initial paired handoff forecasts, `bridge` and `usb` contain the role-change forecasts, and `final-predict` contains the forecast for trial 15.
