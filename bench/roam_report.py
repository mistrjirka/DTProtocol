"""Absolute deadlines from scheduled send. Retain all busy, failed and offline trials."""
from collections import defaultdict
from pathlib import Path
from statistics import median
import json

root = Path(__file__).parent


def read(path):
    for line in path.read_text().splitlines():
        yield json.loads(line)


def service(paths):
    groups = defaultdict(list)
    for path in paths:
        for r in read(path):
            if not r.get("batch") or r.get("maintenance") != 3:
                continue
            assert r["warm"] and r["audit"]["correct"]
            k = (r["layout"], bool(r.get("endpoints")), r.get("roaming", 0))
            groups[k].append(r)
    print("layout endpoint options n slots rx rx30 ack ack30 tx_s instant rejoin")
    for k, rows in sorted(groups.items()):
        samples = [p for r in rows for p in r["messages"]]
        counts = []
        for field in ("rx", "ack"):
            counts.extend([sum(field in p for p in samples),
                           sum(p.get(field, 1e9) <= 30000 for p in samples)])
        print(*k, len(rows), len(samples), *counts, round(sum(r["tx_ms"] for r in rows)/len(rows)/1000),
              *[sum("ack" in p for p in samples if p["at"] == t) for t in (100000, 600000)])


def scale():
    print("mode n ready/total extra_s joined confirmed median_ack_s background_ctrl/test final_correct")
    folder = root / "roaming"
    for path in sorted(folder.glob("scale*.jsonl")) + sorted(folder.glob("insert-*.jsonl")):
        groups = defaultdict(dict)
        for r in read(path):
            groups[r["n"]][r["seed"], r["scenario"]] = r
        for n, rows in sorted(groups.items()):
            costs, acks, active, background = [], [], [], []
            for seed in sorted(set(k[0] for k in rows)):
                if not all(rows.get((seed, case), {}).get("warm") for case in ("idle", "passive", "active", "control")):
                    continue
                idle, passive, test, ctrl = [rows[seed, case] for case in ("idle", "passive", "active", "control")]
                assert len({r["warm_s"] for r in (idle, passive, test, ctrl)}) == 1
                costs.append((passive["180"]["total"]-idle["180"]["total"])/1000)
                active.append(test)
                if "ack" in test["first"]:
                    acks.append(test["first"]["ack"]/1000)
                background.append((len(ctrl["bg"]), len(test["bg"])))
            print(path.stem, n, f"{sum(x['warm'] for x in rows.values())}/{len(rows)}",
                  round(median(costs), 2) if costs else "-", len(active),len(acks),
                  round(median(acks),2) if acks else "-", [sum(x) for x in zip(*background)],
                  sum(x.get('final', {}).get('correct',False) for x in rows.values()))


            early = [r for (seed, scenario),r in rows.items() if scenario=="early" and r["warm"]]
            if early:
                times = [r["first"]["ack"]/1000 for r in early if "ack" in r["first"]]
                print("  immediate submit", len(times), "/", len(early),
                      round(median(times), 2) if times else "-", "background",
                      sum(len(r["bg"]) for r in early))


def recovery(path):
    groups = defaultdict(list)
    for r in read(path):
        groups[r["case"], r.get("roaming", 0)].append(r)
    print("case options ready/total ack rx_s ack_s seq_req all_correct")
    for key, rows in sorted(groups.items()):
        ok = [r for r in rows if r["warm"]]
        def first(r, field):
            return min(((m["at"] + m[field])/1000 for m in r["messages"] if field in m), default=None)
        def times(field):
            return [t for r in ok if (t := first(r, field)) is not None]
        def middle(values):
            return round(median(values), 2) if values else "-"
        print(*key, f"{len(ok)}/{len(rows)}", len(times("ack")), middle(times("rx")), middle(times("ack")),
              middle([r["frames"].get("SEQ_REQ", 0) for r in ok]),
              sum(r["correct_from_s"] is not None for r in ok))


if __name__ == "__main__":
    for name in ("mobile-final", "peer-final", "peer-ep", "peer-relay", "validation", "pacing-service"):
        path = root / "roaming" / (name + ".jsonl")
        if path.exists():
            print(name)
            service([path])
    for name in ("recovery-final", "recovery-demand"):
        print(name)
        recovery(root / "roaming" / (name + ".jsonl"))
    scale()
