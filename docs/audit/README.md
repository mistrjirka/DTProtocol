# Device readiness audit

Date: 2026-12-11. The reviewed firmware and Android app are ready for controlled hardware validation. This audit does not establish production readiness. It fixes confirmed defects and adds repeatable checks, but physical radio behavior, phone integration and storage recovery still need device tests.

The protocol work starts from the active `protocol-v2` implementation, not the older GitHub default branch. No device was flashed during this audit.

## Changes implemented

**Restart safety.** Routers now retain the destination generations and smallest distances they have advertised. They save changed bounds before publishing them and restore those bounds before accepting mesh traffic after restart. They also save an advanced local source generation before using it. Live routes are learned again. A failed state write blocks the corresponding publication. This addresses the restart cycle found with TLA+, where a restarted relay could accept a neighbor's stale route back through itself.

**Protocol ownership and timing.** A valid remote metric of 254 no longer discards usable sibling routes in a complete snapshot; reserved infinity 255 remains invalid. LCMM callback and timer handling, multipart transfer ownership and stale completion paths were corrected. The regression suite exercises production C++ code. These changes prevent an old operation from completing or modifying an unrelated operation after its state has changed.

**Simulator behavior.** Packet loss and acknowledgment loss have separate controls. Radio events carry failure/restart epochs, and node clocks follow the correct reboot lifetime. The C++ harness preserves the durable blob across restart while discarding volatile protocol state. Route validation now follows each selected next-hop chain over actual links to its destination. A plausible cached distance alone no longer passes validation.

**Bluetooth gateway.** Commands and asynchronous results belong to a connection generation. A rapid disconnect/reconnect cannot inherit old commands or receive an earlier session's delivery result. Queue cleanup handles lock contention. A route snapshot finishes paging before a queued refresh begins, so large tables cannot restart every five seconds indefinitely. Notifications respect both the negotiated MTU and the 512-byte attribute limit. The [wire contract](../../BLUETOOTH_PROTOCOL.md) documents these boundaries.

**Android app.** LORA-CHAT now has a strict protocol codec, bounded fragment assembly and a single owner for connection and UI state. Discovery, MTU negotiation, subscription and writes are serialized. Permissions, cancellation, stale callbacks and operation timeouts have explicit handling. The UI shows connection setup, destination selection, byte limits and per-message delivery state. Messages remain session-local. There is no durable chat history or background service.

**Board integration.** All three adapters implement the new persistence contract. The watch library was reviewed against the official `t-watch-s3` upstream at `9884d62113cd2f7aa77cd179c346b9017eb08301`. Selected display, touch, interrupt and initialization fixes retain the Picopod radio and UI integration. This is a reviewed S3 update, not an unrestricted dependency upgrade.

## Verification completed

| Check | Result |
| --- | --- |
| Full simulator pytest suite | 346 passed, zero skipped, with both normal and ASan/UBSan C++ binaries |
| Native C++ contract tests | 22 passed in each normal and ASan/UBSan build |
| Benchmark regressions within the full suite | 5 passed |
| Android unit tests | 18 new tests and 1 existing test passed |
| Android build and lint | Debug APK built, lint reported no errors |
| Board builds | Watch, Heltec and RP2040 builds completed |

ASan and UBSan check memory errors and undefined behavior in the exercised host paths. They do not model microcontroller scheduling or physical peripherals.

The [formal verification report](../../formal/README.md) records two passing bounded routing configurations and two deliberate negative controls. The final restart-safe model explored 107,631 distinct states without a routing cycle. The old restart behavior and a relaxed feasibility rule each produce the expected counterexample. This checks a bounded routing model. It does not prove complete firmware correctness, delivery under arbitrary loss, flash atomicity or every network size.

## Measurements and interpretation

The [measurement report](MEASUREMENTS.md) and [raw rows](measurements.json) contain 102 cases: 30 route-convergence cases, 64 transfer-capacity cases and 8 gateway-request cases, across two seeds.

- All 30 route cases reached a checked state with correct forwarding chains. The 32-node line took 135–175 seconds, the ring 110 seconds and the star 115–405 seconds.
- All 176 capacity requests delivered the exact payload once and returned success.
- Random 4096-byte transfers achieved 91.8–114.7 useful bytes/s over one hop without injected random loss and 28.5–29.6 over three hops. Three-hop throughput at 5% modeled loss was 23.0–24.5 bytes/s.
- All 8 gateway-request cases succeeded. Three-hop completion took 145–151 seconds without injected random loss and 170–185 seconds at 5% loss.

The gateway requests 60 seconds, but multipart DTP automatically extends its effective budget. An uncompressed 4096-byte, three-hop transfer receives 470 seconds. The earlier 70.1-second observations were incomplete, not failures.

The app stops waiting after 90 seconds and displays `UNKNOWN`. It does not cancel or resend the transfer, and a later acknowledgment does not update that expired entry. Even the normal 237-byte phone limit can require two LoRa fragments because a single DTP payload holds 233 bytes.

These are model-derived measurements of production C++. The runs omit collisions and regulatory duty throttling and do not implement the production busy-channel CCA handshake. Persistence has no physical write latency or wear cost. Actual shared-radio performance can be worse.

## Required hardware validation

1. Power off the whole routing domain for the first migration, update every participating node, then restart it. Old firmware has no advertised-bound history to restore.
2. Select compatible radio hardware and common settings. Watch and Heltec currently use 868.1 MHz and SF9. RP2040 uses 433.425 MHz and SF8, with 200 kHz SPI.
3. Exercise RP2040 blank/corrupt-state provisioning and physical flash readback. Measure NVS/EEPROM recovery after interrupted writes, latency and wear.
4. Test phone permissions, reconnects, paging, delivery status and the rendered UI against real devices. Run radio tests with interference, busy channels and power interruptions.

## Review locations and further design

- [DTProtocol review branch](https://github.com/mistrjirka/DTProtocol/tree/audit/device-readiness-20261211)
- [LORA-CHAT review branch](https://github.com/mistrjirka/LORA-CHAT/tree/audit/device-readiness-20261211)
- [Picopod watch review branch](https://github.com/mistrjirka/Picopod/tree/audit/watch-readiness-20261211)
- [Picopod Heltec review branch](https://github.com/mistrjirka/Picopod/tree/audit/heltec-readiness-20261211)
- [Picopod RP2040 review branch](https://github.com/mistrjirka/Picopod/tree/audit/rp2040-readiness-20261211)

[IP adaptation](IP_ADAPTATION.md) describes proposed Linux/Wi-Fi integration. [Complexity analysis](../../simulator/COMPLEXITY.md) separates retained protocol responsibilities from possible simplifications. These design proposals are not implemented network interfaces or additional measured guarantees.
