"""Measure one new node joining a warm network using production DTPK and LCMM."""
import argparse
import collections
import concurrent.futures
import itertools
import json
import random

from benchmark_readiness import ObservedNetwork, audit_routes


class JoinNetwork(ObservedNetwork):
    """Fixed links, strong enough for carrier detection on every physical edge."""

    def _begin_rf_tx(self, sender, tx, start, end, ready, epoch):
        if self.node_up.get(sender) and self.node_epoch[sender] == epoch:
            if self.sense:
                for peer in self.neighbors(sender):
                    # Match the runner clock truncation. Rounding up blocks
                    # the immediate ACK of the frame that just ended.
                    local_end = int(end - self.boot_time_ms[peer])
                    self.nodes[peer].command(f"CARRIER_UNTIL {local_end}")
            self.transmissions.append((start, end, sender))
        super()._begin_rf_tx(sender, tx, start, end, ready, epoch)

    def __init__(self, *args, sense=True, **kwargs):
        self.transmissions = []
        self.sense = sense
        super().__init__(*args, **kwargs)
        self.capture_margin_db = 5
        self.capture_window_ms = 2


def edges(n, kind):
    if kind == "dense":
        return list(itertools.combinations(range(1, n + 1), 2))
    return [(i, i // 2) for i in range(2, n + 1)]


def attach(net, a, b):
    net.add_link(a, b, latency_ms=0)
    for i, j in ((a, b), (b, a)):
        net.rx_dbm[i, j] = -55 - random.Random(net.seed * 100000 + i * 100 + j).randrange(14)


def warm(net, n, kind, quiet, bootstrap, links=None, endpoints=(), roaming=0):
    links = edges(n, kind) if links is None else links
    for i in range(1, n + 1):
        net.add_node(i, k_limit=20)
        if roaming:
            net.nodes[i].command(f"ROAMING {roaming}")
    for i in endpoints:
        net.nodes[i].command("MOBILE_ENDPOINT 1")
    for a, b in links:
        attach(net, a, b)
    if bootstrap:
        # Diagnostic only. Establish ordinary routes under ideal conditions,
        # then require another minute with interference before admitting a join.
        tick, sense = net.tick_ms, net.sense
        net.radio_contention = net.sense = False
        net.tick_ms = 100
        for sec in range(60, 601, 20):
            net.run(sec * 1000)
            if audit_routes(net, n, links)["correct"]:
                break
        net.tick_ms, net.sense = tick, sense
        net.radio_contention = True
    offset = net.now
    previous = False
    history = []
    for sec in range(60, 361, 10):
        net.run(offset + sec * 1000)
        state = audit_routes(net, n, links)
        history.append(sum(net.frames_by_type.values()) - net.frames_by_type["HELLO"])
        settled = len(history) >= 3 and history[-1] == history[-3]
        if state["correct"] and previous and (not quiet or settled):
            return True, state
        previous = state["correct"]
    return False, state


def measure(job):
    n, kind, seed, scenario, tick, sense, binary, quiet, bootstrap, duration, delta, *extra = job
    batch = extra[0] if extra else False
    roaming = extra[1] if len(extra) > 1 else 0
    from_boot = extra[2] if len(extra) > 2 else False
    row = dict(n=n, kind=kind, seed=seed, scenario=scenario, tick=tick, sense=sense, quiet=quiet, bootstrap=bootstrap, duration=duration, delta=delta)
    with JoinNetwork(seed=seed, sf=8, binary=binary, tick_ms=tick,
                     radio_contention=True, sense=sense) as net:
        if from_boot:
            row.update(from_boot=True, roaming=roaming)
        ok, state = warm(net, n, kind, quiet, bootstrap, roaming=roaming if from_boot else 0)
        row.update(warm=ok, audit=state, warm_s=net.now / 1000)
        if not ok or scenario == "warm":
            return row
        start = net.now
        new = n + 1
        joining = scenario not in ("control", "idle")
        traffic = scenario in ("control", "active", "early", "silent", "local", "delay")
        active = scenario in ("active", "edge", "alone", "local", "delay")
        dest = 1 if scenario in ("edge", "local") else 2
        earliest = 15000 if scenario == "delay" else 0
        if joining:
            net.add_node(new, k_limit=20)
            peers = range(1, new) if kind == "dense" else [n if scenario == "edge" else 1]
            for i in peers:
                attach(net, new, i)
            # If a peer is already on air, the newcomer can sense its tail.
            if sense:
                for a, b, i in net.transmissions:
                    if b > start and i in peers:
                        net.nodes[new].command(f"CARRIER_UNTIL {int(b - start)}")
        if batch:
            row["batch"] = True
            for node in net.nodes.values():
                node.command("ENABLE_ROUTE_DELTAS 1 3")
        elif delta:
            # A node with only direct routes cannot save bytes on their
            # announcement. Keep its original 7-byte repair requests too.
            row["enabled"] = [
                i for i in range(1, n + 1)
                if any(hops > 1 for _, hops in net.routes(i).values())
            ]
            for i in row["enabled"]:
                net.nodes[i].command("ENABLE_ROUTE_DELTAS")
        if roaming:
            row["roaming"] = roaming
            for node in net.nodes.values():
                node.command(f"ROAMING {roaming}")
        before_frames = net.frames_by_type.copy()
        before_air = net.airtime_by_type.copy()
        collisions = net.medium_metrics.collision_drops
        pending = {}
        issued_data = {}
        late = 0
        events = []
        observed = 0
        first = {}
        background = []
        next_data = random.Random(seed).randrange(20) * 500
        sample = random.Random(seed).randbytes(48)
        if scenario == "early":
            # A single press at insertion, no polling or application retry.
            pid = net.send(new, dest, sample, timeout_ms=90000, e2e_ack=True)
            if pid:
                first["sent"] = 0
                pending[new] = (0, pid, sample)
                issued_data[new, pid] = sample
        while net.now < start + duration * 1000:
            ms = int(net.now - start)
            if joining:
                routes = net.routes(new)
                if routes:
                    first.setdefault("any", ms)
                if len(routes) == n:
                    first.setdefault("all_out", ms)
                if dest in routes:
                    first.setdefault("target", ms)
                    first.setdefault("hops", routes[dest][1])
                    if active and ms >= earliest and "sent" not in first:
                        pid = net.send(new, dest, sample, timeout_ms=90000, e2e_ack=True)
                        if pid:
                            first["sent"] = ms
                            pending[new] = (ms, pid, sample)
                            issued_data[new, pid] = sample
                if ms % 2000 == 0 and "all_in" not in first:
                    if all(new in net.routes(i) for i in range(1, new)):
                        first["all_in"] = ms
            if traffic and ms >= next_data:
                next_data += 10000
                if 3 not in pending:
                    data = random.Random(ms + 100000 * seed).randbytes(48)
                    pid = net.send(3, 2, data, timeout_ms=60000, e2e_ack=True)
                    if pid:
                        pending[3] = (ms, pid, data)
                        issued_data[3, pid] = data
            net.run(net.now + 500)
            for t, node, event, fields in net.application_events[observed:]:
                elapsed = round(t - start)
                if event == "APP_RX":
                    source, target, pid = map(int, fields[:3])
                    assert target == node == (dest if source == new else 2)
                    assert issued_data[source, pid] == bytes.fromhex(fields[3])
                    if source not in pending or pending[source][1] != pid:
                        late += 1
                    assert (source, pid) not in events
                    events.append((source, pid))
                    if source == new:
                        first["rx"] = elapsed
                elif node in pending:
                    issued, pid, _ = pending.pop(node)
                    if fields[0]:
                        assert (node, pid) in events
                        if node == new:
                            first["ack"] = elapsed
                        else:
                            background.append([issued, elapsed])
            observed = len(net.application_events)
        links = edges(n, kind)
        if joining:
            links.extend((new, i) for i in peers)
        row["final"] = audit_routes(net, n + int(joining), links)
        row.update(first=first, bg=background, late=late,
                   issued=sum(k[0] == 3 for k in issued_data),
                   frames=dict(net.frames_by_type - before_frames),
                   airtime={k: round(v, 1) for k, v in (net.airtime_by_type - before_air).items()},
                   drops=net.medium_metrics.collision_drops - collisions)
        for seconds in range(60, duration + 1, 60):
            stop = start + seconds * 1000
            tx = collections.Counter()
            for a, b, i in net.transmissions:
                if a < stop and b > start:
                    tx[i] += min(b, stop) - max(a, start)
            row[str(seconds)] = dict(total=round(sum(tx.values())), new=round(tx[new]),
                                     root=round(tx[1]), busiest=round(max(tx.values())))
        return row


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--binary", default="simulator/cpp/build-audit/dtprotocol_host_node")
    p.add_argument("--sizes", nargs="+", type=int, default=[4, 8, 16, 32])
    p.add_argument("--kinds", nargs="+", choices=("tree", "dense"), default=["tree", "dense"])
    p.add_argument(
        "--scenarios", nargs="+",
        choices=("warm", "idle", "early", "passive", "control", "silent", "active",
                 "local", "edge", "alone", "delay"),
        default=["control", "active", "idle", "passive"],
    )
    p.add_argument("--seeds", nargs="+", type=int, default=[91, 92, 93, 94, 95])
    p.add_argument("--tick", type=int, default=25)
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--no-sense", action="store_true")
    p.add_argument("--quiet", action="store_true")
    updates = p.add_mutually_exclusive_group()
    updates.add_argument("--batch", action="store_true")
    updates.add_argument("--delta", action="store_true", help="enable experimental updates after warm-up")
    p.add_argument("--bootstrap", action="store_true")
    p.add_argument("--duration", type=int, choices=(180, 600), default=180)
    p.add_argument("--from-boot", action="store_true", help="enable roaming while the initial routes form")
    p.add_argument("--roaming", type=int, default=0)
    args = p.parse_args()
    if min(args.sizes) < 3 or max(args.sizes) > 65534:
        p.error("Need 3 to 65534 existing nodes")
    if args.tick <= 0 or 500 % args.tick:
        p.error("Tick must divide the 500 ms polling interval")
    jobs = [(n, k, seed, scenario, args.tick, not args.no_sense, args.binary, args.quiet, args.bootstrap, args.duration, args.delta, args.batch, args.roaming, args.from_boot)
            for n, k, seed, scenario in itertools.product(args.sizes, args.kinds, args.seeds, args.scenarios)]
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        for future in concurrent.futures.as_completed([pool.submit(measure, job) for job in jobs]):
            print(json.dumps(future.result()), flush=True)
