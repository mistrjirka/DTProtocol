"""Pair single-join runs by topology, starting conditions, scenario and seed."""
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from join_report import summarize

ROOT = Path(__file__).parent
CASES = {"idle", "passive", "control", "active"}


def read(paths):
    rows = {}
    for path in paths:
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row["scenario"] not in CASES:
                continue
            key = row["kind"], row["n"], row["seed"], row["scenario"]
            assert key not in rows, key
            rows[key] = row
    return rows


def compare():
    old = read(ROOT / "growth" / (f + ".jsonl")
               for f in ("qsmall", "q16", "q32", "seeded64", "boundary"))
    new = read(sorted((ROOT / "deltas").glob("*.jsonl")))
    assert old.keys() == new.keys()
    groups = defaultdict(list)
    for k, r in new.items():
        b = old[k]
        assert r["warm"] and r["final"]["correct"] and r["delta"]
        for field in ("warm_s", "tick", "sense", "quiet", "bootstrap"):
            assert r[field] == b[field], (k, field)
        assert r["duration"] == b.get("duration", 180) == 180
        if not r["enabled"]:
            for field in ("first", "bg", "frames", "180"):
                assert r[field] == b[field], (k, field)
        groups[k[:2]].append(k)

    for name in sorted(groups):
        keys = groups[name]
        assert len(keys) == 4 * len({k[2] for k in keys})
        print(*name, len(keys) // 4, "seeds")
        for label, rows in (("original", old), ("delta", new)):
            s = summarize([rows[k] for k in keys])
            a = s["active"]
            times = [rows[k]["180"]["total"] - rows[k[:3] + ("idle",)]["180"]["total"]
                     for k in keys if k[3] == "passive"]
            print(label, "extra TX s", [x / 1000 for x in sorted(times)],
                  "median", median(times) / 1000, "full frames", s["cryst_frames"],
                  "sent/rx/ack/all-in", a["target"], a["rx"], a["ack"], a["all_in"],
                  "confirmed", a["confirmed"], "background",
                  s["control_traffic"]["count"], "->", s["active_traffic"]["count"])


def check_startup():
    checks = ROOT / "delta_checks"
    old = read([checks / "ideal-original.jsonl"])
    new = read([checks / "ideal.jsonl"])
    assert old.keys() == new.keys()
    for k in old:
        assert old[k]["warm_s"] == new[k]["warm_s"]
        for run in (old[k], new[k]):
            assert run["bootstrap"] and run["warm"] and run["final"]["correct"]
    for n in (16, 32):
        for label, rows in (("original", old), ("delta", new)):
            times = [(rows["tree", n, seed, "passive"]["180"]["total"]
                      - rows["tree", n, seed, "idle"]["180"]["total"]) / 1000
                     for seed in (91, 92, 93)]
            print("ideal start", n, label, times, "median", median(times))
    for file in sorted(checks.glob("*128.jsonl")):
        trials = read([file])
        assert len(trials) == 4 and all(not r["warm"] for r in trials.values())
        print(file.name, "failed warm-up", next(iter(trials.values()))["audit"])


if __name__ == "__main__":
    compare()
    check_startup()
