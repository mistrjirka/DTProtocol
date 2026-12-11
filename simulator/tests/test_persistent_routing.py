"""Durable-state contracts through the production DTPK/LCMM host process.

These tests complete fake-MAC frames immediately. They verify publication and
restart ordering, not radio throughput or physical flash timing.
"""
import pathlib
import struct
import sys
import zlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cpp_backend import CppNetwork, CppNodeProcess

pytestmark = pytest.mark.skipif(
    not CppNodeProcess.available(), reason="host C++ node not built"
)


def saved_state(node):
    blob = node.persistent_state()
    assert blob[:6] == b"DTPS\x01\x00"
    origin, count = struct.unpack_from("<HH", blob, 6)
    assert len(blob) == 14 + 5 * count
    assert zlib.crc32(blob[:-4]) == struct.unpack_from("<I", blob, len(blob) - 4)[0]
    bounds = {
        record[0]: record[1:]
        for record in struct.iter_unpack("<HHB", blob[10:-4])
    }
    return origin, bounds, blob


def drain(node, now, pending):
    emitted = []
    pending = list(pending)
    for _ in range(100):
        if not pending:
            return emitted
        tx = pending.pop(0)
        emitted.append(tx)
        pending.extend(node.phy_done(now, tx.token))
        if tx.payload[0] == 1:  # Reliable LCMM DATA.
            ack = struct.pack("<BH", 4, struct.unpack_from("<H", tx.payload, 1)[0])
            pending.extend(node.inject(now, tx.target, node.node_id, ack))
    raise AssertionError("unbounded immediate host-MAC work")


def progress(node, start, stop):
    emitted = []
    for now in range(start, stop + 1, 50):
        emitted.extend(drain(node, now, node.tick(now)))
    return emitted


def hello(sequence=7, version=1):
    return struct.pack("<BHBHI", 0, 10, 0x44, sequence, version)


def cryst(sequence, records):
    return (
        struct.pack("<BH", 0, 11)
        + struct.pack("<BHIHH", 0x40, sequence, 1, 0, 1)
        + b"".join(struct.pack("<HHB", *record) for record in records)
    )


def sequence_request(destination, requested):
    return (
        struct.pack("<BH", 0, 12)
        + struct.pack("<BHHHHBB", 0x46, 1, 3, destination, requested, 1, 255)
    )


def advertised_origins(frames):
    return [
        struct.unpack_from("<H", tx.payload, 4)[0]
        for tx in frames
        if len(tx.payload) >= 10 and tx.payload[3] in (0x40, 0x44)
    ]


def advertised_bounds(frames):
    records = []
    for tx in frames:
        if len(tx.payload) >= 14 and tx.payload[3] == 0x40:
            records.extend(struct.iter_unpack("<HHB", tx.payload[14:]))
    return records


def test_reboot_restores_advertised_bounds_without_restoring_live_routes():
    first = CppNodeProcess(2, seed=1901, origin_sequence=20)
    try:
        drain(first, 0, first.inject(0, 1, 0, hello()))
        frames = progress(first, 0, 5000)
        assert (1, 7, 1) in advertised_bounds(frames)
        origin, bounds, stored = saved_state(first)
        assert origin == 20 and bounds[1] == (7, 1)
        writes = first.state_write_count()
        # Stable advertisements must not repeatedly commit the same state.
        drain(first, 6000, first.inject(6000, 1, 0, hello()))
        progress(first, 6000, 15000)
        assert first.state_write_count() == writes
    finally:
        first.close()

    restarted = CppNodeProcess(2, seed=1902, origin_sequence=21,
                               persistent_state=stored)
    try:
        assert restarted.routes(0) == {}
        # Neighbor 3 still advertises destination 1 through old node 2. A
        # reboot with empty history would select 3 and form the 2 <-> 3 loop.
        old = cryst(30, [(1, 7, 2), (2, 20, 1)])
        drain(restarted, 0, restarted.inject(0, 3, 0, old))
        progress(restarted, 0, 1000)
        assert 1 not in restarted.routes(1000)
        assert saved_state(restarted)[1][1] == (7, 1)
    finally:
        restarted.close()


def test_failed_storage_blocks_new_advertisement_until_retry_succeeds():
    node = CppNodeProcess(2, seed=1911, origin_sequence=20)
    try:
        before = saved_state(node)[2]
        node.command("STORAGE_FAIL 1")
        frames = drain(node, 0, node.inject(0, 1, 0, hello()))
        frames += progress(node, 0, 5000)
        assert (1, 7, 1) not in advertised_bounds(frames)
        assert node.persistent_state() == before
        assert node.state_write_count() == 1

        node.command("STORAGE_FAIL 0")
        frames = progress(node, 5050, 10000)
        assert (1, 7, 1) in advertised_bounds(frames)
        assert saved_state(node)[1][1] == (7, 1)
        assert node.state_write_count() == 2
    finally:
        node.close()


def test_failed_storage_blocks_new_origin_then_recovers_without_new_request():
    node = CppNodeProcess(2, seed=1921, origin_sequence=20)
    try:
        node.command("STORAGE_FAIL 1")
        frames = drain(node, 0, node.inject(
            0, 3, 0, sequence_request(2, 22)))
        frames += progress(node, 0, 5000)
        assert 22 not in advertised_origins(frames)
        assert saved_state(node)[0] == 20

        node.command("STORAGE_FAIL 0")
        frames = progress(node, 5050, 10000)
        assert 22 in advertised_origins(frames)
        assert saved_state(node)[0] == 22
    finally:
        node.close()


def test_network_reboot_advances_last_committed_runtime_origin():
    net = CppNetwork(seed=1931)
    net.add_node(2)
    try:
        old_origin = saved_state(net.nodes[2])[0]
        requested = ((old_origin + 7) & 0xFFFF) or 1
        drain(net.nodes[2], 0, net.nodes[2].inject(
            0, 3, 0, sequence_request(2, requested)))
        progress(net.nodes[2], 0, 1000)
        assert saved_state(net.nodes[2])[0] == requested

        net.fail_node_at(2000, 2)
        net.recover_node_at(2100, 2)
        net.run_events(2200)
        assert saved_state(net.nodes[2])[0] == ((requested + 1) & 0xFFFF or 1)
    finally:
        net.close()
