"""Reproduce a sequence of live topology changes with both routing encodings."""
import argparse
import concurrent.futures
import json

from join import JoinNetwork, attach, edges, warm
from benchmark_readiness import audit_routes


def cycle(net, size):
    # Also inspect cached chains to destinations on the far side of a cut.
    tables = {i: net.routes(i) for i in range(1, size + 1)}
    for dest in tables:
        for start in tables:
            path = []
            node = start
            while node != dest and dest in tables[node]:
                if node in path:
                    return [dest, path + [node]]
                path.append(node)
                node = tables[node][dest][0]
    return None


def trial(job):
    binary, n, seed, delta, long_move = job
    new = n + 1
    result = dict(n=n, seed=seed, delta=delta, phases={})
    with JoinNetwork(seed=seed, sf=8, binary=binary, tick_ms=25,
                     radio_contention=True, sense=True) as net:
        ok, state = warm(net, n, "tree", True, False)
        result.update(warm=ok, audit=state, warm_s=net.now / 1000)
        if not ok:
            return result
        links = edges(n, "tree")
        if delta:
            for node in net.nodes.values():
                node.command("ENABLE_ROUTE_DELTAS")

        def observe(name, seconds, probe=False):
            start = net.now
            frames = net.frames_by_type.copy()
            tx = sum(net.airtime_by_type.values())
            phase = result["phases"][name] = {}
            correct_since = None
            for t in range(1, seconds + 1):
                net.run(start + 1000 * t)
                audit = audit_routes(net, new, links)
                loop = cycle(net, new)
                if loop:
                    phase.setdefault("cycle", [t, loop])
                if not audit["correct"]:
                    correct_since = None
                elif correct_since is None:
                    correct_since = t
            phase.update(final=audit, correct_from_s=correct_since,
                         tx_ms=round(sum(net.airtime_by_type.values()) - tx),
                         frames=dict(net.frames_by_type - frames))
            if probe:
                payload = bytes([seed]) * 8 + name.encode()
                before = len(net.app_acks(new))
                pid = net.send(new, 6, payload, timeout_ms=60000, e2e_ack=True)
                net.run(net.now + 90000)
                phase["rx"] = any(
                    kind == "APP_RX" and int(fields[0]) == new and
                    int(fields[2]) == pid and bytes.fromhex(fields[3]) == payload
                    for kind, fields in net.nodes[6].events)
                phase["ack"] = any(ok for ok, _ in net.app_acks(new)[before:])
                assert not phase["ack"] or phase["rx"]

        def link(a, b, up):
            net.set_link(a, b, up)
            if up:
                links.append((a, b))
            else:
                links.remove((a, b))

        net.add_node(new, k_limit=20)
        attach(net, new, 1)
        links.append((new, 1))
        observe("join", 180, True)
        link(new, 1, False)
        observe("leave", 240)
        link(new, 1, True)
        observe("return", 180, True)
        link(new, 1, False)
        attach(net, new, 4)
        links.append((new, 4))
        if long_move:
            # Leave the network undisturbed through the 5-minute deadline.
            observe("move", 300)
            if not result["phases"]["move"]["final"]["correct"]:
                result["missing"] = [
                    [i, j] for i in range(1, new + 1)
                    for j in range(1, new + 1) if i != j and j not in net.routes(i)
                ]
            observe("extra", 600, True)
            return result
        observe("move", 300, True)
        link(3, 1, False)
        observe("split", 240)
        link(3, 1, True)
        observe("heal", 240, True)
        net.set_node_up(2, False)
        net.run(net.now + 5000)
        net.set_node_up(2, True)
        if delta:
            net.nodes[2].command("ENABLE_ROUTE_DELTAS")
        observe("reboot", 240, True)
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--binary", default="simulator/cpp/build-audit/dtprotocol_host_node")
    p.add_argument("--sizes", nargs="+", type=int, default=[8, 16])
    p.add_argument("--seeds", nargs="+", type=int, default=[91, 92, 93, 94, 95])
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--long-move", action="store_true")
    args = p.parse_args()
    if min(args.sizes) < 6 or min(args.seeds) < 0 or max(args.seeds) > 255:
        p.error("use trees of at least 6 nodes and seeds in 0..255")
    jobs = [(args.binary, n, seed, delta, args.long_move) for seed in args.seeds
            for n in args.sizes for delta in (False, True)]
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        for f in concurrent.futures.as_completed([pool.submit(trial, j) for j in jobs]):
            print(json.dumps(f.result()), flush=True)
