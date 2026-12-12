"""Reproduce the 64-node service comparison and check comparable trials."""
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median


def main():
    root = Path(__file__).parent
    groups = defaultdict(list)
    runs = {}
    schedules = {}
    files = list((root / "batches").glob("*.jsonl"))
    files.extend(root / "roles" / (name + ".jsonl")
                 for name in ("full", "combined", "large", "repair", "airtime"))
    for path in files:
        for line in path.read_text().splitlines():
            r = json.loads(line)
            if (r.get("repair") and not r.get("batch")) or r["layout"] not in ("static", "large", "local"):
                continue
            assert r["warm"] and r["audit"]["correct"]
            assert [m["at"] for m in r["messages"]] == list(range(0, 1100000, 20000))
            identity = (r["layout"], bool(r.get("endpoints")), r["seed"])
            schedule = (r["warm_s"], [(m["src"], m["dst"], m["at"], m["physical"])
                                      for m in r["messages"]])
            assert schedules.setdefault(identity, schedule) == schedule, identity
            mode = "batch" if r.get("batch") else ("single" if r["delta"] else "full")
            sample = "check" if r["seed"] >= 94 else "initial"
            key = (sample, r["layout"], int(bool(r.get("endpoints"))), mode, r.get("repair", 0),
                   r.get("maintenance", 0), r["seed"])
            if key in runs:
                assert runs[key]["messages"] == r["messages"]
                if "airtime_ms" not in r:
                    continue
            runs[key] = r
    for key, row in runs.items():
        groups[key[:-1]].append(row)
    print("sample layout endpoint updates repair maintenance seeds slots rx rx30 ack ack30 mean_tx_s "
          "mean_full_s mean_seq_s mean_hello_s mean_batch_s")
    for key, rows in sorted(groups.items()):
        assert sorted(r["seed"] for r in rows) == ([91, 92, 93] if key[0] == "initial" else [94, 95, 96])
        msgs = [m for r in rows for m in r["messages"]]
        times = Counter()
        for r in rows:
            if "airtime_ms" in r:
                assert abs(sum(r["airtime_ms"].values()) - r["tx_ms"]) < 1
                times.update(r["airtime_ms"])
        result = []
        for field in ("rx", "ack"):
            result.extend([sum(field in m for m in msgs),
                           sum(m.get(field, 1e9) <= 30000 for m in msgs)])
        cost = sum(r["tx_ms"] for r in rows) / len(rows) / 1000
        breakdown = [round(times[t] / len(rows) / 1000) for t in
                     ("CRYST", "SEQ_REQ", "HELLO", "CRYST_BATCH")] if times else []
        print(*key, len(rows), len(msgs), *result, round(cost), *breakdown)

    # Pool the exploratory and held-out event logs only for diagnostics.
    mobile = [m for key, row in runs.items()
              if key[1:6] == ("large", 1, "batch", 0, 3) for m in row["messages"]]
    missing = Counter("no_path" if m["physical"] is None else
                      "busy" if m.get("busy") else "rejected" if not m.get("id")
                      else "other" for m in mobile if "rx" not in m)
    print("misses", dict(missing))
    print("event_s slots rx ack")
    for t in (100, 200, 300, 400, 500, 600, 700, 900):
        slots = [m for m in mobile if m["at"] == 1000 * t]
        print(t, len(slots), sum("rx" in m for m in slots), sum("ack" in m for m in slots))


def recovery():
    root = Path(__file__).parent
    groups = defaultdict(list)
    files = [root / "service" / (name + ".jsonl") for name in ("equal", "network")]
    files.extend((root / "batches/recovery").glob("*.jsonl"))
    for path in files:
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row["case"] not in ("detour", "equal"):
                continue
            mode = "batch" if row.get("batch") else ("single" if row["delta"] else "full")
            groups[row["case"], mode, row.get("repair", 0)].append(row)
    print("relay_loss mode repair warm runs rx ack median_rx_s median_ack_s median_seq settled")
    for key, rows in sorted(groups.items()):
        def first(field):
            return [min((p["at"] + p[field]) / 1000 for p in r["messages"] if field in p)
                    for r in rows if any(field in p for p in r.get("messages", []))]
        rx, ack = first("rx"), first("ack")
        print(*key, sum(r["warm"] for r in rows), len(rows), len(rx), len(ack),
              round(median(rx), 3) if rx else "-", round(median(ack), 3) if ack else "-",
              median(r.get("frames", {}).get("SEQ_REQ", 0) for r in rows),
              sum(r.get("correct_from_s") is not None and
                  r["observed_s"] - r["correct_from_s"] >= 60 for r in rows))


if __name__ == "__main__":
    main()
    recovery()
