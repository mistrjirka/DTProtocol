# Link ACKs and airtime limits · 12 December 2026

The simulated capacity numbers below predate the [RF deadline correction](ISLANDS.md). The hardware results are unchanged.

A receiver sometimes hears a packet while it must still wait before transmitting. Dropping its link acknowledgment (ACK) can cost the sender a full retry and stall unrelated traffic. The default now retains up to four blocked unicast ACKs for less than 2.6 seconds. Build with `-DDTP_DEFER_LINK_ACK=0` for the older retry policy. Keep the same setting across all translation units of a build. Old and new peers use the same packets.

Each entry holds only a peer, a link ID and a local timestamp. A duplicate may be answered immediately. It cannot extend the retention time or take two slots. An excess or expired entry falls back to sender retries. Only temporary MAC denials qualify. The receiver still delivers the data and the destination still has to send its own confirmation when requested. A peer reboot that reuses a link ID inside this window remains ambiguous on the existing wire format.

## Two Heltecs on air

Both nodes used the existing 10% limit throughout. Each run started with both serial ports opening, then 16 ICMP requests from the USB client of one board to the other board's own IPv4 address. The first request went out at 20 s, then one every 6 s. Sources cycled through 1, 4, 4, 1. Each echo carried 16 data bytes. The harness checked addresses, both checksums, sequence, identifier, payload and serial CRC. All requests had at least 26 s to finish. Observations ended at 136 s.

| Firmware | Replies by end, first and second run | Within 20 s | Median of received replies |
|---|---:|---:|---:|
| Original | 5/16 and 6/16 | 2/32 | 55.04 s |
| Queued | 16/16 and 16/16 | 32/32 | 1.78 s |

Order was original, queued, queued, original. [Recorded round trips](ack/heltec.jsonl) are seconds. A null means no reply before the observation ended. The common 20 s window is the fairest comparison. Missing replies might have arrived later. Two runs per profile on one bench cannot predict a field delivery rate. Concurrent traffic from nearby peers was uncontrolled.

Both builds used Picopod Heltec `826e3cbc` and gateway DTP `c3aef53`. The candidate used revision `69ebc71` of `include/lcmm.h` and `lib/lcmm/lcmm.cpp` with the flag enabled. Both original application images were verified before flashing and restored after testing. No change to a board's radio limit or IP settings is required.

## Simulated radio limits

All limits above 10% are simulation inputs only. The percentage is per transmitter. Simultaneous transmissions can still collide. The host processes run the real C++ link and routing code. Python supplies the RF environment, time, carrier sensing and collision behavior. The simulated MAC cannot reproduce every busy-radio interrupt. All rows use SF8, 125 kHz and coding rate 4/7.

| Limit | Two-hop echo median, queued | Two-hop 95th percentile, original → queued | One-hop B/s, original → queued | Two-hop B/s, original → queued |
|---|---:|---:|---:|---:|
| 10% | 6.45 s | 22.26 → 10.77 s | 9.5 → 19.3 | 4.3 → 8.1 |
| 20% | 3.63 s | 20.28 → 11.52 s | 13.8 → 38.6 | 6.9 → 16.7 |
| 30% | 2.80 s | 20.16 → 16.25 s | 20.1 → 57.3 | 9.8 → 23.6 |
| 50% | 2.19 s | 15.80 → 9.50 s | 27.5 → 63.5 | 15.2 → 21.3 |
| 100% | 1.95 s | 16.08 → 15.95 s | 33.9 → 55.8 | 16.1 → 22.1 |

[Echo and stream trials](ack/echo.jsonl) use separate workloads. Each echo profile has 50 paired seeds (101–150), one 49-byte DTP request and a same-size reply after 20 ms. The payload matches the size of the encapsulated ICMP packet. The IP stack and USB are absent. Failures rank after successful replies. The stream counts 184-byte payloads delivered in 120 seconds, one outstanding confirmed message, averaged over 10 seeds (101–110). These are application bytes per second. TCP performance can differ.

At 10% and 5% injected loss on two hops, timely echoes improved from 37/50 to 48/50 within 20 s. At 30% with the same loss, both returned 47/50 within 20 s. At 20% without added loss the median rose slightly from 3.49 to 3.63 s while long waits fell. Higher limits can also let a relay and its neighbors compete more often. The small stream samples do not establish an optimum.

## Cold 64-node tree

Mean share of 4,032 ordered pairs with a complete forwarding chain after five minutes. Five simultaneous boots per configuration, seeds 401–405. Each node except 1 connects to its ID divided by two, rounded down. No artificial initialization or extra random loss.

| Limit | Original | Queued | Queued + batched changes |
|---|---:|---:|---:|
| 10% | 53.8% | 68.4% | 97.4% |
| 20% | 78.0% | 88.7% | 100% |
| 30% | 76.1% | 91.0% | 100% |
| 50% | 81.8% | 95.1% | 100% |
| 100% | 90.7% | 93.8% | 100% |

At 20% the queued profile reached 23.8% at 30 s while queuing with batches reached only 12.1%. Batches saved aggregate transmission time over five minutes (1,301 → 735 s). These route checks cannot establish message reliability. See [network records](ack/net.jsonl).

## Dense networks and mobility

Sixteen mutually audible stations ran for three minutes before ten different senders attempted one confirmed 32-byte message each to node 1, spaced 20 s apart. Count every attempt, including rejected sends. Five seeds per setting. With all stations relaying at 20%, the original profile received 43/50 by the end, compared with 31/50 for queued ACKs. Only 2/50 arrived within 30 seconds in either case. For dense installations this regression is a reason to compare the immediate-only build before deployment.

A [simulator-only scheduling experiment](ack/paced.jsonl) kept requests in order but waited 30 s between table request submissions when at least six neighbors were known. The earlier exploratory cap discarded excess requests until another trigger. These policies have different costs. With four relays, waiting peers can still face minutes of delay. No pacing policy was installed on the boards.

| Limit | Four relays, queued, received within 30 s | Four relays, queued + paced, within 30 s | Moving sender, queued + paced + hold, within 30 s |
|---|---:|---:|---:|
| 10% | 11/50 | 45/50 | 0/20 |
| 20% | 6/50 | 49/50 | 4/20 |
| 30% | 6/50 | 50/50 | 5/20 |
| 50% | 10/50 | 50/50 | 10/20 |
| 100% | 12/50 | 50/50 | 9/20 |

The [moving sender](ack/roam.jsonl) joined the group through relay 2 alone and switched to relay 3 alone after 120 s. It sent at 10 and 70 s after each change. Roaming option 35 includes a short hold and source queue deadlines. A physical path existed at every send. Even at 50%, only 14/20 arrived by the end. Reserve service for new contacts before promoting a pacing policy to firmware.

## Reproduce from the protocol root

Use the host dependencies in [the simulator guide](../simulator/cpp/README.md). Each command emits one JSON line per trial. The first two commands below build the node. Worker count can be reduced without changing seeds.

```sh
cmake -S simulator/cpp -B simulator/cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build simulator/cpp/build -j 8
export PYTHONPATH=simulator
node="$PWD/simulator/cpp/build/dtprotocol_host_node"
python3 bench/ack_echo.py --binary "$node" > echo.jsonl
python3 bench/ack_duty.py --binary "$node" --scenarios four dense roam tree --modes stock queue batch > net.jsonl
python3 bench/ack_duty.py --binary "$node" --scenarios four dense --modes queue --intervals 30 > paced.jsonl
python3 bench/ack_duty.py --binary "$node" --scenarios roam --modes hold --intervals 0 30 > roam.jsonl
```

The [bounded ACK model](../formal/DeferredAck.tla) checks queue identity, order, capacity and expiry. The negative control fails when it ignores the peer. Neither the model nor the tests guarantee progress under arbitrary interference.
