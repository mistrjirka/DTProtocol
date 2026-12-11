import hashlib
import random
import sys
import time

src, dst, n, log = sys.argv[1:5]
b = random.Random(711 + int(n)).randbytes(int(n))
with open(log) as f, open("commands", "a") as out:
    f.seek(0, 2)
    t = time.monotonic()
    received = ack = 0
    print(src, "send", dst, 1, b.hex(), file=out, flush=True)
    while time.monotonic() - t < 190:
        for x in f:
            a = x.split()
            if len(a) < 4:
                continue
            if a[1] == src and a[2] == "QUEUED" and a[3] == "0":
                raise RuntimeError("not queued")
            if a[1] == dst and a[2] == "DATA" and a[3] == src:
                assert bytes.fromhex(a[4]) == b
                received += 1
                print(
                    "verified",
                    src,
                    dst,
                    n,
                    hashlib.sha256(b).hexdigest(),
                    time.monotonic() - t,
                    flush=True,
                )
            if a[1] == src and a[2] == "ACK":
                print("ACK", a[3], time.monotonic() - t, flush=True)
                assert a[3] == "1"
                ack += 1
        if ack and received:
            break
        time.sleep(0.005)
    assert ack == received == 1
