"""Run from DTProtocol root with PYTHONPATH=simulator."""

import itertools
import json
import random
from dataclasses import asdict

from benchmark_readiness import ObservedNetwork


def run(hops, mode, seed):
    net = ObservedNetwork(
        binary="simulator/cpp/build-audit/dtprotocol_host_node",
        seed=seed,
        tick_ms=10,
        sf=8,
        radio_contention=mode != "clear",
    )
    nodes = (1, 4, 6)
    with net:
        for i in nodes:
            net.add_node(i, k_limit=20)
        for a, b in itertools.combinations(nodes, 2):
            net.add_link(a, b, latency_ms=0, jitter_ms=0)
        if hops == 2:
            net.rx_blocked.update([(1, 6), (6, 1)])
        if mode == "capture":
            net.rx_dbm = {
                (1, 4): -55,
                (1, 6): -56,
                (4, 1): -53,
                (4, 6): -51,
                (6, 1): -56,
                (6, 4): -53,
            }
            net.noise_dbm = {1: -88, 4: -104, 6: -101}
            net.capture_margin_db = 5
            net.capture_window_ms = 2
        net.run(60000)
        results = []
        for _ in range(3):
            payload = random.Random(1223).randbytes(512)
            net.run(net.now + 1000)
            route = net.routes(1).get(6)
            if not route or route[1] != hops:
                break
            offset = len(net.application_events)
            t = net.now
            pid = net.send(1, 6, payload, timeout_ms=60000, e2e_ack=True)
            for _ in range(1800):
                net.run(net.now + 100)
                events = net.application_events[offset:]
                ack = [
                    (at, v[0]) for at, n, k, v in events if n == 1 and k == "APP_ACK"
                ]
                if ack:
                    break
            rx = [
                v
                for at, n, k, v in events
                if n == 6 and k == "APP_RX" and int(v[2]) == pid
            ]
            ok = (
                len(rx) == 1
                and bytes.fromhex(rx[0][3]) == payload
                and ack
                and ack[0][1] == 1
            )
            results.append(round((ack[0][0] - t) / 1000, 4) if ok else None)
            if not ok:
                break
        return dict(
            hops=hops,
            mode=mode,
            seed=seed,
            seconds=results,
            medium=asdict(net.medium_metrics),
        )


if __name__ == "__main__":
    print(
        json.dumps(
            [
                run(h, m, s)
                for h, m, s in itertools.product(
                    (1, 2), ("clear", "binary", "capture"), (41, 42, 43)
                )
            ],
            indent=2,
        )
    )
