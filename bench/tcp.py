"""unshare -Ur python tcp.py LOG SOURCE DEST N. Two isolated Linux network stacks."""

import fcntl
import hashlib
import os
import random
import select
import socket
import struct
import subprocess
import sys
import time

path, src, dst, count = sys.argv[1:]
# Optional for the isolated bench. Keep default runs fully transparent.
syn_gap = float(os.environ.get("DTP_SYN_GAP", "0"))
last_syn = {}
client_port = None
payload = random.Random(479).randbytes(int(count))
digest = hashlib.sha256(payload).digest()


def endpoint(side, pipe):
    os.unshare(os.CLONE_NEWNET)
    fd = os.open("/dev/net/tun", os.O_RDWR)
    fcntl.ioctl(fd, 0x400454CA, struct.pack("16sH", b"dtp0", 0x1001))
    me = "10.99.0." + str(side + 1)
    peer = "10.99.0." + str(2 - side)
    for args in (
        "link set dtp0 mtu 212 up",
        "addr add " + me + "/32 dev dtp0",
        "route add " + peer + "/32 dev dtp0 initcwnd 1 rto_min 4000ms",
    ):
        subprocess.run(["ip"] + args.split(), check=True)
    s = socket.socket()
    s.settimeout(85)
    if side:
        s.bind((me, 19444))
        s.listen(1)
    if os.fork() == 0:
        t = time.monotonic()
        while time.monotonic() - t < 95:
            for f in select.select([fd, pipe], [], [], 1)[0]:
                if f == fd:
                    pipe.send(os.read(fd, 2000))
                else:
                    os.write(fd, pipe.recv(2000))
        os._exit(0)
    if side:
        sock, _ = s.accept()
        data = sock.recv(len(payload), socket.MSG_WAITALL)
        assert data == payload
        print(
            "SERVER verified", len(data), hashlib.sha256(data).hexdigest(), flush=True
        )
        sock.sendall(hashlib.sha256(data).digest())
        sock.close()
    else:
        time.sleep(0.3)
        start = time.monotonic()
        s.connect((peer, 19444))
        opened = time.monotonic()
        s.sendall(payload)
        r = s.recv(32, socket.MSG_WAITALL)
        assert r == digest
        elapsed = time.monotonic() - start
        print(
            "CLIENT verified",
            len(payload),
            "handshake",
            opened - start,
            "total",
            elapsed,
            "B/s",
            len(payload) / elapsed,
            flush=True,
        )
        s.close()
    os._exit(0)


ports = {}
kids = []
for i, n in enumerate([src, dst]):
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    pid = os.fork()
    if not pid:
        os.setpgid(0, 0)
        endpoint(i, b)
    kids.append(pid)
    ports[n] = a


def other(n):
    return src if n == dst else dst


t = time.monotonic()
done = {}
try:
    with open(path) as log, open("commands", "a") as out:
        log.seek(0, 2)
        while time.monotonic() - t < 90:
            for s in select.select(list(ports.values()), [], [], 0.01)[0]:
                n = next(n for n, v in ports.items() if s == v)
                p = s.recv(2048)
                if p[0] != 0x45 or p[9] != 6:
                    continue
                if n == src and p[33] == 0x02 and client_port is None:
                    client_port = p[20:22]
                print(
                    "IP",
                    round(time.monotonic() - t, 3),
                    n,
                    len(p),
                    hex(p[33]),
                    flush=True,
                )
                # This harness has one TCP connection. Do not spend airtime on
                # repeated SYNs while the first is crossing the two-hop path.
                if syn_gap and p[33] in (0x02, 0x12) and len(p) == 20 + (p[32] >> 4) * 4:
                    key = (n, p[20:32], p[33])
                    now = time.monotonic()
                    if now - last_syn.get(key, -syn_gap) < syn_gap:
                        print("COALESCED SYN", n, flush=True)
                        continue
                    last_syn[key] = now
                if path == "/dev/null":
                    ports[other(n)].send(p)
                else:
                    print(n, "send", other(n), 0, p.hex(), file=out, flush=True)
            for x in log:
                z = x.split()
                if (
                    len(z) == 5
                    and z[1] in ports
                    and z[2] == "DATA"
                    and z[3] == other(z[1])
                ):
                    p = bytes.fromhex(z[4])
                    if (
                        len(p) >= 40
                        and p[0] == 69
                        and p[9] == 6
                        and p[12:15] == p[16:19] == b"\x0a\x63\0"
                    ):
                        if len(p) != int.from_bytes(p[2:4], "big"):
                            raise ValueError(f"Truncated IPv4 packet on port {z[1]} ({len(p)} bytes)")
                        # A relay may still have the previous trial queued.
                        # Do not let a new namespace reset an unrelated flow.
                        port = p[20:22] if z[3] == src else p[22:24]
                        if port != client_port:
                            print("STALE", z[1], flush=True)
                            continue
                        ports[z[1]].send(p)
            for k in kids:
                if k not in done:
                    pid, rc = os.waitpid(k, os.WNOHANG)
                    if pid:
                        done[pid] = rc
            if len(done) == 2 and not any(done.values()):
                print("PASS", flush=True)
                time.sleep(2)
                break
            if any(done.values()):
                raise RuntimeError(done)
        else:
            raise TimeoutError()
finally:
    for k in kids:
        try:
            os.killpg(k, 15)
        except ProcessLookupError:
            pass
