"""Summarize matched hardware and simulation logs without requiring the firmware binary."""
from collections import defaultdict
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
    phase()
    convergence()
    for name in ("recovery-final", "recovery-accepted"):
        recovery(root / f"{name}.jsonl")
    service([root / f"{name}.jsonl" for name in
             ("mobile-final", "mobile-ablation", "accepted-service", "accepted-static", "repeat")])
    service([root / "peer-final.jsonl", root / "accepted-peer.jsonl"])
    scale()
