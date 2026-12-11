"""One serial owner for the bench. Append 'port command' to commands during a run."""

import os
import select
import sys
import time

import serial

ports = {}
buffers = {}
start = time.monotonic()
watch_ready = start


def log(i, line):
    print(f"{time.monotonic() - start:.4f} {i} {line}", flush=True)


def write(i, msg):
    global watch_ready
    packet = (msg + "\n").encode()
    if i == "6":
        # Native USB queues only 256 bytes. Consecutive commands could lose
        # the newline and silently merge with the next route poll.
        for offset in range(0, len(packet), 96):
            time.sleep(max(0.0, watch_ready - time.monotonic()))
            if offset == 0:
                log(i, "> " + msg)
            ports[i].write(packet[offset:offset + 96])
            watch_ready = time.monotonic() + 0.025
    else:
        log(i, "> " + msg)
        ports[i].write(packet)


for i in sys.argv[1:]:
    s = serial.Serial(None, 115200, timeout=0, write_timeout=1)
    s.port = "/dev/p" + i
    s.dtr = s.rts = i in ("2", "6")
    s.open()
    ports[i] = s
    buffers[i] = b""
f = open("commands")
f.seek(0, 2)
nextpoll = start + 3
while time.monotonic() - start < 1800 and not os.path.exists("end"):
    for x in f:
        if not x.strip():
            continue
        targets, msg = x.strip().split(" ", 1)
        for i in targets:
            if i in ports:
                write(i, msg)
    if time.monotonic() > nextpoll:
        for i in ports:
            write(i, "r" if os.path.exists("mesh") else "?")
        nextpoll = time.monotonic() + 4
    for s in select.select(list(ports.values()), [], [], 0.002)[0]:
        i = s.port[-1]
        chunk = s.read(4096)
        lines = (buffers[i] + chunk).split(b"\n")
        buffers[i] = lines.pop()
        for line in lines:
            log(i, line.decode("ascii", "replace").strip())
for i in ports:
    write(i, "stop")
