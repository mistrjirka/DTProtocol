# Recovering from a blocked link on 433 MHz

The source switched to the relay during a live transfer. The 512-byte message arrived once after 41.38 s and the sender received confirmation after 43.48 s. The same test on the old build timed out after 130.09 s without delivery.

## Hardware

Heltec 1 sent the same incompressible bytes to watch 6, with Heltec 4 available as a relay. Firmware suppressed reception in both directions between 1 and 6 after the radio decoded a frame. All three still shared the RF channel. The RP2040 stayed stopped in the repeat tests. See [the original setup](README.md) for radio settings and the earlier four-board measurements.

| 512-byte transfers | Baseline d176d3a | Repair 4198613 | Repair plus datagram pacing be0a4fd |
|---|---:|---:|---:|
| Direct, seconds to confirmation | 13.356, 3.170, 3.169 | 3.170, 3.169, 7.496 | See restoration check |
| Direct median | 161.5 B/s | 161.5 B/s | |
| Link blocked just before submission | Timeout | 43.478 s | Same multipart code |
| Established two-hop path, seconds | 15.910, 16.030, 15.725 | 20.746, 14.620, 8.936 | 6.401, 10.571, 10.694 |
| Two-hop median | 32.2 B/s | 35.0 B/s | 48.4 B/s |
| Source starts within 5 ms of a relay fragment | 7 of 15 | 0 of 17 | 0 of 9 |

The timing uses the serial reader clock from command to source ACK. The receiver delivered each successful sample exactly once with the expected bytes. The two updated builds use the same multipart path. Across both runs its median was 10.633 s (48.2 B/s). The spread is large. The first run included relay retries and reverse control traffic. Only three samples per run, different boot timing and an extra weak radio active in the baseline limit attribution. Near-simultaneous starts indicate collision risk. They do not measure every collision or prove either frame was lost.

The first route poll showing 1 → 4 → 6 was 23.54 s after the block. The watch could return the ACK via the incoming path while its independently selected route still showed 1 as direct. The first test stopped when the reverse route had not changed 30 s after confirmation. We restarted the same images with both directions already blocked for the steady line trials. After unblocking, both endpoints showed direct routes within 10 s and the next transfer passed.

## What changed

- Exhausting the link retries records the actual next hop. The source retries the missing fragment before later initial fragments. A fallback deadline now expires even if the scheduler checks it repeatedly.
- After at least 12 s without direct evidence, a failed selected hop can be bypassed locally using a feasible candidate. When a different candidate needs a newer destination sequence, the source sends a directed request and allows at least 10 s for the reply before falling back to the old hop. The source can use the new path as soon as it qualifies. A valid direct reception clears the hint. There is one hint per neighbor, only for the last affected destination. The accelerated sequence request is disabled under fallback duty-cycle pacing.
- The ordinary 120 s expiry, route advertisements, packet format and five data attempts stay intact. With multiple known neighbors a background probe of a stale peer gets one attempt per maintenance interval. It can take longer to confirm a marginal link if that probe is lost.
- After the first hop accepts a fragment, a datagram without a DTP end-to-end ACK or a returning end-to-end ACK, the source leaves time for forwarding. Urgent route repair uses the same rule for directed sequence requests and snapshot requests. The allowance is the estimated frame airtime plus a link ACK and 80 ms. Responses and forwarded application traffic can still pass. This can leave idle airtime if the relay does not forward promptly. Direct data has no added turn.

## Simulator

The same Python radio model ran both C++ versions. At 60 s the direct path was blocked just before submission. Each size used seeds 41–43 in clear, binary collision and capture modes, plus seeds 44–53 in capture mode. These 19 cases reuse some seeds across modes. Each result requires the correct bytes and a successful sender callback within 150 s of submission.

| Payload | Baseline | Updated | Updated median of successes |
|---|---:|---:|---:|
| 48 B | 2/19 | 17/19 | 29.08 s |
| 512 B | 0/19 | 19/19 | 63.91 s |

Short messages still failed on capture seeds 50 and 52. Seed 50 had succeeded late on the baseline. This is a tradeoff in individual timing cases. The timings are wall time in the model, including queueing, and use event timestamps because the protocol's 16-bit ping value can saturate.

On an established two-hop route the capture model's median 512-byte time fell from 17.24 s to 12.91 s. The direct capture median changed from 7.07 to 7.29 s. Under binary collisions the direct median rose from 7.25 s (8 successes) to 10.03 s (9 successes). With a clear channel it stayed at 2.97 s. Neither model reliably predicts individual radio trials.

For four queued unacknowledged datagrams of 60, 52, 212 and 52 bytes, the extra forwarding window reduced median time to last delivery from 18.23 s to 8.45 s across 13 two-hop seeds. Both delivered 52/52 datagrams. Direct results were identical, 49/52 packets and 11/13 complete bursts. These are one-way bursts without Linux TCP.

## Linux TCP and the watch USB queue

The first two-hop TCP retest delivered the 160 bytes to the server but the client timed out. The 84-byte IPv4 reply emerged as 67 bytes. A second build produced a 75-byte reply, then recovered through Linux retransmission after 67.44 s. A further trial produced a merged 140-byte record and was stopped. See the DATA records in `line.txt` and `stream.txt`. These trials are excluded from the paced comparison.

The watch's native USB driver has a 256-byte default receive queue. Two commands carrying a pure ACK and the digest reply total 292 ASCII bytes with their command prefixes and newlines. In the failing cases the second command had no QUEUED response until a later poll. The observed lengths and timing indicate lost serial input before RF transmission. The host now writes to the watch in chunks of at most 96 bytes, separated by 25 ms. The TCP harness rejects mismatched IPv4 lengths. There is no new DTP header or radio retransmission policy for USB.

The optional setting `DTP_SYN_GAP=5` suppresses repeated SYN or SYN-ACK packets with matching ports, sequence, acknowledgment and flags within five seconds of the previous forwarded copy. It applies only to the single-connection bench bridge. It keeps both Linux TCP stacks and sends whole IP datagrams. The default is off. The cost is a longer wait for a later TCP retry if an initial handshake packet is lost.

All paced trials used a 160-byte payload and required the correct SHA-256 reply. Time starts at connect and ends at the client receiving the digest.

| Two-hop trial | Connect | Total |
|---|---:|---:|
| Duplicate SYN filtering, first | 2.09 s | 7.69 s |
| Transparent TCP control | 7.21 s | 51.85 s |
| Duplicate SYN filtering, repeated | 17.89 s | 46.07 s |
| Duplicate SYN filtering, fresh start | 2.09 s | 13.97 s |

The three filtered trials had a median of 13.97 s for 160 bytes plus the digest response. This sample is too small to claim a fixed speedup. The 46.07 s run started with queued packets from the previous control, causing extra TCP resets. The bridge now ignores incoming packets from a previous client port. The final fresh run used that check. All 62 delivered IP packets across the two paced recordings had the expected IPv4 length. This verifies delivery for the test connection only. A 512-byte direct transfer after restoring both directions finished in 3.170 s. The three boards acknowledged STOP and the original flash backup checksums still match.

## Reproduction and files

- [Serial recordings and model results](repair/) include the cut and steady line on 4198613, and the stream, paced and repeat trials on be0a4fd. The last three use the same test images. The first historical comparison uses [four.txt](results/four.txt). USB boot chatter is omitted. Earlier failed TCP attempts are retained as tcpr2 and tcpr4 files.
- Run `python3 bench/check_repair.py` from the repository root to verify the traces. For the simulation use `PYTHONPATH=simulator python3 bench/cutover.py PATH_TO_HOST_NODE` for d176d3a and be0a4fd. Use `bench/burst.py` with 4198613 and be0a4fd for the datagram comparison. Use `bench/compare.py` for established paths. The final firmware's host node reproduced the same cutover CSV and established-path JSON as 4198613.
- For a bench test use the [hardware setup](README.md) with a dedicated console owner. The 1, 4 and 6 receive masks are 80, 66 and 18 in the triangle. Set both endpoint masks to 16 for a line. The unchanged relay hears both. The controlled TCP test used `DTP_SYN_GAP=5 unshare -Ur python3 tcp.py LOG 1 6 160` from the bench directory. For a transparent control omit the environment setting. Start from idle queues for comparable trials.
- Final tests passed on 22 native contracts and 352 Python tests. The regular Picopod app builds also compiled on [Heltec](https://github.com/mistrjirka/Picopod/commit/db2827dcd2dc40de9b6863bbd84b8e85db4b152d), [watch](https://github.com/mistrjirka/Picopod/commit/26222a10e014cd6209e964f369a4796072ec6e29) and [RP2040](https://github.com/mistrjirka/Picopod/commit/a1d491b2b062768c0f6c743781d3131224254d2e). Only the isolated bench images were used for the RF trials.
