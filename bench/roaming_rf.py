"""Run a repeatable, leased four-board trial. Serial aliases match bench/README.md."""
import argparse
import os
import random
from pathlib import Path
import select
import time

import serial

from roaming_plan import PAIR, PLAN, WEAK

clock = time.monotonic


def log(who, text):
    print(f"{clock()-start:.4f} {who} {text}", flush=True)


def write(i, msg):
    log(i, "> " + msg)
    data = (msg + "\n").encode()
    for offset in range(0, len(data), 96):
        if offset:
            time.sleep(.025)
        ports[i].write(data[offset:offset+96])


def read(duration):
    deadline = clock() + duration
    while clock() < deadline:
        for port in select.select(list(ports.values()), [], [], max(0, deadline-clock()))[0]:
            i = int(port.port[-1])
            chunk = port.read(4096)
            lines = (buffers[i] + chunk).split(b"\n")
            buffers[i] = lines.pop()
            for data in lines:
                line = data.decode("ascii", "replace").strip()
                if line.startswith(("REV ", "STATUS ", "ACK ", "PROBE ", "DATA ", "RX ", "KIND ",
                                    "READY ", "TX ", "DONE ", "STOP", "MASK ", "ROUTES", "HEARD ",
                                    "ROLE ", "QUEUED ", "EXPIRED", "BOOT ")):
                    log(i, line)
                    history[i].append(line)


def mask(edges):
    for i in sorted(active):
        allowed = sum(1 << (b if a == i else a) for a, b in edges if i in (a, b))
        write(i, f"mask {allowed}")


def wait(t):
    global nextpoll
    while clock() - start < t:
        if os.path.exists("halt"):
            raise InterruptedError("operator stop")
        if clock() >= nextpoll:
            for i in sorted(active):
                write(i, "r")
            nextpoll = clock() + 4
        read(min(.25, max(0, t-(clock()-start))))


def send(t, src, dst, label, size=48):
    wait(t)
    msg = random.Random(100000 * t + src * 100 + dst).randbytes(size)
    log(0, f"SAMPLE {label} {src} {dst} {size}")
    write(src, f"send {dst} 1 {msg.hex()}")


def begin(i, allowed, mobile=False):
    write(i, f"start {i} {allowed} {500+args.rev}")
    active.add(i)
    read(.5)
    if not any(x.startswith("READY ") for x in history[i]):
        read(3)
    assert any(x.startswith("READY ") for x in history[i]), i
    if mobile:
        write(i, "role 1")
        read(.12)
        assert "ROLE 1" in history[i], i


def bridge():
    begin(1, 64)
    begin(4, 64)
    begin(6, 18)
    for t, action, *fields in PLAN:
        wait(t)
        if action == "send":
            send(t, *fields)
        elif action == "mask":
            mask(*fields)
        elif action == "role":
            node, enabled = fields
            cursor = len(history[node])
            write(node, f"role {enabled}")
            read(.15)
            assert f"ROLE {enabled}" in history[node][cursor:]
        elif action == "weak":
            begin(2, 82, True)
            mask(WEAK)
        elif action == "stop-weak":
            write(2, "stop")
            active.remove(2)
            mask(PAIR)
        else:
            raise ValueError(action)
    wait(855)


def run():
    # Physical-link probes, one at a time, before any DTP traffic.
    for i in (1, 2, 4, 2, 6, 2):
        if i not in ports:
            continue
        write(i, f"probe {i} 32 0")
        read(1.25)
    wait(15)
    if args.bridge:
        return bridge()
    begin(1, 80)
    begin(4, 2)
    begin(6, 2, True)
    a = [(1, 4), (1, 6)]
    b = [(1, 4), (4, 6)]
    both = [(1, 4), (4, 6), (1, 6)]
    send(40, 6, 1, "direct")
    send(60, 4, 6, "two-hop")
    wait(95)
    mask(b)
    send(95, 6, 1, "instant")
    if args.duration == 157:
        return wait(157)
    send(175, 1, 6, "return-path")
    if args.duration == 235:
        return wait(235)
    send(245, 6, 1, "settled")
    wait(275)
    mask(both)
    send(275, 6, 1, "overlap")
    wait(305)
    mask(a)
    send(325, 6, 4, "after-overlap")
    wait(365)
    mask([(1, 4)])
    if args.duration == 394:
        return wait(394)
    send(410, 1, 4, "fixed-isolation")
    wait(515)
    mask(a)
    send(515, 6, 1, "rejoin")
    send(590, 1, 6, "reverse-rejoin")
    if 2 in ports:
        wait(625)
        begin(2, 82, True)
        mask(a + [(1, 2), (4, 2), (6, 2)])
        send(666, 2, 1, "weak-uplink")
        send(682, 1, 4, "fixed-with-weak")
        send(710, 6, 4, "two-hop-with-weak")
        wait(770)
        write(2, "stop")
        active.remove(2)
        mask(a)
    send(795, 6, 4, "two-hop-final")
    wait(855)


def tcp_tail():
    # Keep one owner of the UARTs. Accept only the two isolated test flows
    # from tcp.py. No incoming network connection or arbitrary serial command.
    path = Path(f"v{args.rev}/commands")
    with path.open("x+") as commands:
        log(0, "TCP_BEGIN")
        until = start + 855 + 365
        while clock() < until:
            for line in commands:
                sender, cmd, dest, confirm, data = line.split()
                assert cmd == "send" and confirm == "0"
                assert (sender, dest) in (("1", "4"), ("4", "1"), ("4", "6"), ("6", "4"))
                packet = bytes.fromhex(data)
                assert 40 <= len(packet) <= 212 and packet[0] == 69 and packet[9] == 6
                assert len(packet) == int.from_bytes(packet[2:4], "big")
                assert {packet[12:16], packet[16:20]} == {bytes([10,99,0,1]), bytes([10,99,0,2])}
                write(int(sender), f"send {dest} 0 {data}")
                read(.03)
            if path.with_name("tcp-done").exists():
                break
            wait(clock()-start+.01)
        log(0, "TCP_END")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rev", type=int)
    parser.add_argument("--three", action="store_true")
    parser.add_argument("--bridge", action="store_true")
    parser.add_argument("--tcp", action="store_true", help="allow tcp.py to use the final two-hop line")
    parser.add_argument("--duration", type=int, choices=[157, 235, 394, 855], default=855)
    args = parser.parse_args()
    if args.duration != 855 and (args.tcp or args.bridge or not args.three):
        parser.error("short runs use --three without bridge or TCP")
    if args.bridge and args.tcp:
        parser.error("--tcp uses the original schedule")
    if args.three and args.bridge:
        parser.error("--bridge requires all four boards")
    ports, buffers, history, active = {}, {}, {}, set()
    start = clock()
    nextpoll = start
    try:
        for i in ((1, 4, 6) if args.three else (1, 2, 4, 6)):
            s = serial.Serial(None, 115200, timeout=0, write_timeout=1)
            s.port = "/dev/p" + str(i)
            s.dtr = s.rts = i in (2, 6)
            s.open()
            ports[i], buffers[i], history[i] = s, b"", []
        read(2)
        for i in ports:
            write(i, "?")
        read(1)
        for i in ports:
            if f"REV {args.rev}" not in history[i]:
                write(i, "?")
                read(.4)
            assert f"REV {args.rev}" in history[i], i
            assert any(x.startswith("STATUS 0 0 0 0 ") for x in history[i]), i
        run()
        if args.tcp:
            tcp_tail()
    finally:
        for i in ports:
            write(i, "stop")
        read(1)
        for port in ports.values():
            port.close()
