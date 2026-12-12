"""Fixed relays plus four mobile leaves, with an optional static control."""
import argparse
import collections
import concurrent.futures
import itertools
import json

from join import JoinNetwork, attach, edges, warm
from service64 import CASES, Probes

TREE = [(1, 2), (1, 3), (2, 5), (2, 6), (3, 7), (3, 8), (6, 4)]
ORDER = [1, 2, 5, 6, 4, 7, 8, 3]
LINE = list(zip(ORDER, ORDER[1:]))
FIXED = {
    "tree": TREE,
    "selective": TREE + [(3, 5), (3, 6)],
    "dual": TREE + [(3, 5), (3, 6), (2, 7), (2, 8)],
    "mesh": TREE + [(5, 7), (6, 8), (4, 7)],
    "ring": LINE + [(3, 1)],
    "star": [(2, i) for i in range(1, 9) if i != 2],
    "line": LINE,
    "dense": list(itertools.combinations(range(1, 9), 2)),
}


def distance(net, src, dst):
    q = collections.deque([(src, 0)])
    seen = {src}
    while q:
        i, hops = q.popleft()
        if i == dst:
            return hops
        for j in net.neighbors(i):
            if j not in seen:
                q.append((j, hops + 1))
                seen.add(j)
    return None


def enable_updates(node, row):
    if row.get("roaming"):
        node.command("ROAMING " + str(row["roaming"]))
    batch = int(row.get("batch", False))
    maintenance = row.get("maintenance", 0)
    node.command(f"ENABLE_ROUTE_DELTAS {batch} {maintenance}")


def schedule(net, row):
    probes = Probes(net)
    frames = net.frames_by_type.copy()
    before_air = net.airtime_by_type.copy()
    tx = sum(before_air.values())
    drops = net.medium_metrics.collision_drops
    # Fixed schedule. Rotate mobile access points with the seed, never the
    # workload. At every instant all layouts get the same send opportunities.
    parents = row["parents"]
    a, b, c, d = parents
    ids = {9: 64, 10: 40, 11: 52, 12: 60, 2: 16, 4: 32} if row["layout"] in ("large", "static", "local") else {}
    relay = ids.get(2, 2)
    fixed = ids.get(4, 4)
    events = {
        100: [(9, a, False), (9, b, True)],
        200: [(10, c, True)],
        230: [(10, b, False)],
        300: [(11, c, False)],
        335: [(11, c, True)],
        400: [(12, d, False)],
        600: [(12, a, True)],
    }
    if row["layout"] == "local":
        # Attach to siblings of the earlier relay, preserving depth.
        events[100][-1] = (9, 33, True)
        events[200] = [(10, 21, True)]
        events[600] = [(12, 31, True)]
    if row["layout"] == "static":
        events = {}
    # Two outage presses and one fade press are intentional. The next
    # scheduled try comes from the same user, without a store-and-forward app.
    orders = [[9, 10, 11, 12, 4], [9, 10, 11, 12, 4], [10, 11, 12, 4, 9],
              [11, 12, 4, 9, 10], [12, 4, 9, 10, 11], [12, 4, 9, 10, 11],
              [12, 4, 9, 10, 11], [4, 9, 10, 11, 12], [4, 9, 10, 11, 12],
              [4, 9, 10, 11, 12], [4, 9, 10, 11, 12]]
    queued = None
    for t in range(0, 1100, 5):
        if t:
            probes.advance(5000)
        for src, peer, up in events.get(t, []):
            src = ids.get(src, src)
            if up and net.get_link(src, peer) is None:
                attach(net, src, peer)
            else:
                net.set_link(src, peer, up)
        if t in (700, 900) and row["layout"] != "static":
            net.set_node_up(relay, t == 900)
            if t == 900 and row.get("repair"):
                net.nodes[relay].command("REPAIR_EXPERIMENT " + str(row["repair"]))
            if t == 900 and row["delta"]:
                enable_updates(net.nodes[relay], row)
        if queued and t <= 660 and 1 in net.routes(queued):
            row["held"] = probes.send(queued, 1, "held", timeout=60000, sample=30)
            queued = None
        if row.get("hold") and t >= 700:
            probes.advance(60000)
            row["held"] = row.get("held")
            return
        if t % 20:
            continue
        src = orders[t // 100][(t % 100) // 20]
        src = ids.get(src, src)
        if row.get("hold") and t == 600:
            assert src not in probes.pending and 1 not in net.routes(src)
            queued = src
            continue
        dst = 1
        if row.get("peer") and src != fixed:
            ring = [ids.get(i, i) for i in (9, 10, 11, 12)]
            dst = ring[(ring.index(src) + 1) % len(ring)]
        hops = distance(net, src, dst)
        if src in probes.pending:
            entry = dict(src=src, dst=dst, at=t * 1000, label="busy", busy=True)
            probes.records.append(entry)
        else:
            entry = probes.send(src, dst, "fixed" if src == fixed else "mobile", timeout=60000)
        entry["physical"] = hops
    probes.advance(90000)
    row.update(airtime_ms={k: round(v, 2) for k, v in (net.airtime_by_type - before_air).items()},
               messages=probes.records,
               frames=dict(net.frames_by_type - frames),
               tx_ms=round(sum(net.airtime_by_type.values()) - tx),
               collisions=net.medium_metrics.collision_drops - drops)


def trial(job):
    binary, layout, seed, delta, hold, endpoint, repair, batch, maintenance, roaming, peer = job
    parents = [5 + (i + seed - 91) % 4 for i in range(4)]
    n = 64 if layout in ("large", "static", "local") else 12
    if n == 64:
        parents = [32, 20, 26, 30]
        links = edges(n, "tree") + CASES["equal"][1]
    else:
        links = FIXED[layout] + list(zip(range(9, 13), parents))
    with JoinNetwork(seed=seed, sf=8, binary=binary, tick_ms=25, radio_contention=True) as net:
        mobile = [64, 40, 52, 60] if n == 64 else [9, 10, 11, 12]
        ok, audit = warm(net, n, "mixed", True, True, links, mobile if endpoint else ())

        row = dict(seed=seed, delta=delta, layout=layout, parents=parents,
                   warm=ok, audit=audit, warm_s=net.now / 1000)
        if peer:
            row["peer"] = True
        if roaming:
            row["roaming"] = roaming
        if maintenance:
            row["maintenance"] = maintenance
        if batch:
            row["batch"] = True
        if endpoint:
            row["endpoints"] = mobile
        # Keep slow or congested starts visible instead of selecting only successes.
        if delta:
            for i in range(1, n + 1):
                if batch or any(h > 1 for _, h in net.routes(i).values()):
                    enable_updates(net.nodes[i], row)
        if repair:
            row["repair"] = repair
            for node in net.nodes.values():
                node.command("REPAIR_EXPERIMENT " + str(repair))
        if hold:
            row["hold"] = True
        schedule(net, row)
        return row


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--binary", default="simulator/cpp/build-audit/dtprotocol_host_node")
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--seeds", nargs="+", type=int, default=[91, 92, 93, 94])
    p.add_argument("--layouts", nargs="+", choices=list(FIXED) + ["large", "static", "local"], default=list(FIXED))
    p.add_argument("--hold", action="store_true", help="defer return message up to 60 s for a route")
    p.add_argument("--endpoint", action="store_true", help="mobile stations advertise only themselves")
    p.add_argument("--repair", nargs="+", type=int, choices=range(4), default=[0])
    p.add_argument("--peer", action="store_true", help="send between the four moving stations in a ring")
    p.add_argument("--roaming", nargs="+", type=int, default=[0])
    p.add_argument("--maintenance", nargs="+", type=int, choices=range(4), default=[0])
    versions = p.add_mutually_exclusive_group()
    versions.add_argument("--delta-only", action="store_true")
    versions.add_argument("--batch", action="store_true")
    versions.add_argument("--full-only", action="store_true")
    args = p.parse_args()
    if args.peer and args.hold:
        p.error("--hold assumes a fixed target")
    if any(args.roaming) and not args.batch:
        p.error("--roaming requires --batch")
    if any(args.maintenance) and not args.batch:
        p.error("--maintenance requires --batch")
    modes = (True, False)
    if args.full_only:
        modes = (False,)
    elif args.hold or args.delta_only or args.batch:
        modes = (True,)
    jobs = [(args.binary, layout, seed, delta, args.hold, args.endpoint, repair, args.batch, maintenance, roaming, args.peer)
            for seed in args.seeds for layout in args.layouts for repair in args.repair
            for delta in modes for maintenance in args.maintenance for roaming in args.roaming]
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        for fut in concurrent.futures.as_completed([pool.submit(trial, j) for j in jobs]):
            print(json.dumps(fut.result()), flush=True)
