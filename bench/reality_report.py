"""Score simulator predictions against application events at the USB ports."""
import argparse
from pathlib import Path
from statistics import median, mean

from rf_trace import measure
from roam_report import read

root = Path(__file__).parent / "roaming"


def compare(trace, forecast, options, details=False):
    actual = measure(trace)
    assert set(actual["stops"]) == ({1, 2, 4, 6} if "weak-uplink" in actual["samples"] else {1, 4, 6})
    print("Pending at stop", actual["outstanding"], "TX without DONE", actual["unfinished"])
    obs = actual["samples"]
    rows = [r for r in read(forecast) if r["options"] == options]
    assert rows
    print(trace.name, "ACK<=60", sum(s.get("ack", 61) <= 60 for s in obs.values()), "/", len(obs),
          "completed TX s", actual["tx_s"], "frames", sum(actual["frames"].values()))
    print("mode n medianTX_s frames mean_abs_error_s ack30_Brier expected_ACK60")
    predicted = {}
    for mode in sorted({r["mode"] for r in rows}):
        group = [r for r in rows if r["mode"] == mode]
        times = {key: [] for key in obs}
        for r in group:
            assert len(r["samples"]) == len(obs)
            for s in r["samples"]:
                item = obs[s["label"]]
                assert (s["src"], s["dst"]) == (item["src"], item["dst"])
                assert abs(s["at"]/1000 - item["at"]) < .5
                times[s["label"]].append(s.get("ack", 61000)/1000)
        assert all(len(t) == len(group) for t in times.values())
        pred = predicted[mode] = {k: min(60, median(t)) for k, t in times.items()}
        error = mean(abs(pred[k]-min(60, s.get("ack", 60))) for k, s in obs.items())
        brier = mean((mean(v <= 30 for v in times[k]) - (s.get("ack", 61) <= 30))**2
                     for k, s in obs.items())
        print(mode, len(group), round(median(r["tx_s"] for r in group), 2),
              median(sum(r["frames"].values()) for r in group), round(error, 2), round(brier, 3),
              round(sum(mean(v <= 60 for v in t) for t in times.values()), 2))
    if details:
        print("sample real", *predicted)
        for k, v in obs.items():
            print(k, round(v.get("ack", 60), 2), *(round(p[k], 2) for p in predicted.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", type=int)
    parser.add_argument("options", type=int)
    parser.add_argument("forecast", nargs="?", default="predict.jsonl")
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    compare(root / f"rf{args.revision}.log", root / args.forecast, args.options, args.details)
