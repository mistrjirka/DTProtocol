"""Recompute the service summaries from the checked-in event logs."""
from collections import defaultdict
import json
from math import ceil
from pathlib import Path
from statistics import median


def rows(*files):
    for name in files:
        for line in (Path(__file__).parent / "service" / (name + ".jsonl")).read_text().splitlines():
            yield json.loads(line)


def sec(values):
    return round(median(values) / 1000, 3) if values else None


def first(row, field):
    return min((p["at"] + p[field] for p in row["messages"] if field in p), default=None)


def latency():
    runs = defaultdict(list)
    failures = defaultdict(list)
    pairs = {}
    for r in rows("network", "repeat", "equal", "hub-extra"):
        k = r["case"], r["seed"], r["delta"]
        assert k not in pairs
        pairs[k] = (r["warm"], r["warm_s"])
        if r["case"] != "steady":
            failures[r["case"], r["delta"]].append(r)
            continue
        assert r["warm"] and r["final"]["correct"] and len(r["messages"]) == 30
        for p in r["messages"]:
            assert len(p["path"]) == p["label"] + 1 and p["id"]
            runs[r["delta"], p["label"]].append(p)
    for (case, seed, delta), start in pairs.items():
        assert pairs[case, seed, not delta] == start
    print("steady: delta hops offered received confirmed median_rx_s median_ack_s p90_rx_s rx_by_10s rx_by_30s")
    for k, packets in sorted(runs.items()):
        rx = sorted(p["rx"] for p in packets if "rx" in p)
        ack = [p["ack"] for p in packets if "ack" in p]
        print(*k, len(packets), len(rx), len(ack), sec(rx), sec(ack),
              rx[ceil(.9 * len(rx)) - 1] / 1000, sum(t <= 10000 for t in rx),
              sum(t <= 30000 for t in rx))
    print("failure: case delta ready total first_rx_s first_ack_s all_correct_s seq_req_frames")
    for k, tests in sorted(failures.items()):
        warm = sorted((r for r in tests if r["warm"]), key=lambda r: r["seed"])
        def times(field):
            return [round(t / 1000, 2) if t is not None else None
                    for t in (first(r, field) for r in warm)]
        print(*k, len(warm), len(tests), times("rx"), times("ack"),
              [r["correct_from_s"] for r in warm],
              [r["frames"].get("SEQ_REQ", 0) for r in warm])


def mixed():
    groups = defaultdict(list)
    starts = {}
    for r in rows("mobile", "dual", "selective", "large", "static", "local"):
        k = r["layout"], r["seed"], r["delta"]
        assert k not in starts
        starts[k] = (r["warm"], r["warm_s"])
        assert [p["at"] for p in r["messages"]] == list(range(0, 1100000, 20000))
        groups[r["layout"], r["delta"]].append(r)
    for (layout, seed, delta), start in starts.items():
        assert starts[layout, seed, not delta] == start
    print("mixed: layout delta ready slots no_path busy rx_30s rx_any ack median_rx_s "
          "median_tx_s median_collision_drops relay_out_ack relay_out_slots")
    for k, group in sorted(groups.items()):
        packets = [p for r in group for p in r["messages"]]
        rx = [p["rx"] for p in packets if "rx" in p]
        down = [p for p in packets if 700000 <= p["at"] < 900000]
        print(*k, sum(r["warm"] for r in group), len(packets),
              sum(p["physical"] is None for p in packets),
              sum("busy" in p for p in packets), sum(t <= 30000 for t in rx),
              len(rx), sum("ack" in p for p in packets), sec(rx),
              sec([r["tx_ms"] for r in group]), median(r["collisions"] for r in group),
              sum("ack" in p for p in down), len(down))
        if k[0] in ("large", "local", "static"):
            for title, lo, hi in (("initial", 0, 100), ("roam", 100, 300),
                                  ("fade/outage", 300, 600), ("return", 600, 700),
                                  ("relay lost", 700, 900), ("relay back", 900, 1100)):
                part = [p for p in packets if lo * 1000 <= p["at"] < hi * 1000]
                print(" ", title, len(part), sum("rx" in p for p in part),
                      sum("ack" in p for p in part), sum(not p["physical"] for p in part))


def rejoin():
    index = {(r["layout"], r["seed"]): r
             for r in rows("mobile", "dual", "selective", "large") if r["delta"]}
    for name in ("held", "held-large"):
        held = []
        keys = set()
        for r in rows(name):
            key = r["layout"], r["seed"]
            baseline = index[key]
            assert key not in keys and r["warm_s"] == baseline["warm_s"]
            keys.add(key)
            immediate = baseline["messages"][30]
            assert immediate["at"] == 600000 and immediate["id"] == immediate["fail"] == 0
            held.append(r["held"] or {})
        assert keys == {k for k in index if (k[0] == "large") == (name == "held-large")}
        delivered = [m["at"] + m["rx"] - 600000 for m in held if "rx" in m]
        print(name, "slots", len(held), "submitted", sum(bool(m.get("id")) for m in held),
              "delivered", len(delivered), "confirmed", sum("ack" in m for m in held),
              "median to receipt from contact (s)", sec(delivered))
    small = [m for (layout, _), r in index.items() if layout != "large" for m in r["messages"]]
    for t in (100, 200, 300, 400, 500, 600):
        messages = [m for m in small if m["at"] == t * 1000]
        print(t, "s:", len(messages), "slots,", sum("rx" in m for m in messages),
              "delivered,", sum("ack" in m for m in messages), "confirmed")


if __name__ == "__main__":
    latency()
    mixed()
    rejoin()
