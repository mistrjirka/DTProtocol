"""Reproduce the timing sweep and check discovery while a stream is active."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json

from ack_echo import trial
from benchmark_readiness import WIRE_TYPES
from timed_cpp_backend import TimedSharedCppNetwork


class MeasuredStream(TimedSharedCppNetwork):
    def start_measurement(self, start):
        self.started = start
        self.hellos = [start]
        self.times = {}

    def _begin_rf_tx(self, sender, tx, start, end, ready, epoch):
        if (hasattr(self, 'started') and sender == 6 and not tx.is_link_ack
                and len(tx.payload) >= 4 and WIRE_TYPES.get(tx.payload[3]) == 'HELLO'
                and self.node_up[sender] and self.node_epoch[sender] == epoch):
            self.hellos.append(start)
        super()._begin_rf_tx(sender, tx, start, end, ready, epoch)

    def observe(self, dt):
        """Optional topology events and route probes."""

    def results(self):
        # Include the observed part of both boundary gaps.
        times = self.hellos + [self.now]
        return dict(self.times, beacons=len(self.hellos) - 1,
                    max_gap_ms=round(max(b - a for a, b in zip(times, times[1:]))))


class RoamingPeer(MeasuredStream):
    def observe(self, dt):
        # A fourth node joins beside the busy destination, then moves
        # beside the origin. Require direct routes in both directions.
        if dt == 15000:
            self.add_node(5, mobile_hint=True)
            self.nodes[5].command('MOBILE_ENDPOINT 1')
            self.add_link(5, 6)
        if dt == 65000:
            self.set_link(5, 6, False)
            self.add_link(5, 4)
        if dt < 15000 or dt % 250:
            return
        peer, key, since = (6, 'join_ms', 15000) if dt < 65000 else (4, 'move_ms', 65000)
        if (key not in self.times and self.routes(peer).get(5) == (5, 1)
                and self.routes(5).get(peer) == (peer, 1)):
            self.times[key] = dt - since


def run(params):
    binary, profile, seed, policy = params
    cap, repeated = policy
    hops, duty, size, sf, loss, roaming = profile
    row = trial((binary, 'stream', duty, True, hops, loss, seed, sf),
                window=cap, repeated=repeated, payload_size=size,
                observer=RoamingPeer if roaming else MeasuredStream)
    return dict(row, roaming=roaming)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary', required=True)
    p.add_argument('--workers', type=int, default=6)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--sweep', action='store_true')
    modes.add_argument('--mobility', action='store_true')
    p.add_argument('--seeds', type=int, default=20)
    args = p.parse_args()
    profiles = [(h, d, 184, 8, 0, False) for h, d in product((1, 2), (30, 50, 100))]
    if args.mobility:
        start = 301
        profiles = [(2, 30, 184, 8, 0, moving) for moving in (True, False)]
        policies = [(0, False), (6000, True), (10000, True)]
    elif args.sweep:
        start = 101
        policies = [(cap, False) for cap in (0, 6000, 8000, 10000, 12000, 15000)]
    else:
        start = 201
        policies = [(0, False), (10000, False), (10000, True)]
        profiles += [(2, 30, 184, 8, 0, True), (2, 30, 32, 8, 0, False),
                     (2, 30, 184, 8, .05, False), (3, 30, 184, 8, 0, False),
                     (2, 30, 184, 7, 0, False), (2, 30, 184, 9, 0, False)]
    jobs = product([args.binary], profiles, range(start, start + args.seeds), policies)
    with ProcessPoolExecutor(args.workers) as pool:
        for record in pool.map(run, jobs):
            print(json.dumps(record), flush=True)
