"""Decode the serial log. Never infer receipt from a queue admission or ACK."""
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
import json
import sys


def parse(path):
    logs = []
    for line in Path(path).read_text().splitlines():
        fields = line.split()
        if len(fields) >= 3:
            logs.append((float(fields[0]), int(fields[1]), fields[2], fields[3:]))
    return logs


def measure(path):
    logs = parse(path)
    samples, queue, queried = {}, {}, {}
    admitted = {}
    frames, pending, last_kind = [], {}, {}
    counts, weak, stops, probes = Counter(), Counter(), [], Counter()
    rssi = defaultdict(list)
    tcp = False
    for t, node, event, data in logs:
        if event == "TCP_BEGIN":
            tcp = True
        if tcp and event not in ("STOP", "EXPIRED"):
            continue
        if event == "SAMPLE":
            label, src, dst, size = data
            assert label not in samples and int(src) not in queue
            samples[label] = dict(src=int(src), dst=int(dst), size=int(size), at=t)
            queue[int(src)] = samples[label]
        elif event == ">" and data[0] == "send":
            item = queue[node]
            assert item["dst"] == int(data[1])
            assert len(bytes.fromhex(data[3])) == item["size"] and data[3] not in queried
            queried[data[3]] = item
            admitted[node] = item
        elif event == "QUEUED":
            admitted[node]["id"] = int(data[0])
        elif event == "ACK":
            item = queue.pop(node)
            item["ack" if int(data[0]) else "fail"] = round(t-item["at"], 4)
        elif event == "DATA":
            item = queried[data[1]]
            assert (int(data[0]), node) == (item["src"], item["dst"]) and "rx" not in item
            item["rx"] = round(t-item["at"], 4)
        elif event == "KIND":
            last_kind[node] = int(data[0])
        elif event == "TX":
            kind = last_kind.pop(node)
            target, size, charged, clock = map(int, data)
            if size != 32 or kind:
                frames.append(dict(at=t, src=node, dst=target, size=size, kind=kind, tick=clock))
                pending[node] = frames[-1]
                counts[kind] += 1
        elif event == "DONE":
            frame = pending.pop(node)
            frame["end"] = t
            frame["ms"] = ((int(data[0])-frame["tick"]) % (1 << 32))/1000
        elif event == "RX":
            sender, size, power = map(int, data[:3])
            rssi[sender, node].append(power)
            for f in reversed(frames):
                if f["src"] == sender and f["size"] == size and t-f["at"] < 2:
                    if f["dst"] == node and data[-1] == "1":
                        f["decoded"] = t
                    break
        elif event == "HEARD" and data[0] != "0":
            probes[int(data[0]), node] += 1
        elif event == "STOP":
            stops.append(node)
        elif event == "EXPIRED":
            raise ValueError(f"{node} expired")
    responses = defaultdict(list)
    for i, f in enumerate(frames):
        if not f.get("decoded") or f["kind"] not in (64, 65, 66, 67, 69, 74, 75):
            continue
        reply = [a for a in frames[i+1:i+6] if a["src"] == f["dst"] and a["dst"] == f["src"]
                 and a["kind"] == 0 and a["at"]-f["decoded"] < .12]
        responses[f["dst"]].append(int(bool(reply)))
    for item in samples.values():
        assert "ack" not in item or "rx" in item
    return dict(samples=samples, stops=stops, outstanding=list(queue), frames=dict(counts),
                tx_s=round(sum(x.get("ms",0) for x in frames)/1000,3),
                unfinished=len(pending), probes={f"{a}-{b}": n for (a,b),n in probes.items()},
                rssi={f"{a}-{b}": [len(v),median(v)] for (a,b),v in rssi.items()},
                immediate_reply={k:[sum(v),len(v)] for k,v in responses.items()})


if __name__ == "__main__":
    for path in sys.argv[1:]:
        row = measure(path)
        for label, m in row.pop("samples").items():
            print(label, m.get("id"), m.get("rx"), m.get("ack"), m.get("fail"))
        print(json.dumps(row))
