"""Paired cold-start, dense traffic and roaming checks using the real host stack."""
import argparse
import concurrent.futures
import itertools
import json
import random

from benchmark_readiness import audit_routes
from join import JoinNetwork, attach, edges


def trial(args):
    binary, scenario, mode, duty, seed, interval = args
    tree = scenario == 'tree'
    moving = scenario == 'roam'
    size = 64 if tree else 16
    links = edges(size, 'tree' if tree else 'dense')
    row = dict(scenario=scenario, mode=mode, duty=duty, seed=seed, interval=interval)
    with JoinNetwork(seed=seed, sf=8, bandwidth_hz=125000, coding_rate_denominator=7,
                     duty_cycle_percent=duty, tick_ms=50 if tree else 25,
                     radio_contention=True, binary=binary) as net:
        def add(i, mobile=False):
            net.add_node(i, mobile_hint=mobile)
            net.nodes[i].command('DEFER_LINK_ACK 0' if mode == 'stock' else 'DEFER_LINK_ACK 1')
            if interval:
                net.nodes[i].command(f'TABLE_REQUEST_INTERVAL {interval * 1000}')
            if mode == 'batch':
                net.nodes[i].command('ENABLE_ROUTE_DELTAS 1 1')
            if moving and mode == 'hold':
                net.nodes[i].command('ROAMING 35')
            if i > 4 and scenario in ('four', 'roam'):
                net.nodes[i].command('MOBILE_ENDPOINT 1')

        for i in range(1, size + 1):
            add(i)
        for a, b in links:
            attach(net, a, b)
        if tree:
            for t in (30, 60, 120, 180, 300):
                net.run(t * 1000)
                audit = audit_routes(net, size, links)
                missing = sum(audit.get(k, 0) for k in ('missing', 'broken_chains', 'loops'))
                row[str(t)] = size * (size - 1) - missing
                assert not audit.get('loops')
            row.update(air_ms=sum(net.airtime_by_type.values()),
                       collisions=net.medium_metrics.collision_drops)
            return row

        net.run(180000)
        if moving:
            add(17, True)
            attach(net, 17, 2)
        start = net.now
        air = net.rf_metrics.regulatory_airtime_ms
        drops = net.medium_metrics.collision_drops
        sent = {}
        accepted = []
        schedule = (10, 70, 130, 190) if moving else range(0, 200, 20)
        for i, t in enumerate(schedule):
            if moving and t == 130:
                net.run(start + 120000)
                net.set_link(17, 2, False)
                attach(net, 17, 3)
            net.run(start + 1000 * t)
            src = 17 if moving else 16 - i
            payload = random.Random(seed * 1000 + (t if moving else src)).randbytes(32)
            sent[payload.hex()] = (i, src, net.now)
            if net.send(src, 1, payload, 60000, True):
                accepted.append(i)
        net.run(start + (301000 if moving else 240000))
        received, confirmed = {}, {}
        for time, node, event, fields in net.application_events:
            if event == 'APP_RX':
                i, src, when = sent[fields[3]]
                assert node == 1 and int(fields[0]) == src and i not in received
                received[i] = round(time - when)
            elif not moving and event == 'APP_ACK' and fields[0]:
                # Each stationary source submits exactly once.
                confirmed[16 - node] = round(time - start - (16 - node) * 20000)
        row.update(attempts=len(schedule), accepted=accepted, received=received,
                   air_ms=net.rf_metrics.regulatory_airtime_ms - air,
                   collisions=net.medium_metrics.collision_drops - drops)
        if not moving:
            row['confirmed'] = confirmed
    return row


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True)
    parser.add_argument('--scenarios', nargs='+', choices=['tree', 'four', 'dense', 'roam'],
                        default=['tree', 'four', 'dense', 'roam'])
    parser.add_argument('--modes', nargs='+', choices=['stock', 'queue', 'batch', 'hold'],
                        default=['stock', 'queue'])
    parser.add_argument('--intervals', nargs='+', type=int, default=[0], help='Table request gaps in seconds')
    parser.add_argument('--limits', nargs='+', type=int, default=[10, 20, 30, 50, 100])
    parser.add_argument('--start', type=int, default=401)
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--workers', type=int, default=4)
    opts = parser.parse_args()
    tasks = itertools.product([opts.binary], opts.scenarios, opts.modes, opts.limits,
                              range(opts.start, opts.start + opts.runs), opts.intervals)
    with concurrent.futures.ProcessPoolExecutor(opts.workers) as pool:
        for record in pool.map(trial, tasks):
            print(json.dumps(record), flush=True)
