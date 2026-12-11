"""Summarize paired join trials. Time and airtime in the raw logs use ms."""
import collections
import json
import statistics
import sys
from pathlib import Path


def med(values):
    data = list(values)
    return round(statistics.median(data) / 1000, 3) if data else None


def summarize(rows):
    by_seed = collections.defaultdict(dict)
    for r in rows:
        key = r["scenario"]
        group = by_seed[r["seed"]]
        assert key not in group
        group[key] = r
    for g in by_seed.values():
        assert len({(r["warm"], r["warm_s"], r["tick"], r["sense"], r.get("duration", 180),
                     r.get("bootstrap", False)) for r in g.values()}) == 1
    groups = [g for g in by_seed.values() if next(iter(g.values()))["warm"]]
    result = {"total": len(by_seed), "ready": len(groups)}
    if not groups:
        return result
    duration = next(iter(groups[0].values())).get("duration", 180)
    for scenario in ("control", "silent", "active", "local", "delay"):
        if all(scenario in g for g in groups):
            result[scenario + "_by_minute"] = [
                sum(start < t <= start + 60000 for g in groups for _, t in g[scenario]["bg"])
                for start in range(0, duration * 1000, 60000)
            ]
    for key in ("alone", "edge", "active", "silent", "passive", "delay", "local"):
        first = [g[key]["first"] for g in groups if key in g]
        if first:
            result[key] = {
                k: med(x[k] for x in first if k in x)
                for k in ("any", "target", "rx", "ack", "all_in", "all_out")
            }
            result[key].update(samples=len(first), confirmed=sum("ack" in x for x in first),
                               delivered=sum("rx" in x for x in first),
                               within30=sum(x.get("ack", 1e9) <= 30000 for x in first))
    if not all(all(k in g for k in ("control", "active", "idle", "passive")) for g in groups):
        return result
    for key in ("control", "silent", "active", "delay", "local"):
        if not all(key in g for g in groups):
            continue
        responses = [pair for g in groups for pair in g[key]["bg"]]
        result[key + "_traffic"] = dict(
            count=len(responses),
            first_min=sum(t <= 60000 for _, t in responses),
            second_min=sum(60000 < t <= 120000 for _, t in responses),
            third_min=sum(120000 < t <= 180000 for _, t in responses),
            median_latency=med(t-s for s, t in responses),
            extra_late=sum(g[key]["late"] for g in groups),
        )
    for window in ("60", "180"):
        result[window] = dict(
            added=med(g["passive"][window]["total"] - g["idle"][window]["total"] for g in groups),
            newcomer=med(g["passive"][window]["new"] for g in groups),
            root_delta=med(g["passive"][window]["root"] - g["idle"][window]["root"] for g in groups),
        )
    extra = sum(g["passive"]["180"]["total"] - g["idle"]["180"]["total"] for g in groups)
    snapshot = sum(g["passive"]["airtime"].get("CRYST", 0) -
                   g["idle"]["airtime"].get("CRYST", 0) for g in groups)
    result["snapshot_share"] = round(snapshot / extra, 4) if extra > 0 else None
    result["control_seconds_per_ack"] = round(
        sum(g["control"]["180"]["total"] - g["idle"]["180"]["total"] for g in groups)
        / result["control_traffic"]["count"] / 1000, 3) if result["control_traffic"]["count"] else None
    result["cryst_frames"] = statistics.median(
        g["passive"]["frames"].get("CRYST", 0) - g["idle"]["frames"].get("CRYST", 0)
        for g in groups)
    return result


def report(files):
    buckets = collections.defaultdict(list)
    for file in files:
        for line in Path(file).read_text().splitlines():
            r = json.loads(line)
            buckets[r["kind"], r["n"]].append(r)
    return {f"{kind}-{n}": summarize(buckets[kind, n]) for kind, n in sorted(buckets)}


if __name__ == "__main__":
    root = Path(__file__).with_name("growth")
    if sys.argv[1:]:
        data = report(sys.argv[1:])
    else:
        data = {
            "quiet": report(sorted(root.glob("q*.jsonl"))),
            "ideal_boot": report(sorted(root.glob("seeded*.jsonl")) + [root / "boundary.jsonl"]),
            "ten_minutes": report(sorted(root.glob("long*.jsonl"))),
            "tick10": report([root / "fine.jsonl"]),
            "without_carrier": report([root / "nosense.jsonl"]),
        }
    print(json.dumps(data, indent=2))
