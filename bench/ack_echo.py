"""Small request/reply latency and sustained payload rate at simulated duty limits."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json
import random

from timed_cpp_backend import TimedSharedCppNetwork


def trial(args, beacon=None, *, window=None, repeated=False, payload_size=184, observer=None):
    binary, workload, duty, queue, hops, loss, seed, sf = args
    row = dict(sf=sf, workload=workload, duty=duty, queue=queue, hops=hops, loss=loss, seed=seed)
    if window is not None:
        row.update(window=window, repeated=repeated, payload_size=payload_size)
    network = observer or TimedSharedCppNetwork
    with network(binary=binary, seed=seed, sf=sf, bandwidth_hz=125000,
                 coding_rate_denominator=7, duty_cycle_percent=duty,
                 tick_ms=10, carrier_sense=True, radio_contention=True) as net:
        path = {1: [4, 6], 2: [4, 1, 6], 3: [4, 1, 2, 6]}[hops]
        for node in path:
            net.add_node(node, mobile_hint=node == 6)
            net.nodes[node].command(f'DEFER_LINK_ACK {int(queue)}')
        net.nodes[6].command('MOBILE_ENDPOINT 1')
        for src, dst in zip(path, path[1:]):
            net.add_link(src, dst, latency_ms=0, loss=loss, ack_loss=loss)
        start = (35000 if hops == 1 else 65000) + 10 * ((seed * 311) % 1500)
        if hops == 3:
            start += 30000
        net.run(start)
        if 4 not in net.routes(6) or 6 not in net.routes(4):
            return dict(row, status='no route')
        if window is not None:
            for node in net.nodes.values():
                node.command(f'RESPONSE_WINDOW {window} {int(repeated)}')
        if beacon is not None:
            guard, cap, bursts = beacon
            row.update(guard_ms=guard, cap_ms=cap, bursts=bursts)
            for node in net.nodes.values():
                node.command(f'BEACON_GUARD {guard} {cap} {int(bursts)}')
        if beacon is not None or window is not None:
            collisions = net.medium_metrics.collision_drops
            deferrals = net.rf_metrics.regulatory_deferrals
        before = net.rf_metrics.regulatory_airtime_ms
        if workload == 'echo':
            # 5-byte tag + IPv4 + ICMP + 16 data bytes. The harness answers
            # after 20 ms, without a real IP implementation or Wi-Fi driver.
            body = random.Random(seed).randbytes(48)
            request, reply = b'Q' + body, b'R' + body
            net.send(4, 6, request, 30000, False)
            first = None
            for dt in range(10, 60001, 10):
                net.run(start + dt)
                if first is None and received(net, 6, request):
                    first = dt
                if first is not None and dt == first + 20:
                    net.send(6, 4, reply, 30000, False)
                if received(net, 4, reply):
                    return dict(row, status='ok', ms=dt)
            return dict(row, status='timeout')

        rng = random.Random(seed)
        sizes = {}
        if observer:
            net.start_measurement(start)
        # One outstanding confirmed application message, 184 bytes by default.
        # Count only bytes that actually reach the receiving application.
        acks = 0
        for dt in range(0, 120000, 50):
            net.run(start + dt)
            if observer:
                net.observe(dt)
            if len(net.app_acks(4)) != acks:
                continue
            data = rng.randbytes(payload_size)
            if net.send(4, 6, data, 30000, True):
                sizes[data.hex()] = len(data)
                acks += 1
        net.run(start + 120000)
        if observer:
            row.update(net.results())
        arrivals = [fields[3] for event, fields in net.nodes[6].events if event == 'APP_RX']
        assert len(set(arrivals)) == len(arrivals)
        if beacon is not None or window is not None:
            row.update(collisions=net.medium_metrics.collision_drops - collisions,
                       deferrals=net.rf_metrics.regulatory_deferrals - deferrals)
        return dict(row, status='ok', sent=acks, received=len(arrivals),
                    bytes=sum(sizes[key] for key in arrivals),
                    air_ms=net.rf_metrics.regulatory_airtime_ms - before)


def received(net, node, expected):
    return any(event == 'APP_RX' and fields[3] == expected.hex()
               for event, fields in net.nodes[node].events)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--sf-sweep', action='store_true',
                        help='Compare SF5 through SF12 at 30 percent with queued ACKs')
    opts = parser.parse_args()
    tasks = [(opts.binary, kind, duty, queue, hops, loss, seed, sf)
             for kind, duty, queue, hops in product(
                 ['echo', 'stream'], [30] if opts.sf_sweep else [10, 20, 30, 50, 100],
                 [True] if opts.sf_sweep else [False, True], [1, 2])
             for sf in (range(5, 13) if opts.sf_sweep else [8])
             for loss in ([0, .05] if hops == 2 and kind == 'echo' else [0])
             for seed in range(101, 151 if kind == 'echo' else 111)]
    with ProcessPoolExecutor(opts.workers) as pool:
        for record in pool.map(trial, tasks):
            print(json.dumps(record), flush=True)
