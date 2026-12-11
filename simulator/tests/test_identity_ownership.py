"""Transaction ownership across independent nodes with equal local counters."""

import pathlib
import random
import struct
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cpp_backend import CppNodeProcess

pytestmark = pytest.mark.skipif(
    not CppNodeProcess.available(), reason="host C++ node not built"
)


@pytest.mark.parametrize("foreign_type", [0x47, 0x49], ids=["fragment", "query"])
def test_finishing_local_multipart_keeps_other_senders_queued_packet(foreign_type):
    node = CppNodeProcess(2, seed=221, origin_sequence=7)
    try:
        # Hold the transmitter while valid inbound packets are processed. This
        # models a carrier/duty deferral, not an impossible simultaneous TX/RX.
        node.force_next_send_result(0, wait_ms=1000)
        hello = struct.pack("<BHBHI", 0, 10, 0x44, 7, 1)
        assert node.inject(0, 3, 0, hello) == []

        rng = random.Random(221)
        payload = bytes(rng.getrandbits(8) for _ in range(300))
        local_id, txs = node.send_and_collect(0, 3, payload, timeout_ms=100000)
        assert local_id != 0 and txs == []

        # The source node (1) is independent of this relay (2). Equal boot
        # sequences and message IDs are normal and do not imply shared ownership.
        header = struct.pack("<BHHHHBB", foreign_type, local_id, 7, 1, 3, 1, 255)
        if foreign_type == 0x47:
            body = struct.pack("<HB", len(payload), 0) + payload[:230]
        else:
            body = struct.pack("<HH", len(payload), 1)
        foreign = struct.pack("<BH", 0, 11) + header + body
        assert node.inject(0, 1, 2, foreign) == []

        # Complete only the local 2 -> 3 transaction. The queued 1 -> 3 packet
        # must retain ownership and be sent after carrier deferral ends.
        ack = struct.pack("<BHBHHHHBB", 0, 12, 0x42, local_id, 7, 3, 2, 0, 255)
        assert node.inject(0, 3, 2, ack) == []
        assert [(kind, values[0]) for kind, values in node.events if kind == "APP_ACK"] == [("APP_ACK", 1)]

        emitted = []
        for now in range(1001, 5002, 250):
            pending = node.tick(now)
            for _ in range(30):
                if not pending:
                    break
                tx = pending.pop(0)
                emitted.append(tx)
                pending.extend(node.phy_done(now, tx.token))
                if tx.payload[0] == 1:
                    link_ack = struct.pack("<BH", 4, struct.unpack_from("<H", tx.payload, 1)[0])
                    pending.extend(node.inject(now, tx.target, 2, link_ack))
            else:
                raise AssertionError("unexpected unbounded immediate transmit chain")

        forwarded = [tx for tx in emitted if len(tx.payload) >= 14 and tx.payload[3] == foreign_type and struct.unpack_from("<H", tx.payload, 8)[0] == 1]
        assert len(forwarded) == 1, [(tx.target, tx.payload.hex()) for tx in emitted]
        assert forwarded[0].target == 3
    finally:
        node.close()
