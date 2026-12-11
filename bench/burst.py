"""Small datagrams queued without DTP end-to-end acknowledgments."""

import csv
import random
import sys

from benchmark_readiness import ObservedNetwork


def measure(binary, seed, hops):
    with ObservedNetwork(
        binary=binary, seed=seed, tick_ms=10, sf=8, radio_contention=True,
    ) as net:
        for i in (1, 4, 6):
            net.add_node(i, k_limit=20)
        for a, b in ((1, 4), (1, 6), (4, 6)):
            net.add_link(a, b, latency_ms=0, jitter_ms=0)
        if hops == 2:
            net.rx_blocked.update([(1, 6), (6, 1)])
        net.rx_dbm = {
            (1, 4): -55, (1, 6): -56, (4, 1): -53,
            (4, 6): -51, (6, 1): -56, (6, 4): -53,
        }
        net.capture_margin_db = 5
        net.capture_window_ms = 2
        net.run(60_000)
        for _ in range(12):
            if net.routes(1).get(6, (0, 0))[1] == hops:
                break
            net.run(net.now + 5000)
        assert net.routes(1)[6][1] == hops
        start = net.now
        rng = random.Random(seed)
        sent = {}
        for length in (60, 52, 212, 52):
            data = rng.randbytes(length)
            pid = net.send(1, 6, data, timeout_ms=60_000, e2e_ack=False)
            assert pid and pid not in sent
            sent[pid] = data
        net.run(start + 60_000)
        received = [(t, v) for t, n, k, v in net.application_events if n == 6 and k == "APP_RX"]
        for t, v in received:
            assert sent.pop(int(v[2])) == bytes.fromhex(v[3])
        return [seed, hops, len(received), round(received[-1][0] - start) if not sent else None]


if __name__ == "__main__":
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["seed", "hops", "received", "complete_ms"])
    for hops in (1, 2):
        for seed in range(41, 54):
            writer.writerow(measure(sys.argv[1], seed, hops))
            sys.stdout.flush()
