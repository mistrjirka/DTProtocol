"""Measure remote route churn and service on a pair of connected radio islands."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import combinations, product
import json
import random

from benchmark_readiness import WIRE_TYPES, ROUTING_TYPES
from join import JoinNetwork, attach


class Islands(JoinNetwork):
    def __init__(self, *args, **kwargs):
        self.control = Counter()
        self.bridge = Counter()
        self.start = None
        super().__init__(*args, **kwargs)

    def _begin_rf_tx(self, sender, tx, start, end, ready, epoch):
        if (self.start is not None and start >= self.start and self.node_up.get(sender)
                and self.node_epoch.get(sender) == epoch and not tx.is_link_ack
                and len(tx.payload) >= 4):
            kind = WIRE_TYPES.get(tx.payload[3])
            if kind in ROUTING_TYPES:
                if sender in self.remote:
                    self.control[kind] += end - start
                if sender in self.gateways:
                    self.bridge[kind] += end - start
        return super()._begin_rf_tx(sender, tx, start, end, ready, epoch)


def reachable(tables, links, src, dst):
    visited = set()
    while src != dst:
        if src in visited or dst not in tables[src]:
            return False
        visited.add(src)
        hop = tables[src][dst][0]
        if tuple(sorted((src, hop))) not in links:
            return False
        src = hop
    return True


def trial(params, window=0, repeated=False):
    binary, sf, bridges, change, load, seed, batch, signal, fresh, layout, loss, beacon_cap, bursts = params
    row = dict(sf=sf, bridges=bridges, change=change, load=load, seed=seed, batch=batch, signal=signal, fresh=fresh, layout=layout, loss=loss, beacon_cap=beacon_cap, bursts=bursts)
    if window:
        row.update(window=window, repeated=repeated)
    links = set(combinations(range(1, 5), 2)) | set(combinations(range(6, 11), 2))
    old = 3 if change == 'reverse' else 2
    links.update([(1, 6), (old, 5)])
    if bridges == 2:
        links.add((4, 7))
    cut = (1, 6)
    right = (6, 7, 8, 9, 10)
    if layout != 'edges':
        cut = (1, 4)
        right = (6, 8, 9, 10)
        links = set(combinations((1, 2, 3), 2)) | set(combinations(right, 2))
        links.update([(old, 5), (1, 4)])
        if layout == 'series':
            links.update([(4, 7), (6, 7)])
        else:
            links.add((4, 6))
            if bridges == 2:
                links.update([(1, 7), (6, 7)])
            else:
                right = (6, 7, 8, 9, 10)
                links.update(combinations(right, 2))
    with Islands(seed=seed, sf=sf, bandwidth_hz=125000, coding_rate_denominator=7,
                 duty_cycle_percent=30, tick_ms=50, radio_contention=True, binary=binary) as net:
        net.remote = right
        net.gateways = (1, 4) if layout == 'edges' else ((4, 7) if bridges == 2 else (4,))
        for i in range(1, 11):
            net.add_node(i, mobile_hint=i == 5)
            if window:
                net.nodes[i].command(f'RESPONSE_WINDOW {window} {int(repeated)}')
            if beacon_cap:
                net.nodes[i].command(f'BEACON_GUARD 1700 {beacon_cap} {int(bursts)}')
            if fresh:
                net.nodes[i].command('FRESH_TIES')
            if batch:
                net.nodes[i].command('ENABLE_ROUTE_DELTAS 1 1')
        net.nodes[5].command('MOBILE_ENDPOINT 1')
        for a, b in sorted(links):
            attach(net, a, b)
        # Apply independent losses to the primary bridge only. Keep the
        # alternate bridge clean so the stress test isolates route choice.
        primary = net.get_link(*cut)
        primary.loss = primary.ack_loss = loss
        if signal == -2:
            for t in range(5, 240, 5):
                net.run(1000 * t)
                net.nodes[5].command('CHECK_ATTACHMENT')
        net.run(240000)
        net.start = net.now

        def routes():
            return {i: net.nodes[i].routes_with_sequence(net.now) for i in range(1, 11)}

        prev = routes()
        row['initial'] = [reachable(prev, links, 10, j) for j in (5, 3)]
        if change in ('equal', 'shorter', 'lost', 'reverse'):
            net.set_link(old, 5, False)
            links.remove((old, 5))
            if change != 'lost':
                new = {'equal': 3, 'shorter': 1, 'reverse': 2}[change]
                attach(net, new, 5)
                links.add((new, 5))
        elif change == 'cut':
            net.set_link(*cut, False)
            links.remove(cut)
        counts = Counter()
        sent = {}
        # 10 to 5 exercises a moving destination. 8 to 9 stays on the far
        # island. 3 to 10 crosses the bridge between two stationary nodes.
        flows = [(10, 5), (8, 9), (3, 10)]
        for t in range(0, 181, 5):
            net.run(240000 + 1000 * t)
            if signal == -2:
                net.nodes[5].command('CHECK_ATTACHMENT')
            if t == signal and change in ('equal', 'reverse', 'shorter'):
                net.nodes[5].command('SIGNAL_HANDOFF')
            tables = routes()
            for node in right:
                for dest in range(1, 11):
                    if node == dest:
                        continue
                    a, b = prev[node].get(dest), tables[node].get(dest)
                    if a == b:
                        continue
                    if dest == 5:
                        counts['mobile'] += 1
                        if not a or not b or a[0] != b[0]:
                            counts['next_hop'] += 1
                        elif a[1] != b[1]:
                            counts['metric'] += 1
                        else:
                            counts['sequence'] += 1
                    else:
                        counts['other'] += 1
            prev = tables
            for src, dst in flows:
                key = f'{src}-{dst}'
                if reachable(tables, links, src, dst):
                    counts['valid_' + key] += 1
                    row.setdefault('first_' + key, t)
                if load and t in (10, 70, 130):
                    payload = random.Random(seed * 10000 + src * 200 + t).randbytes(32)
                    ok = net.send(src, dst, payload, 60000, True)
                    sent[payload.hex()] = (key, net.now)
                    counts['accepted_' + key] += int(bool(ok))
        seen = set()
        for when, dst, kind, fields in net.application_events:
            if kind != 'APP_RX':
                continue
            key, start = sent[fields[3]]
            assert key == f'{fields[0]}-{dst}' and fields[3] not in seen
            seen.add(fields[3])
            counts['rx_' + key] += 1
            counts['timely_' + key] += int(when - start <= 30000)
        row.update(counts=counts, remote_ms=net.control, left_gateways_ms=net.bridge)
        return row


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary', required=True)
    p.add_argument('--sf', nargs='+', type=int, default=[8])
    p.add_argument('--changes', nargs='+', choices=['still','equal','shorter','lost','cut','reverse'],
                   default=['still','equal','shorter','lost','cut'])
    p.add_argument('--workers', type=int, default=6)
    p.add_argument('--seeds', type=int, default=10)
    p.add_argument('--batch', action='store_true')
    p.add_argument('--traffic-only', action='store_true')
    p.add_argument('--signal', nargs='+', type=int, default=[-1],
                   help='Known handoff time in seconds after the move, -1 to disable, -2 for automatic detection')
    p.add_argument('--fresh', action='store_true', help='Prefer the newer generation on equal-length routes')
    p.add_argument('--layout', choices=['edges', 'relay', 'series'], default='edges')
    p.add_argument('--repeated', action='store_true', help='Require a second message for a response window')
    p.add_argument('--window', type=int, default=0,
                   help='Beacon age limit in ms for the response window experiment')
    p.add_argument('--bursts', action='store_true', help='Only guard repeated application traffic')
    p.add_argument('--beacon-cap', type=int, choices=[0, 6000, 16000], default=0,
                   help='Enable the experimental 1700 ms guard from boot, with this cap in ms')
    p.add_argument('--loss', nargs='+', type=float, default=[0.0], help='Primary bridge drop probability')
    args = p.parse_args()
    if args.repeated and not args.window:
        p.error('--repeated needs --window')
    if not 0 <= args.window <= 15000 or (args.window and args.beacon_cap):
        p.error('Choose a window age limit from 0 to 15000 and use only one experiment')
    if any(not 0 <= x <= 1 for x in args.loss):
        p.error('Loss must be a probability')
    if any(t not in (-1, -2) and t not in range(0, 181, 5) for t in args.signal):
        p.error('Choose a sampling instant or -1')
    jobs = product([args.binary], args.sf, [2] if args.layout == "series" else [1, 2], args.changes,
                   [True] if args.traffic_only else [False, True],
                   range(501, 501 + args.seeds), [args.batch], args.signal, [args.fresh], [args.layout], args.loss, [args.beacon_cap], [args.bursts])
    with ProcessPoolExecutor(args.workers) as pool:
        for result in pool.map(partial(trial, window=args.window, repeated=args.repeated), jobs):
            print(json.dumps(result), flush=True)
