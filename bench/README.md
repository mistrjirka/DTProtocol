# DTProtocol on four 433 MHz boards

[Short response windows](RESPONSE_WINDOWS.md) compares throughput and discovery during active transfers.

[Airtime, hidden terminals and moving nodes](ISLANDS.md) covers corrected simulator timing, beacon controls and spreading factors.

[Deferred link ACKs and radio duty limits](ACK_DUTY.md) compares two Heltecs with simulated links, dense groups and 64-node trees.

[Batched routes and quieter relays](BATCHES.md) compares the new opt-in firmware with the earlier mobile experiment.

[Message service, relay failures and mobility](SERVICE.md) compares 64-node routes and eight mixed-network layouts.

[Adding one node to a running mesh](JOIN.md) estimates first-message delay, routing airtime and the impact on existing traffic up to 64 → 65 nodes.

[Follow-up measurements and fixes](REPAIR.md) cover live route repair, relay timing, watch USB pacing and Linux TCP. The measurements below are the original baseline.

Measured on 11 December 2026 on grammetry. The two Heltecs and watch carried real Linux TCP over one and two RF hops. The RP2040 decoded other nodes, but no other node decoded its transmissions. The four-board line did not converge. The measurements below use three functioning transmitters.

## Measured application performance

Elapsed time starts with the host's serial command and ends with the sender's end-to-end acknowledgment. All six 512-byte samples used the same deterministic, incompressible bytes from Heltec 1 to watch 6. The receiver delivered each accepted benchmark payload once. The direct link was allowed in the triangle and blocked both ways in the line. The logged next hop and the relay's actual frames confirm forwarding.

| Path | All 512-byte completion times in seconds | Median | Bytes/s at median |
|---|---|---:|---:|
| 1 → 6 | 13.356, 3.170, 3.169 | 3.170 s | 161.5 |
| 1 → 4 → 6 | 15.910, 16.030, 15.725 | 15.910 s | 32.2 |

These are short bursts. The first direct sample waited behind routing traffic after the topology changed. The results include USB, acknowledgments, routing and retries. They do not predict continuous throughput. A separate 1,024-byte transfer from 1 to 4 completed in 14.35 s (71.4 B/s). An overlapping second multipart submission was rejected immediately with packet ID 0, as expected. One transfer was outstanding per source during the matched runs.

## Linux TCP

Two separate network namespaces, each with its own Linux TCP stack and TUN interface, were connected through serial → DTP → radio → DTP → serial. No external routing, host forwarding, TCP proxy or header compression. The test sent whole IPv4 datagrams through DTP, using link retries but no additional DTP end-to-end ACK for TCP. MTU 212, initial congestion window one segment, route minimum retry timer 4 s. Linux still retransmitted the initial SYN. Both the exact payload at the server and the SHA-256 response at the client were checked.

| Path | User bytes | Connect | Connect through digest receipt | Effective B/s |
|---|---:|---:|---:|---:|
| 1 → 4 | 160 | 1.08 s | 8.67 s | 18.5 |
| 1 → 4 | 480 | 1.08 s | 14.98 s | 32.1 |
| 1 → 4 → 6 | 160 | 1.93 s | 34.55 s | 4.63 |

One run per row. The 160-byte comparison also changes the receiver. The two-hop server had verified the data around 17 s, but the client waited until 34.55 s for the checksum. Transport retries queued repeated segments. No sustained TCP rate, reliable FIN exchange, Wi-Fi gateway, IPv6 or general-purpose tunnel was tested. The control using /dev/null bypasses the radios and is excluded.

## Routing and restart findings

- Before the fix, two reliable requests started TX without TX_DONE. LCMM draws jitter immediately after starting a reliable frame. RadioLib 6.6 SX126x::randomByte enters receive and then standby. Calling it there interrupts the radio. [0cf2481](https://github.com/mistrjirka/DTProtocol/commit/0cf2481227aae923c935bbe2a8052402a90ea6d6) seeds a scheduling generator once before interrupts. The four-board run then logged 538 MAC transmissions and 538 completions. No persistence migration was performed.
- On a 16 s partition, a 16-byte message stayed pending, arrived once 4.31 s after the watch rejoined and got its ACK in 21.53 s total. The route subsequently shortened from two hops to one.
- When the direct link was cut again at 195.32 s, a 512-byte transfer queued at 195.95 s failed at 325.95 s. The direct route remained visible at 311.13 s, disappeared by 315.13 s, and both endpoints had a relay route at 331.13 s. Routes were sampled every 4 s. The next two submissions succeeded. The 120 s hard neighbor expiry leaves little room inside the 130 s effective multipart deadline. Test earlier directed repair on repeated failed link acknowledgments while preserving feasibility bounds. This failure remains open.

## Collision and idle-channel measurements

Heltecs 1 and 4 sent valid 32-byte LoRa probes with alternating launch order. About 171 ms per frame at SF8. Offsets are **commanded** delays, with USB and board timing uncertainty. Two runs of six pairs per offset. The watch measured isolated signals around −56 and −51 dBm respectively.

| Offset | Watch decoded only 4 | Neither | Both |
|---:|---:|---:|---:|
| 0 ms | 12 | 0 | 0 |
| 30 ms | 3 | 9 | 0 |
| 110 ms | 6 | 6 | 0 |
| 220 ms | 0 | 0 | 12 |

At zero offset the RP2040 decoded 1 in all six pairs it observed. Which packet survives depends on the receiver. Failed CRC and no receive event both count as no valid packet. This was overlapping test traffic, with no external noise generator.

Each idle measurement uses 200 instantaneous RSSI readings about 5 ms apart in the four-board run. Values are radio estimates and include local interference and receiver offsets.

| USB hub port / test ID | Hardware | Min / median / max dBm |
|---|---|---|
| 1 | Heltec via CP2102 | −89 / −88 / −87 |
| 4 | Heltec via CP2102 | −105 / −104 / −103 |
| 6 | T-Watch S3 via native USB | −102 / −101 / −100 |
| 2 | Custom RP2040 with LLCC68 | −117 / −116 / −114 |

The RP2040 received Heltec 1 near −97 dBm while the watch measured −56 dBm. It received Heltec 4 near −124 dBm. No peer decoded its three isolated probes or subsequent mesh traffic, even though its TX completion events fired. The owner reported possible antenna damage. We stopped its transmitter. Repair or verify the antenna path before any further TX. The logs cannot establish the fault location. The RP2040 serial formatter omitted floating-point fields, so use the integer RX field for its signal strength.

## Simulation

Three physical links, with endpoint receive filters in both directions for the two-hop runs. The shared simulator keeps filtered frames visible to carrier sensing and interference. Optional capture lets the stronger packet survive if its power advantage reaches a configured margin and its start is early enough. We tried a 5 dB margin and 2 ms acquisition window. These are hypotheses informed by this bench. No universal threshold was measured. Unknown powers or multiple interferers retain conservative collision handling. The Python carrier check can now average three signal readings against the measured idle level plus squelch.

The timed C++ adapter runs the real routing and reliability code with a simulated MAC. SF8, BW125, CR4/7, 10 ms ticks, 60 s warmup, seeds 41–43, same 512-byte data. Each seed stops on its first failed transfer. Times are medians of successes. Simulation excludes serial transport.

| Model | One hop | Two hops |
|---|---|---|
| Ignore contention | 2.97 s (9/9) | 11.41 s (9/9) |
| Drop any overlap | 7.25 s (8/9) | 0/3 successful |
| Allow capture | 7.07 s (9/9) | 17.24 s (9/9) |
| Hardware | 3.17 s (3/3) | 15.91 s (3/3) |

Capture improves the two-hop prediction, but the simulated two-hop range is 11.37–127.04 s. The model still overestimates one-hop delay. The timed C++ adapter assumes clear channel during its synchronous carrier check. Next, let it defer busy transmissions while staying in RX, and replay the recorded per-receiver power and overlap timing. Characterize packet lock with finer offsets and controlled attenuation before fitting capture probabilities. Software filtering does not reproduce physical isolation or a hidden terminal. Results are small-sample calibration data.

## Reproduce

From the repository root, run `python3 bench/analyze.py` to check the traces. With the audit host binary built, run `PYTHONPATH=simulator .venv/bin/python bench/compare.py` to repeat the simulator run. See [model.json](model.json) and [serial and TCP traces](results). The serial traces omit boot chatter. The original host logs and private flash backups remain on grammetry, outside Git.

The [Heltec](https://github.com/mistrjirka/Picopod/tree/bench/heltec-433-20261211), [watch](https://github.com/mistrjirka/Picopod/tree/bench/watch-433-20261211) and [RP2040](https://github.com/mistrjirka/Picopod/tree/bench/rp2040-433-20261211) branches contain the standard applications, built separately. Bench firmware uses the same protocol with temporary IDs, volatile routing, sync word 0x56, serial telemetry and receive masks before link ACK processing. It starts receive-only and omits the watch UI and BLE. The installed images are identified in [images.sha256](results/images.sha256). Source formatting was cleaned up after flashing.

1. Place the board checkouts beside DTProtocol as Picopod-heltec-audit, Picopod-watch-audit and Picopod-rp2040-audit. Run `python3 bench/prepare.py heltec watch` to generate separate rf-heltec and rf-watch projects. Build each with PlatformIO. Verify the board, antenna, current flash layout and backups before upload.
2. Use 433.425 MHz, SF8, BW125, CR4/7, explicit header, CRC, eight-symbol preamble, −5 dBm requested. No radiated-power measurement. The firmware limits estimated TX per boot to 110 s with padding, and requires a serial heartbeat during mesh runs. Track cumulative airtime across resets. The cap resets at boot and is not a rolling regulatory limiter.
3. Map verified serial paths to /dev/p1, /dev/p4 and /dev/p6. Heltecs use UART0. From a clean working directory create an empty commands file and run `python console.py 1 4 6 > run.log` with pyserial. Check STATUS 0 for each. Run `python trials.py 146` for raw tests before starting the mesh.
4. Create an empty mesh file to turn on route polling. Append the lines below to commands for the line topology. IDs equal port labels only in this test. Each mask is the sum of 1 shifted left by each permitted immediate sender ID. Use a fresh domain and generation for each new bench run.

```text
1 start 1 16 301
4 start 4 66 301
6 start 6 16 301
```

5. Wait for 6/4/2 at 1 and 1/4/2 at 6. Run `python send.py 1 6 512 run.log` or `unshare -Ur python tcp.py run.log 1 6 160` on Linux with TUN and Python 3.12+. Use one workload at a time. Allow outstanding traffic to drain. Append `1 mask 80` and `6 mask 18` to allow a triangle. The historical 84 mask also included the silent RP2040.
6. Append `146 stop`, verify STOP from each device, then create an empty end file to close the console. Reboot to start a new run. All four boards acknowledged STOP at the end of this session.
