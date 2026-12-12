"""Measure application latency and recovery after one permanent node failure."""
import argparse
import concurrent.futures
import json
import random

from join import JoinNetwork, edges, warm
from benchmark_readiness import audit_routes

N = 64
# (lost node, extra bidirectional links, source, destination)
CASES = {
    "steady": (None, [], 64, 1),
    "leaf": (64, [], 33, 4),
    "cut": (16, [], 32, 8),
    "detour": (16, [(32, 33), (33, 17)], 32, 8),
    "hub": (2, [(4, 5), (5, 3)], 4, 1),
    "equal": (16, [(32, 17), (33, 17)], 32, 8),
    "hub_equal": (2, [(4, 3), (5, 3)], 4, 1),
}


def setup(net, case, delta):
    lost, extra, source, dest = CASES[case]
    links = edges(N, "tree") + extra
    ok, audit = warm(net, N, "tree", True, True, links)
    row = dict(seed=net.seed, case=case, delta=delta, warm=ok, audit=audit,
               warm_s=net.now / 1000, source=source, dest=dest, lost=lost)
    if ok:
        if delta:
            for node in net.nodes.values():
                node.command("ENABLE_ROUTE_DELTAS")
        row["before"] = path(net, source, dest)
    return row, links


def path(net, source, dest):
    chain = [source]
    while chain[-1] != dest:
        next_hop = net.routes(chain[-1]).get(dest)
        if not next_hop or next_hop[0] in chain:
            return []
        chain.append(next_hop[0])
    return chain


class Probes:
    """One outstanding transaction per sender, with independent late RX matching."""
    def __init__(self, net):
        self.net = net
        self.start = net.now
        self.cursor = len(net.application_events)
        self.pending = {}
        self.issued = {}
        self.records = []

    def send(self, src, dst, label, timeout=90000, sample=None, size=48):
        assert src not in self.pending
        sample = len(self.records) if sample is None else sample
        payload = random.Random(self.net.seed * 100000 + sample).randbytes(size)
        entry = dict(src=src, dst=dst, label=label, at=round(self.net.now - self.start))
        self.records.append(entry)
        self.pending[src] = entry
        pid = self.net.send(src, dst, payload, timeout_ms=timeout, e2e_ack=True)
        entry["id"] = pid
        if pid:
            assert (src, pid) not in self.issued
            self.issued[src, pid] = entry, payload
        self.poll()
        return entry

    def poll(self):
        for t, node, event, fields in self.net.application_events[self.cursor:]:
            if event == "APP_RX":
                src, dst, pid = map(int, fields[:3])
                r, data = self.issued[src, pid]
                assert node == dst == r["dst"] and bytes.fromhex(fields[3]) == data
                assert "rx" not in r
                r["rx"] = round(t - self.start - r["at"])
            else:
                assert event == "APP_ACK" and node in self.pending
                r = self.pending.pop(node)
                assert not fields[0] or "rx" in r
                r["ack" if fields[0] else "fail"] = round(t - self.start - r["at"])
        self.cursor = len(self.net.application_events)

    def advance(self, ms):
        self.net.run(self.net.now + ms)
        self.poll()


def steady(net, probes, row, rounds):
    # Same source, increasing path length, shuffled within each round.
    targets = [(1, 32), (2, 16), (4, 4), (6, 1), (8, 7), (11, 63)]
    rng = random.Random(net.seed)
    for _ in range(rounds):
        rng.shuffle(targets)
        for hops, dst in targets:
            probes.advance(1000 * rng.randint(2, 5))
            chain = path(net, 64, dst)
            msg = probes.send(64, dst, hops)
            msg["path"] = chain
            while probes.pending and net.now - probes.start - msg["at"] < 125000:
                probes.advance(250)
            if probes.pending:
                row["stalled"] = True
                return
    probes.advance(15000)


def failure(net, probes, row, links, limit):
    lost, _, src, dst = CASES[row["case"]]
    if row["case"] != "leaf":
        assert lost in row["before"][1:-1]
    net.set_node_up(lost, False)
    remaining = [edge for edge in links if lost not in edge]
    stable = None
    samples = []
    row["audits"] = samples
    # After an unsuccessful callback retry the application at the next 10 s slot.
    # No amount of retry can bridge the intentionally disconnected cut.
    for sec in range(limit + 1):
        if sec:
            probes.advance(1000)
        if sec % 10 == 0:
            audit = audit_routes(net, N, remaining)
            samples.append([sec, audit])
            if not audit["correct"]:
                stable = None
            elif stable is None:
                stable = sec
            if (not probes.pending and not any("ack" in m for m in probes.records)
                    and (sec == 0 or row["case"] != "cut") and sec < limit - 90):
                probes.send(src, dst, "after")
        if "first_valid_s" not in row:
            chain = path(net, src, dst)
            if chain and lost not in chain:
                row.update(first_valid_s=sec, detour=chain)
        if stable is not None and sec - stable >= 60 and sec >= 240 and not probes.pending:
            break
    row.update(correct_from_s=stable, observed_s=sec, after=path(net, src, dst))


def trial(job):
    binary, case, seed, delta, rounds, limit = job
    with JoinNetwork(seed=seed, sf=8, binary=binary, tick_ms=25, radio_contention=True) as net:
        row, links = setup(net, case, delta)
        if not row["warm"]:
            return row
        before = net.frames_by_type.copy()
        p = Probes(net)
        if case == "steady":
            steady(net, p, row, rounds)
            row["final"] = audit_routes(net, N, links)
        else:
            failure(net, p, row, links, limit)
        row.update(messages=p.records, frames=dict(net.frames_by_type - before))
        return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default="simulator/cpp/build-audit/dtprotocol_host_node")
    parser.add_argument("--cases", nargs="+", choices=list(CASES), default=list(CASES))
    parser.add_argument("--seeds", nargs="+", type=int, default=[91, 92, 93])
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--limit", type=int, default=900)
    args = parser.parse_args()
    jobs = [(args.binary, c, seed, delta, args.rounds, args.limit)
            for seed in args.seeds for c in args.cases for delta in (False, True)]
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        for fut in concurrent.futures.as_completed([pool.submit(trial, j) for j in jobs]):
            print(json.dumps(fut.result()), flush=True)
