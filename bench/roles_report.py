"""Recompute the paired workload summaries from the checked-in JSON logs."""
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median


def summarize():
    root = Path(__file__).parent
    groups = defaultdict(list)
    by_run = {}
    files = [root / "service" / (name + ".jsonl")
             for name in ("large", "static", "local", "mobile", "dual", "selective")]
    for path in files + sorted((root / "roles").glob("*.jsonl")):
        for line in path.read_text().splitlines():
            row = json.loads(line)
            assert row["warm"] and row["audit"]["correct"]
            assert [m["at"] for m in row["messages"]] == list(range(0, 1100000, 20000))
            key = (row["layout"], int(row["delta"]), int(bool(row.get("endpoints"))),
                   row.get("repair", 0))
            run = key + (row["seed"],)
            if run in by_run:
                # Replay with airtime counters must preserve the older run.
                prev = by_run[run]
                for field in ("messages", "frames", "tx_ms", "collisions"):
                    assert prev[field] == row[field], (field, run)
                if "airtime_ms" not in row:
                    continue
            by_run[run] = row
    for run, row in by_run.items():
        groups[run[:-1]].append(row)
    print("layout delta endpoint repair runs slots RX RX30 ACK ACK30 "
          "median_requests median_collision_drops mean_tx_s %airtime")
    for key, rows in sorted(groups.items()):
        messages = [m for r in rows for m in r["messages"]]
        total = sum(r["tx_ms"] for r in rows)
        air = Counter()
        for row in rows:
            if "airtime_ms" in row:
                assert abs(sum(row["airtime_ms"].values()) - row["tx_ms"]) < 1
                air.update(row["airtime_ms"])
        if air:
            assert all("airtime_ms" in r for r in rows), ("incomplete replay", key)
        counts = [sum(field in m for m in messages) if limit is None else
                  sum(m.get(field, float("inf")) <= limit for m in messages)
                  for field in ("rx", "ack") for limit in (None, 30000)]
        print(*key, len(rows), len(messages), *counts,
              median(r["frames"].get("SEQ_REQ", 0) for r in rows),
              median(r["collisions"] for r in rows), round(total / 1000 / len(rows)),
              " ".join(f"{t}={100*v/total:.1f}" for t, v in air.most_common()))


if __name__ == "__main__":
    summarize()
