"""Summarize matched hardware and simulation logs without requiring the firmware binary."""
from collections import Counter, defaultdict
from itertools import takewhile
from statistics import median

from reality_report import compare, root
from roam_report import read, service, recovery, scale


def phase():
    groups = defaultdict(list)
    for name in ("phase", "accepted-phase"):
        for r in read(root / f"{name}.jsonl"):
            groups[r["options"]].append(r)
    for k, rows in sorted(groups.items()):
        assert len(rows) == len({(r["move"], r["seed"]) for r in rows}) == 105
        times = [r["samples"][2].get("ack", 61000) for r in rows]
        print("phase", k, "median s", median(times)/1000, "on time", sum(t <= 30000 for t in times),
              "data frames", sum(r["frames"]["DATA_SINGLE"] for r in rows))


def first_hop():
    # No other watch application message is scheduled before the downlink.
    counters = defaultdict(Counter)
    delays = defaultdict(list)
    for r in [*read(root / "handoff-trace.jsonl"), *read(root / "fallback.jsonl")]:
        start = r["move"]*1000
        hops = [dst for t,dst in r["watch_data"] if start <= t < 175000]
        count = sum(1 for _ in takewhile(lambda dst: dst == 1, hops))
        counters[r["options"]][count] += 1
        if count >= 7:
            delays[r["options"]].append(r["samples"][2].get("ack", 60000))
    for opt, hist in counters.items():
        assert sum(hist.values()) == 105
        print("consecutive TX to old relay", opt, dict(sorted(hist.items())),
              "median ACK s if >=7", median(delays[opt])/1000 if delays[opt] else None)


def joined():
    control = {(r["n"], r["seed"], r["scenario"]): r
               for r in read(root / "insert-1407.jsonl")}
    joined = list(read(root / "join-accepted.jsonl"))
    differences = Counter()
    for r in joined:
        reference = control[r["n"], r["seed"], r["scenario"]]
        for field in ("warm", "first", "bg", "final", "airtime"):
            if reference.get(field) != r.get(field):
                differences[field] += 1
    print("5503 vs 1407 inserted, rows", len(joined), "changed", dict(differences))


def convergence():
    for options in (0, 1407):
        rows = [r for path in root.glob("recovery-long*.jsonl") for r in read(path)
                if r.get("roaming", 0) == options]
        assert len(rows) == len(set(r["seed"] for r in rows)) == 9
        times = [r["correct_from_s"] for r in rows]
        print("detour", options, "stable", sum(t is not None for t in times),
              "median s", median(3600 if t is None else t for t in times))
    for path in sorted(root.glob("cold-*.jsonl")):
        groups = defaultdict(list)
        for row in read(path):
            groups[row["n"]].append(row["warm"])
        print(path.name, {k: (sum(v), len(v)) for k, v in groups.items()})


if __name__ == "__main__":
    for rev, opts, forecasts in [
        (11, 0, ["predict"]), (12, 15, ["predict"]),
        (13, 55, ["bridge", "usb"]), (14, 0, ["bridge", "usb"]),
        (15, 1407, ["final-predict"]),
    ]:
        for name in forecasts:
            compare(root / f"rf{rev}.log", root / f"{name}.jsonl", opts)
    if (root / "rf16.log").exists():
        duration = 394 if "after-overlap" in (root / "rf16.log").read_text() else 235
        compare(root / "rf16.log", root / f"short-{duration}.jsonl", 5503)
    if (root / "rf17.log").exists():
        compare(root / "rf17.log", root / "short-157.jsonl", 7551)
    phase()
    first_hop()
    joined()
    convergence()
    for name in ("recovery-final", "recovery-accepted"):
        recovery(root / f"{name}.jsonl")
    service([root / f"{name}.jsonl" for name in
             ("mobile-final", "mobile-ablation", "accepted-service", "accepted-static", "repeat", "fallback-service")])
    service([root / "peer-final.jsonl", root / "accepted-peer.jsonl"])
    scale()
