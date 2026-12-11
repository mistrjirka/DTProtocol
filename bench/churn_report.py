"""Summarize paired churn and extended movement traces without hiding failures."""
import json
from pathlib import Path
from statistics import median


def load(name):
    rows = {}
    for line in Path(__file__).with_name(name).read_text().splitlines():
        r = json.loads(line)
        key = r["n"], r["seed"], r["delta"]
        assert key not in rows and r["warm"], key
        rows[key] = r
    return rows


def report():
    short = load("churn.jsonl")
    long = load("mobility.jsonl")
    assert short.keys() == long.keys()
    for (n, seed, delta), r in short.items():
        assert r["warm_s"] == short[n, seed, not delta]["warm_s"]
        for phase in ("join", "leave", "return", "move"):
            a = r["phases"][phase]
            b = long[n, seed, delta]["phases"][phase]
            for field in ("final", "correct_from_s", "frames", "tx_ms"):
                assert a[field] == b[field], (n, seed, delta, phase, field)

    for size in [None] + sorted({k[0] for k in short}):
        for delta in (False, True):
            keys = [k for k in short if (size is None or k[0] == size) and k[2] == delta]
            print("size", size or "all", "delta", delta, "trials", len(keys))
            for name in list(short[keys[0]]["phases"]) + ["extended"]:
                phases = []
                times = []
                for key in keys:
                    if name == "extended":
                        p = long[key]["phases"]["extra"]
                        t = p["correct_from_s"]
                        if t is not None:
                            before = long[key]["phases"]["move"]["correct_from_s"]
                            times.append(before if t == 1 and before else 300 + t)
                    else:
                        p = short[key]["phases"][name]
                        if p["correct_from_s"] is not None:
                            times.append(p["correct_from_s"])
                    phases.append(p)
                print(name, "correct", len(times), "median_s",
                      median(times) if len(times) == len(keys) else "censored",
                      "cycles", sum("cycle" in p for p in phases),
                      "ack", sum(p["ack"] for p in phases) if "ack" in phases[0] else "-")


if __name__ == "__main__":
    report()
