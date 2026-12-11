"""Replay a direct link cut with the same Python medium for both C++ versions."""

import csv
import itertools
import random
import sys

from benchmark_readiness import ObservedNetwork


def measure(binary, mode, size, seed):
    with ObservedNetwork(
        binary=binary, seed=seed, tick_ms=20, sf=8,
        radio_contention=mode != "clear",
    ) as net:
        for i in (1, 4, 6):
            net.add_node(i, k_limit=20)
        for a, b in itertools.combinations((1, 4, 6), 2):
            net.add_link(a, b, latency_ms=0, jitter_ms=0)
        if mode == "capture":
            net.rx_dbm = {
                (1, 4): -55, (1, 6): -56, (4, 1): -53,
                (4, 6): -51, (6, 1): -56, (6, 4): -53,
            }
            net.capture_margin_db = 5
            net.capture_window_ms = 2
        net.run(60_000)
        assert net.routes(1).get(6) == (6, 1)
        net.rx_blocked.update([(1, 6), (6, 1)])
        data = random.Random(1223).randbytes(size)
        start = net.now
        pid = net.send(1, 6, data, timeout_ms=90_000 if size == 48 else 60_000, e2e_ack=True)
        assert pid
        route = None
        for sec in range(1, 151):
            net.run(start + sec * 1000)
            if route is None and net.routes(1).get(6) == (4, 2):
                route = sec
            if net.app_acks(1):
                break
        rx = [(t, v) for t, n, k, v in net.application_events if n == 6 and k == "APP_RX"]
        ack = [(t, v) for t, n, k, v in net.application_events if n == 1 and k == "APP_ACK"]
        assert len(rx) <= 1 and len(ack) <= 1
        if rx:
            assert int(rx[0][1][2]) == pid and bytes.fromhex(rx[0][1][3]) == data
        ok = bool(ack and ack[0][1][0] == 1)
        assert not ok or rx
        return [mode, size, seed, route, round(rx[0][0] - start) if rx else None,
                round(ack[0][0] - start) if ok else None, net.frames_by_type["SEQ_REQ"]]


if __name__ == "__main__":
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["mode", "bytes", "seed", "via4_s", "rx_ms", "success_ms", "seq_frames"])
    for size in (48, 512):
        for seed in range(41, 54):
            for mode in (("clear", "capture", "binary") if seed <= 43 else ("capture",)):
                writer.writerow(measure(sys.argv[1], mode, size, seed))
                sys.stdout.flush()
