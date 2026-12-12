#!/usr/bin/env python3
"""USB serial to Linux TUN for Picopod. Requires pyserial, iproute2 and CAP_NET_ADMIN."""
import argparse
import base64
import binascii
import fcntl
import os
import re
import select
import struct
import subprocess
import time
import zlib

import serial

READY = re.compile(rb"@ready 10\.77\.(\d{1,3})\.254 212")
MTU = 212


def encode(packet):
    return b"@dtp %08x " % zlib.crc32(packet) + base64.b64encode(packet) + b"\n"


def decode(line, node):
    try:
        tag, check, body = line.split(b" ")
        packet = base64.b64decode(body, validate=True)
        if (tag == b"@dtp" and len(check) == 8 and
                20 <= len(packet) <= 1500 and packet[0] == 0x45 and
                packet[12:14] == b"\x0a\x4d" and packet[14] != node and
                packet[16:20] == bytes([10, 77, node, 254]) and
                int(check, 16) == zlib.crc32(packet)):
            return packet
    except (ValueError, binascii.Error):
        pass
    return None


def start(port):
    for _ in range(12):
        port.write(b"\nusb on\n")
        until = time.monotonic() + 1
        while time.monotonic() < until:
            reply = READY.fullmatch(port.readline(4096).strip())
            if reply and 0 < int(reply[1]) < 255:
                return int(reply[1])
    raise SystemExit("No Picopod USB reply. Check port, permissions and firmware.")


def configure(fd, node):
    # Dynamic name, IFF_TUN | IFF_NO_PI. Closing the fd removes this interface.
    result = fcntl.ioctl(fd, 0x400454CA, struct.pack("16sH", b"dtp%d", 0x1001))
    dev = result.split(b"\0", 1)[0].decode("ascii")
    address = f"10.77.{node}.254"
    for args in (
        ["link", "set", dev, "mtu", str(MTU), "up"],
        ["addr", "add", address + "/32", "dev", dev],
        ["route", "add", "10.77.0.0/16", "dev", dev, "initcwnd", "1",
         "rto_min", "5000ms", "advmss", "172"],
    ):
        subprocess.run(["ip", *args], check=True)
    print(f"{dev} up at {address} via node {node}. Ctrl-C to disconnect.", flush=True)


def bridge(port, fd, node, trace):
    deadline = time.monotonic() + 5
    expires = deadline + 15
    while True:
        now = time.monotonic()
        if now > expires:
            raise SystemExit("Lost USB lease")
        if now >= deadline:
            port.write(b"usb on\n")
            deadline = now + 5
        for src in select.select([port, fd], [], [], 0.5)[0]:
            if src == fd:
                packet = os.read(fd, 1501)
                if (20 <= len(packet) <= MTU and packet[0] == 0x45 and
                        packet[12:16] == bytes([10, 77, node, 254]) and
                        packet[16:18] == b"\x0a\x4d" and packet[18] != node):
                    frame = encode(packet)
                    for i in range(0, len(frame), 96):
                        port.write(frame[i:i+96])
                        time.sleep(0.012)
            else:
                line = port.readline(4096).strip()
                ready = READY.fullmatch(line)
                if ready:
                    if int(ready[1]) != node:
                        raise SystemExit("USB node changed")
                    expires = time.monotonic() + 20
                elif line.startswith(b"@dtp "):
                    packet = decode(line, node)
                    if packet:
                        os.write(fd, packet)
                elif trace and line.startswith((b"IP tx ", b"IP rx ")):
                    print(round(time.monotonic(), 2), line.decode("ascii", "replace"), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="/dev/ttyACM0 or /dev/ttyUSB0")
    parser.add_argument("--trace", action="store_true", help="show packet metadata")
    args = parser.parse_args()
    port = serial.Serial(None, 115200, timeout=0.4, write_timeout=2, exclusive=True)
    port.port = args.port
    port.dtr = port.rts = "ttyACM" in os.path.realpath(args.port)
    port.open()
    with port, open("/dev/net/tun", "r+b", buffering=0) as tun:
        node = start(port)
        try:
            configure(tun.fileno(), node)
            if args.trace:
                port.write(b"ip trace on\n")
            bridge(port, tun.fileno(), node, args.trace)
        except KeyboardInterrupt:
            pass
        finally:
            port.write(b"\nip trace off\nusb off\n")


if __name__ == "__main__":
    main()

