"""Radio bench, including links blocked in firmware after RF reception.

Use the actual C++ stack and keep hardware timing assumptions local to this
fixture. The held-out RF experiment can be predicted before flashing.
"""
import argparse
import concurrent.futures
import json
import random

from join import JoinNetwork
from service64 import Probes
from roaming_plan import BRIDGE, PAIR, PLAN, WEAK

POWER = {(1, 4): -56, (1, 6): -59, (4, 1): -55, (4, 6): -52,
         (6, 1): -59, (6, 4): -53}
# First 394 seconds of the first new hardware run. An accepted reliable
# datagram sometimes yields no immediate link ACK. Model the symptom, not
# its cause, by making the local MAC busy for the immediate reply.
NO_REPLY = {1: 1/18, 4: 2/22, 6: 5/21}


class BenchReplay(JoinNetwork):
    def __init__(self, mode, seed, binary):
        super().__init__(binary=binary, seed=seed, sf=8, tick_ms=10,
                         radio_contention=True, sense=False, carrier_sense=(mode in ("bench", "usb")))
        self.mode = mode
        self.draw = random.Random(seed * 100003 + 47)
        self.rx_dbm.update(POWER)
        self.noise_dbm = {1: -86, 4: -105, 6: -101, 2: -116}
        if mode in ("bench", "usb"):
            # Use signal measurements during the first four-radio run.
            self.rx_dbm.update({(1, 2): -97, (4, 2): -125})
            self.inaudible.update({(2, 1), (2, 4), (2, 6), (6, 2)})
        self.suppressed = 0
        self.watch_data = []

    def _begin_rf_tx(self, sender, tx, start, end, ready, epoch):
        if self.mode in ("carrier", "measured") and sender != 2 and self.node_up.get(sender) and self.node_epoch[sender] == epoch:
            for peer in self.neighbors(sender):
                if peer != 2:
                    self.nodes[peer].command(f"CARRIER_UNTIL {int(end - self.boot_time_ms[peer])}")
        if (sender == 6 and tx.payload[3:4] == b"\x41" and not tx.is_link_ack
                and self.node_up.get(sender) and self.node_epoch[sender] == epoch):
            self.watch_data.append((round(start), tx.target))
        super()._begin_rf_tx(sender, tx, start, end, ready, epoch)

    def _firmware_deliver_after_read(self, sender, receiver, epoch, target, payload):
        if self.mode == "measured" and self.node_up.get(receiver) and self.node_epoch[receiver] == epoch:
            if payload[0] == 1 and self.draw.random() < NO_REPLY.get(receiver, 0):
                self.nodes[receiver].command(f"CARRIER_UNTIL {int(self._local_time(receiver)) + 1}")
                self.suppressed += 1
        super()._firmware_deliver_after_read(sender, receiver, epoch, target, payload)

    def masks(self, edges):
        self.rx_blocked = {(a, b) for a in self.nodes for b in self.nodes if a != b and
                           ((a, b) not in edges and (b, a) not in edges)}
        if self.mode != "legacy":
            # 2 decoded peers. No peer decoded 2. Failure is asymmetric.
            self.rx_blocked.update((2, i) for i in self.nodes if i != 2)


def trial(job):
    binary, seed, mode, options, three, duration, bridge, move, watch_floor = job
    with BenchReplay(mode, seed, binary) as net:
        net.noise_dbm[6] = watch_floor
        p = Probes(net)

        def at(t):
            # Back-to-back presses serialize on the same host console.
            p.advance(max(0, round(t * 1000 - net.now)))

        def add(t, node, edges):
            at(t)
            net.add_node(node, k_limit=20)
            net.nodes[node].command("ENABLE_ROUTE_DELTAS 1 3")
            net.nodes[node].command(f"ROAMING {options}")
            for other in net.nodes:
                if node != other:
                    net.add_link(node, other, latency_ms=0, jitter_ms=0)
            net.masks(edges)

        overhead = {}

        def sample(t, src, dst, label, size=48):
            at(t)
            if mode == "usb":
                # Console writes commands in 96-byte chunks, 25 ms apart.
                # A 48-byte payload is not ready until the second chunk.
                length = len(f"send {dst} 1 ") + 2 * size + 1
                overhead[label] = (length - 1) // 96 * 25
                p.advance(overhead[label])
            if src in p.pending:
                p.records.append(dict(src=src, dst=dst, label=label, at=t*1000, busy=True))
                return
            # Probes uses seed*100000 + sample. Match the bytes in roaming_rf.
            p.send(src, dst, label, timeout=60000, sample=(t-seed)*100000 + src*100 + dst, size=size)

        if bridge:
            add(16.6, 1, BRIDGE)
            add(20.1, 4, BRIDGE)
            add(23.6, 6, BRIDGE)
            for t, action, *fields in PLAN:
                at(t)
                if action == "send":
                    sample(t, *fields)
                elif action == "mask":
                    net.masks(*fields)
                elif action == "role":
                    node, enabled = fields
                    net.nodes[node].command(f"MOBILE_ENDPOINT {enabled}")
                elif action == "weak":
                    add(t+1.6, 2, WEAK)
                    at(t+3.5)
                    net.nodes[2].command("MOBILE_ENDPOINT 1")
                elif action == "stop-weak":
                    net.set_node_up(2, False)
                    net.masks(PAIR)
                else:
                    raise ValueError(action)
        else:
            a = [(1, 4), (1, 6)]
            b = [(1, 4), (4, 6)]
            add(16.6, 1, a)
            add(20.1, 4, a)
            add(23.6, 6, a)
            at(25.5)
            net.nodes[6].command("MOBILE_ENDPOINT 1")
            sample(40, 6, 1, "direct")
            sample(60, 4, 6, "two-hop")
            at(move)
            net.masks(b)
            sample(move, 6, 1, "instant")
            if duration >= 235:
                sample(175, 1, 6, "return-path")
            if duration >= 394:
                sample(245, 6, 1, "settled")
                at(275)
                net.masks(a + [(4, 6)])
                sample(275, 6, 1, "overlap")
                at(305)
                net.masks(a)
                sample(325, 6, 4, "after-overlap")
                at(365)
                net.masks([(1, 4)])
            if duration == 855:
                sample(410, 1, 4, "fixed-isolation")
                at(515)
                net.masks(a)
                sample(515, 6, 1, "rejoin")
                sample(590, 1, 6, "reverse-rejoin")
                if not three:
                    add(626.6, 2, a + [(1, 2), (4, 2), (6, 2)])
                    at(628.5)
                    net.nodes[2].command("MOBILE_ENDPOINT 1")
                    sample(666, 2, 1, "weak-uplink")
                    sample(682, 1, 4, "fixed-with-weak")
                    sample(710, 6, 4, "two-hop-with-weak")
                    at(770)
                    net.set_node_up(2, False)
                    net.masks(a)
                sample(795, 6, 4, "two-hop-final")
        at(duration)
        for record in p.records:
            delay = overhead.get(record["label"], 0)
            if not record.get("busy"):
                record["at"] -= delay
                for field in ("rx", "ack", "fail"):
                    if field in record:
                        record[field] += delay
        return dict(mode=mode, watch_floor=watch_floor, bridge=bridge, move=move, seed=seed, options=options, three=three, duration=duration,
                    watch_data=net.watch_data, samples=p.records, tx_s=round(sum(net.airtime_by_type.values())/1000, 3),
                    frames=dict(net.frames_by_type), suppressed=net.suppressed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--modes", nargs="+", choices=["legacy", "carrier", "measured", "bench", "usb"], default=["legacy", "carrier", "measured", "bench", "usb"])
    parser.add_argument("--seeds", nargs="+", type=int, default=list(range(41, 49)))
    parser.add_argument("--options", type=int, nargs="+", default=[0])
    parser.add_argument("--three", action="store_true")
    parser.add_argument("--duration", type=int, choices=[157, 235, 394, 855], default=855)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--bridge", action="store_true")
    parser.add_argument("--move", nargs="+", type=int, choices=range(80, 115), default=[95])
    parser.add_argument("--watch-floor", type=int, default=-101,
                        help="watch noise reading in dBm for bench or usb carrier sensing")
    args = parser.parse_args()
    if args.watch_floor != -101 and not set(args.modes) <= {"bench", "usb"}:
        parser.error("noise floor requires --modes bench and/or usb")
    if args.bridge and args.move != [95]:
        parser.error("--move applies to the original schedule")
    if args.bridge and (args.three or args.duration != 855):
        parser.error("--bridge requires a complete four-board run")
    jobs = [(args.binary, seed, mode, opt, args.three, args.duration, args.bridge, move, args.watch_floor)
            for move in args.move for seed in args.seeds for opt in args.options for mode in args.modes]
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        for row in pool.map(trial, jobs):
            print(json.dumps(row), flush=True)
