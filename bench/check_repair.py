"""Recompute the repair comparison using one serial clock per capture."""

import csv
from pathlib import Path
from statistics import median

from analyze import read

folder = Path(__file__).parent / "repair"


def load(name):
    rows = [s.split() for s in (folder / name).read_text().splitlines()]
    assert {r[1] for r in rows if r[2] == "STOP"} == set("146")
    return rows


def sample(rows, ident):
    # The baseline also contains a rejected concurrent send. Only match the
    # last command before the specific nonzero admission.
    index = next(i for i, x in enumerate(rows) if x[1:4] == ["1", "QUEUED", str(ident)])
    start = next(x for x in reversed(rows[:index]) if x[1:6] == ["1", ">", "send", "6", "1"])
    assert len(bytes.fromhex(start[6])) == 512
    stop = next(i for i in range(index + 1, len(rows)) if rows[i][1:3] == ["1", "ACK"])
    window = rows[index:stop]
    copies = [x for x in window if x[1:4] == ["6", "DATA", "1"]]
    success = int(rows[stop][3])
    assert len(copies) == success
    if copies:
        assert copies[0][4] == start[6]
    # TX is timestamped by the serial reader. Near starts indicate risk,
    # not proof of an undecodable packet.
    source = [float(x[0]) for x in window if x[1:3] == ["1", "TX"]]
    relay = [float(x[0]) for x in window if x[1:4] == ["4", "TX", "6"]
             and x[4] in ("255", "77")]
    close = sum(abs(a - b) <= 0.005 for a in source for b in relay)
    return (round(float(rows[stop][0]) - float(start[0]), 4), success, close, len(relay))


old = read("four.txt")
cut = load("cut.txt")
line = load("line.txt")
for label, rows, ids in (
    ("old direct", old, [24, 25, 26]),
    ("new direct", cut, [1, 2, 3]),
    ("old line", old, [2, 29, 30]),
    ("new line", line, [1, 2, 3]),
    ("second line run", load("stream.txt"), [1, 2, 3]),
    ("restored", line, [18]),
):
    results = [sample(rows, i) for i in ids]
    assert all(x[1] for x in results)
    times = [r[0] for r in results]
    print(label, times, round(512 / median(times), 2), "B/s",
          sum(r[2] for r in results), "near starts per", sum(r[3] for r in results), "relay frames")
print("blocked before/after", sample(old, 27), sample(cut, 4))
for name in ("before", "after"):
    with (folder / (name + ".csv")).open() as stream:
        samples = list(csv.DictReader(stream))
    assert len(samples) == 38
    for size in ("48", "512"):
        times = [int(x["success_ms"]) for x in samples if x["bytes"] == size and x["success_ms"]]
        print(name, size, len(times), "of 19, median ms", median(times) if times else None)

for file in ("burst-original", "burst-new"):
    with (folder / (file + ".csv")).open() as stream:
        samples = list(csv.DictReader(stream))
    assert len(samples) == 26
    for hops in ("1", "2"):
        group = [r for r in samples if r["hops"] == hops]
        times = [int(x["complete_ms"]) for x in group if x["complete_ms"]]
        print(file, hops, "hops", sum(int(x["received"]) for x in group),
              "of 52, median complete ms", median(times))

paced = load("paced.txt")
print("last direct", sample(paced, 32))
for recording in (paced, load("repeat.txt")):
    frames = [bytes.fromhex(r[4]) for r in recording if r[2] == "DATA" and r[4].startswith("4500")]
    assert frames and all(len(p) == int.from_bytes(p[2:4], "big") for p in frames)
    assert any(len(p) == 84 for p in frames)
    assert any(len(p) == 212 for p in frames)
    print("verified IPv4 lengths", len(frames))
for file in ("tcp5-opt1", "tcp5-control", "tcp5-opt2", "tcp6"):
    lines = (folder / (file + ".txt")).read_text().splitlines()
    assert lines[-1] == "PASS"
    assert any(x.startswith("SERVER verified 160 ") for x in lines)
    print(file, next(x for x in lines if x.startswith("CLIENT verified 160 ")))
