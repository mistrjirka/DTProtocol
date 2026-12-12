from __future__ import annotations

import pathlib
import random
import struct
import sys
from typing import List

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cpp_backend import CppNetwork, CppNodeProcess

pytestmark = pytest.mark.skipif(
    not CppNodeProcess.available(),
    reason="host C++ node not built",
)

DTPK_DATA_FRAGMENT = 0x47
DTPK_FLAG_DEBUG_ECHO = 0x04


def _received_payloads(net: CppNetwork, node_id: int) -> List[bytes]:
    return [
        b"" if values[3] == "-" else bytes.fromhex(values[3])
        for kind, values in net.nodes[node_id].events
        if kind == "APP_RX"
    ]


def _run_until(net: CppNetwork, predicate, deadline_ms: float) -> bool:
    while net.now < deadline_ms:
        if predicate():
            return True
        net.run(min(deadline_ms, net.now + 25.0))
    return predicate()


def _inject_when_receiving(
    net: CppNetwork,
    receiver: int,
    sender: int,
    wire_target: int,
    frame: bytes,
    *,
    timeout_ms: float = 30_000,
) -> None:
    deadline = net.now + timeout_ms
    while net.now <= deadline:
        before = len(net.nodes[receiver].events)
        txs = net.nodes[receiver].inject(
            net.now, sender, wire_target, frame
        )
        results = [
            values
            for kind, values in net.nodes[receiver].events[before:]
            if kind == "INJECTED"
        ]
        assert results
        if results[-1][0] == "1":
            net._handle_txs(receiver, txs, net.now)
            return
        net.run(min(deadline, net.now + 25.0))
    raise AssertionError("receiver never returned to RX")



def _hello_frame(lcmm_id: int, origin_sequence: int, route_version: int) -> bytes:
    return struct.pack(
        "<BHBHI", 0, lcmm_id, 0x44, origin_sequence, route_version
    )


def _cryst_header_frame(
    lcmm_id: int,
    origin_sequence: int,
    route_version: int,
    chunk_index: int,
    chunk_count: int,
) -> bytes:
    return struct.pack(
        "<BHBHIHH",
        0,
        lcmm_id,
        0x40,
        origin_sequence,
        route_version,
        chunk_index,
        chunk_count,
    )


def _fragment_frame(
    lcmm_id: int,
    packet_id: int,
    source_sequence: int,
    original_sender: int,
    final_target: int,
    flags: int,
    total_size: int,
    fragment_index: int,
    payload: bytes,
) -> bytes:
    return (
        struct.pack("<BH", 1, lcmm_id)
        + struct.pack(
            "<BHHHHBBHB",
            DTPK_DATA_FRAGMENT,
            packet_id,
            source_sequence,
            original_sender,
            final_target,
            flags,
            255,
            total_size,
            fragment_index,
        )
        + payload
    )


def test_fragment_assembly_rejects_inconsistent_flags_but_accepts_correct_repair():
    payload = bytes((index * 61 + 7) & 0xFF for index in range(300))
    first, second = payload[:230], payload[230:]
    with CppNetwork(seed=94_001, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        sequence = net._node_origin_sequence[1]

        _inject_when_receiving(
            net,
            2,
            1,
            2,
            _fragment_frame(
                0xC101,
                0x9401,
                sequence,
                1,
                2,
                0,
                len(payload),
                0,
                first,
            ),
        )
        _inject_when_receiving(
            net,
            2,
            1,
            2,
            _fragment_frame(
                0xC102,
                0x9401,
                sequence,
                1,
                2,
                DTPK_FLAG_DEBUG_ECHO,
                len(payload),
                1,
                second,
            ),
        )
        net.run(net.now + 5_000)
        assert _received_payloads(net, 2) == []

        # A later fragment with metadata matching the transaction completes the
        # original assembly. The mismatched fragment did not poison its flags.
        _inject_when_receiving(
            net,
            2,
            1,
            2,
            _fragment_frame(
                0xC103,
                0x9401,
                sequence,
                1,
                2,
                0,
                len(payload),
                1,
                second,
            ),
        )
        assert _run_until(
            net,
            lambda: _received_payloads(net, 2) == [payload],
            net.now + 20_000,
        )


def test_deterministic_malformed_frame_corpus_does_not_crash_or_poison_recovery():
    generator = random.Random(0x94F022)
    with CppNetwork(seed=94_002, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)

        # Exercise every length around the LCMM/DTPK boundaries, plus randomized
        # type/flag/count combinations. MAC CRC is valid because hostInject()
        # constructs the MAC envelope exactly as real RadioLib receive code does.
        lengths = list(range(1, 40)) + [63, 127, 200, 230, 233, 234, 244]
        for case in range(320):
            size = lengths[case % len(lengths)] if case < len(lengths) else generator.randint(1, 244)
            frame = bytearray(generator.getrandbits(8) for _ in range(size))
            frame[0] = (0, 1, 4, 0xFF)[case % 4]
            if size >= 3:
                frame[1:3] = (case & 0xFFFF).to_bytes(2, "little")
            if size >= 4 and case % 3 == 0:
                frame[3] = 0x40 | (case % 16)
            _inject_when_receiving(net, 1, 2, 1, bytes(frame))
            net.run(net.now + 2.0)

        # Reset all protocol state after fuzzing, then prove both processes,
        # radio state machines, and ordinary delivery remain healthy.
        net.set_node_up(1, False, reason="post-fuzz-reset")
        net.set_node_up(2, False, reason="post-fuzz-reset")
        net.run(net.now + 500)
        net.set_node_up(1, True, reason="post-fuzz-reset")
        net.set_node_up(2, True, reason="post-fuzz-reset")
        net.run(net.now + 60_000)
        assert net.routes(2).get(1) == (1, 1)

        payload = b"valid-after-malformed-corpus"
        assert net.send(
            2, 1, payload, timeout_ms=60_000, e2e_ack=True
        ) != 0
        assert _run_until(
            net,
            lambda: _received_payloads(net, 1) == [payload]
            and any(result == 1 for result, _ping in net.app_acks(2)),
            net.now + 90_000,
        )


def _invalid_fragment_frame(lcmm_id: int, source_sequence: int) -> bytes:
    # totalSize=300 permits only fragment indices 0 and 1. Index 9 is impossible
    # but all fixed headers are otherwise well formed.
    return _fragment_frame(
        lcmm_id,
        0xE102,
        source_sequence,
        1,
        2,
        0,
        300,
        9,
        b"",
    )


def test_structurally_invalid_data_neither_installs_route_nor_refreshes_liveness():
    with CppNetwork(seed=94_003, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        assert net.routes(2).get(1) == (1, 1)
        sequence = net._node_origin_sequence[1]

        # Remove the physical link, then keep injecting link-valid but DTPK-
        # invalid fragments. They may receive a lower-layer link ACK, but must
        # not be accepted as routing/liveness evidence.
        net.set_link(1, 2, False)
        for index in range(7):
            _inject_when_receiving(
                net,
                2,
                1,
                2,
                _invalid_fragment_frame(0xE200 + index, sequence),
            )
            net.run(net.now + 20_000)

        assert 1 not in net.routes(2)
        assert _received_payloads(net, 2) == []

        # A later valid link and packet still recover normally.
        net.set_link(1, 2, True)
        assert _run_until(
            net,
            lambda: net.routes(2).get(1) == (1, 1),
            net.now + 60_000,
        )
        payload = b"valid-after-structural-rejection"
        assert net.send(
            1, 2, payload, timeout_ms=60_000, e2e_ack=True
        ) != 0
        assert _run_until(
            net,
            lambda: _received_payloads(net, 2) == [payload]
            and any(result == 1 for result, _ping in net.app_acks(1)),
            net.now + 90_000,
        )



def test_semantically_invalid_startup_control_does_not_keep_dead_neighbor_alive():
    with CppNetwork(seed=94_004, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        assert net.routes(2).get(1) == (1, 1)

        net.set_link(1, 2, False)
        invalid_frames = (
            lambda index: _hello_frame(0xF100 + index, 0, 7),
            lambda index: _hello_frame(0xF200 + index, 7, 0),
            lambda index: _cryst_header_frame(
                0xF300 + index, 0, 9, 0, 1
            ),
            lambda index: _cryst_header_frame(
                0xF400 + index, 9, 0, 0, 1
            ),
            lambda index: _cryst_header_frame(
                0xF500 + index, 9, 9, 1, 1
            ),
        )
        for index in range(7):
            for make_frame in invalid_frames:
                _inject_when_receiving(
                    net, 2, 1, 0, make_frame(index)
                )
            net.run(net.now + 20_000)

        assert 1 not in net.routes(2)
        assert _received_payloads(net, 2) == []

        net.set_link(1, 2, True)
        assert _run_until(
            net,
            lambda: net.routes(2).get(1) == (1, 1),
            net.now + 90_000,
        )


def _data_frame(
    lcmm_id: int,
    packet_id: int,
    source_sequence: int,
    original_sender: int,
    final_target: int,
    payload: bytes,
) -> bytes:
    return (
        struct.pack("<BH", 0, lcmm_id)
        + struct.pack(
            "<BHHHHBB",
            0x41,
            packet_id,
            source_sequence,
            original_sender,
            final_target,
            0,
            255,
        )
        + payload
    )


def _cryst_records_frame(
    lcmm_id: int,
    origin_sequence: int,
    route_version: int,
    chunk_index: int,
    chunk_count: int,
    records,
) -> bytes:
    return (
        _cryst_header_frame(
            lcmm_id,
            origin_sequence,
            route_version,
            chunk_index,
            chunk_count,
        )
        + b"".join(
            struct.pack("<HHB", destination, sequence, distance)
            for destination, sequence, distance in records
        )
    )


def test_packet_id_replay_window_handles_wrap_and_out_of_order_delivery():
    with CppNetwork(seed=94_005, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        sequence = net._node_origin_sequence[1]

        cases = (
            (0xFFFE, b"id-65534"),
            (0xFFFF, b"id-65535"),
            (1, b"id-1-after-wrap"),
            (0xFFFF, b"duplicate-65535"),
            (3, b"id-3"),
            (2, b"id-2-out-of-order"),
            (2, b"duplicate-2"),
            (0xF000, b"too-old-outside-window"),
        )
        for index, (packet_id, payload) in enumerate(cases):
            _inject_when_receiving(
                net,
                2,
                1,
                2,
                _data_frame(
                    0xA100 + index,
                    packet_id,
                    sequence,
                    1,
                    2,
                    payload,
                ),
            )

        assert _received_payloads(net, 2) == [
            b"id-65534",
            b"id-65535",
            b"id-1-after-wrap",
            b"id-3",
            b"id-2-out-of-order",
        ]

        # A newer source incarnation starts a fresh packet-ID space. A delayed
        # packet from the old incarnation remains stale after that transition.
        newer = ((sequence + 1) & 0xFFFF) or 1
        _inject_when_receiving(
            net,
            2,
            1,
            2,
            _data_frame(0xA200, 1, newer, 1, 2, b"new-boot-id-1"),
        )
        _inject_when_receiving(
            net,
            2,
            1,
            2,
            _data_frame(0xA201, 4, sequence, 1, 2, b"late-old-boot"),
        )
        assert _received_payloads(net, 2)[-1] == b"new-boot-id-1"
        assert b"late-old-boot" not in _received_payloads(net, 2)


def test_duplicate_destinations_across_cryst_chunks_are_transactionally_rejected():
    with CppNetwork(seed=94_006, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        origin = net._node_origin_sequence[1]
        version = 0x1000

        _inject_when_receiving(
            net,
            2,
            1,
            0,
            _cryst_records_frame(
                0xB100, origin, version, 0, 2, [(5, 0x2345, 1)]
            ),
        )
        _inject_when_receiving(
            net,
            2,
            1,
            0,
            _cryst_records_frame(
                0xB101, origin, version, 1, 2, [(5, 0x2346, 2)]
            ),
        )
        assert 5 not in net.routes(2)

        # A later well-formed snapshot is still accepted; rejection did not
        # poison the neighbor's assembly or committed state.
        _inject_when_receiving(
            net,
            2,
            1,
            0,
            _cryst_records_frame(
                0xB102, origin, version + 1, 0, 1, [(5, 0x2346, 1)]
            ),
        )
        assert net.routes(2).get(5) == (1, 2)


def test_invalid_cryst_records_do_not_refresh_dead_neighbor_liveness():
    with CppNetwork(seed=94_007, tick_ms=25) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        assert net.routes(2).get(1) == (1, 1)
        origin = net._node_origin_sequence[1]

        net.set_link(1, 2, False)
        invalid_records = (
            [(0, 0x3001, 1)],       # broadcast destination
            [(5, 0, 1)],            # zero destination generation
            [(5, 0x3002, 0)],       # impossible self metric
            [(1, 0x3003, 1)],       # neighbor advertising itself
            [(5, 0x3004, 255)],     # reserved infinity is invalid on the wire
        )
        for index in range(7):
            _inject_when_receiving(
                net,
                2,
                1,
                0,
                _cryst_records_frame(
                    0xC200 + index,
                    origin,
                    0x2000 + index,
                    0,
                    1,
                    invalid_records[index % len(invalid_records)],
                ),
            )
            net.run(net.now + 20_000)

        assert 1 not in net.routes(2)
        assert 0 not in net.routes(2)
        assert 5 not in net.routes(2)


@pytest.mark.parametrize("advertised_distance", [254, 255])
def test_cryst_distance_limit_preserves_usable_records(advertised_distance):
    node = CppNodeProcess(2, seed=94_254, origin_sequence=20)
    try:
        frame = (
            _cryst_header_frame(1, 7, 1, 0, 1)
            + struct.pack("<HHB", 3, 10, 1)
            + struct.pack("<HHB", 4, 10, advertised_distance)
        )
        node.inject(0, 1, 2, frame)
        routes = node.routes(0)
        if advertised_distance == 254:
            # 254 is a valid remote distance. Adding our hop reaches infinity,
            # so only that candidate is unusable, not the complete snapshot.
            assert routes.get(1) == (1, 1)
            assert routes.get(3) == (1, 2)
            assert 4 not in routes
        else:
            # Reserved infinity remains invalid on the advertisement wire.
            assert routes == {}
    finally:
        node.close()


def test_route_delta_requires_exact_state_and_preserves_other_routes():
    with CppNetwork(seed=951, tick_ms=25) as net:
        net.add_node(2)
        node = net.nodes[2]
        node.command("ENABLE_ROUTE_DELTAS")

        def inject(frame):
            _inject_when_receiving(net, 2, 1, 0, frame)

        def delta(pid, base, version, destination, origin=7, distance=1):
            return struct.pack("<BHBHIIHHB", 0, pid, 0x4A, origin, version,
                               base, destination, 11, distance)

        inject(delta(1, 10, 11, 6))
        assert 6 not in net.routes(2)
        inject(_cryst_records_frame(2, 7, 10, 0, 1, [(5, 11, 1)]))
        inject(delta(3, 10, 11, 6, origin=6))
        inject(delta(4, 10, 11, 6, distance=0))
        inject(delta(5, 10, 11, 6)[:-1])
        inject(delta(6, 11, 12, 6))
        assert 6 not in net.routes(2)
        inject(delta(7, 10, 11, 6))
        inject(delta(8, 10, 11, 8))
        inject(delta(9, 10, 12, 9))
        assert net.routes(2) == {1: (1, 1), 5: (1, 2), 6: (1, 2)}
        inject(_cryst_records_frame(10, 7, 13, 0, 1, [(7, 11, 1)]))
        assert net.routes(2) == {1: (1, 1), 7: (1, 2)}


@pytest.mark.parametrize("batch", [False, True])
def test_missed_delta_repaired_by_unicast(batch):
    kind = bytes([0x4B if batch else 0x4A])

    class DropBroadcast(CppNetwork):
        dropped = False
        replayed = False

        def _firmware_deliver(self, sender, receiver, receiver_epoch, wire_target, payload):
            if (sender, receiver) == (2, 1) and payload[3:4] == kind:
                if wire_target == 0:
                    self.dropped = True
                    return
                self.replayed = True
            super()._firmware_deliver(sender, receiver, receiver_epoch, wire_target, payload)

    with DropBroadcast(seed=952, tick_ms=25) as net:
        for i in (1, 2, 3):
            net.add_node(i)
        for i in (1, 2):
            net.add_link(i, i + 1, latency_ms=0, jitter_ms=0)
        net.run(60_000)
        assert net.routes(1)[3] == (2, 2)
        net.add_node(4)
        net.add_link(3, 4, latency_ms=0, jitter_ms=0)
        for node in net.nodes.values():
            node.command(f"ENABLE_ROUTE_DELTAS {int(batch)}")
        net.run(120_000)
        assert net.dropped and net.replayed
        assert net.routes(1)[4] == (2, 3)

        # Removal must work through either a snapshot or a batch replay.
        net.set_link(3, 4, False)
        net.run(300_000)
        assert 4 not in net.routes(1)
        assert net.routes(1)[3] == (2, 2)


def test_delta_restart_and_partial_snapshot_interleaving():
    """Versions can repeat after restart. Only a full table starts a new epoch."""
    with CppNetwork(seed=953, tick_ms=25) as net:
        net.add_node(2)
        net.nodes[2].command("ENABLE_ROUTE_DELTAS")

        def inject(frame):
            _inject_when_receiving(net, 2, 1, 0, frame)

        def delta(pid, epoch, base, version, destination):
            return struct.pack("<BHBHIIHHB", 0, pid, 0x4A, epoch, version,
                               base, destination, 11, 1)

        inject(_cryst_records_frame(1, 7, 1, 0, 1, [(5, 11, 1)]))
        # The skipEpoch counterexample from RouteDelta.tla.
        inject(delta(2, 8, 1, 2, 6))
        assert net.routes(2) == {1: (1, 1), 5: (1, 2)}
        inject(_cryst_records_frame(3, 8, 1, 0, 1, [(7, 11, 1)]))
        inject(delta(4, 7, 1, 2, 5))
        assert net.routes(2) == {1: (1, 1), 7: (1, 2)}

        # A newer incomplete full snapshot must survive a valid delta that
        # skips an intermediate version. The last chunk then replaces it.
        inject(_cryst_records_frame(5, 8, 4, 0, 2, [(9, 11, 1)]))
        inject(delta(6, 8, 1, 3, 6))
        assert net.routes(2) == {1: (1, 1), 7: (1, 2), 6: (1, 2)}
        inject(_cryst_records_frame(7, 8, 4, 1, 2, [(10, 11, 2)]))
        inject(delta(8, 8, 1, 3, 6))
        assert net.routes(2) == {1: (1, 1), 9: (1, 2), 10: (1, 3)}


def test_mobile_endpoint_withdraws_transit_and_can_return_to_relay():
    with CppNetwork(seed=94_100, tick_ms=25) as net:
        for i in (1, 2, 3):
            net.add_node(i)
        for i in (1, 3):
            net.add_link(i, 2, latency_ms=0, jitter_ms=0)
        def connected():
            return 3 in net.routes(1) and 1 in net.routes(3)
        assert _run_until(net, connected, 120_000)
        net.nodes[2].command("MOBILE_ENDPOINT 1")
        net.run(net.now + 90_000)
        assert 3 not in net.routes(1) and 1 not in net.routes(3)
        assert 1 in net.routes(2) and 3 in net.routes(2)
        assert net.send(2, 1, b"here", timeout_ms=60_000, e2e_ack=True)
        assert _run_until(net, lambda: _received_payloads(net, 1) == [b"here"]
                          and any(ok == 1 for ok, _ in net.app_acks(2)), net.now + 90_000)
        net.nodes[2].command("MOBILE_ENDPOINT 0")
        assert _run_until(net, connected, net.now + 120_000)


def test_batch_validates_all_edits_before_applying_and_cannot_replay_stale_changes():
    with CppNetwork(seed=975, tick_ms=25) as net:
        net.add_node(2)
        net.nodes[2].command("ENABLE_ROUTE_DELTAS 1")

        def inject(frame):
            _inject_when_receiving(net, 2, 1, 0, frame)

        def batch(pid, edits, base=10, version=12, origin=7):
            return struct.pack("<BHBHIIB", 0, pid, 0x4B, origin, version, base, len(edits)) + b"".join(
                struct.pack("<HHB", *edit) for edit in edits)

        patch = [(5, 0, 0), (6, 12, 2), (9, 17, 1)]
        inject(batch(1, patch))
        assert not net.routes(2)
        inject(_cryst_records_frame(2, 7, 10, 0, 1, [(5, 11, 1), (6, 11, 3), (7, 11, 1)]))
        initial = {1: (1, 1), 5: (1, 2), 6: (1, 4), 7: (1, 2)}
        assert net.routes(2) == initial
        for bad in (batch(3, patch, base=9), batch(4, patch, origin=6),
                    batch(5, patch)[:-5], batch(6, patch) + b"x",
                    batch(7, patch + [(9, 0, 0)]), batch(8, patch + [(8, 0, 0)]),
                    batch(9, patch + [(10, 9, 0)]), batch(10, patch + [(10, 0, 1)]),
                    batch(11, []), batch(12, [(1, 11, 2)])):
            inject(bad)
            assert net.routes(2) == initial
        inject(batch(13, patch))
        final = {1: (1, 1), 6: (1, 3), 7: (1, 2), 9: (1, 2)}
        assert net.routes(2) == final
        inject(batch(14, [(9, 0, 0)], version=13))
        inject(batch(15, [(7, 0, 0)], version=12))
        assert net.routes(2) == final
        inject(batch(16, [(9, 0, 0)], base=12, version=13))
        assert net.routes(2) == {1: (1, 1), 6: (1, 3), 7: (1, 2)}


def test_matching_probe_skips_snapshot_only_for_exact_digest():
    class Monitor(CppNetwork):
        def _firmware_deliver(self, sender, receiver, epoch, target, payload):
            if sender == 1 and receiver == 2:
                self.packets.append(payload)
            super()._firmware_deliver(sender, receiver, epoch, target, payload)

    with Monitor(seed=982, tick_ms=25) as net:
        net.packets = []
        for i in (1, 2):
            net.add_node(i)
            net.nodes[i].command("ENABLE_ROUTE_DELTAS 1 3")
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(120_000)
        assert net.routes(2)[1] == (1, 1)
        hellos = [p for p in net.packets if p[3:4] == b"\x44"]
        origin, version = struct.unpack_from("<HI", hellos[-1], 4)
        for pid, epoch, known, expect in ((301, origin, version, False),
                                          (302, origin + 1, version, True),
                                          (303, origin, version + 1, True)):
            net.packets.clear()
            request = struct.pack("<BHBHIHI", 0, pid, 0x45, net._node_origin_sequence[2],
                                  1, epoch, known)
            _inject_when_receiving(net, 1, 2, 1, request)
            net.run(net.now + 5000)
            assert any(p[3:4] == b"\x40" for p in net.packets) == expect
        net.set_link(1, 2, False)
        net.run(net.now + 145_000)
        assert 1 not in net.routes(2) and 2 not in net.routes(1)
        net.set_link(1, 2, True)
        net.run(net.now + 60_000)
        assert net.routes(1)[2] == (2, 1) and net.routes(2)[1] == (1, 1)


@pytest.mark.parametrize("legacy", [False, True])
def test_cold_batch_chain_learns_and_withdraws_even_with_legacy_receiver(legacy):
    with CppNetwork(seed=977, tick_ms=25) as net:
        for i in range(1, 6):
            net.add_node(i)
            if not (legacy and i == 1):
                net.nodes[i].command("ENABLE_ROUTE_DELTAS 1 3")
            if i > 1:
                net.add_link(i - 1, i, latency_ms=0, jitter_ms=0)
        net.run(150_000)
        assert net.routes(1)[5] == (2, 4)
        net.set_link(4, 5, False)
        net.run(350_000)
        assert 5 not in net.routes(1) and net.routes(1)[4] == (2, 3)
        net.set_link(4, 5, True)
        net.run(480_000)
        assert net.routes(1)[5] == (2, 4)
        assert net.send(1, 5, b"back", timeout_ms=60_000, e2e_ack=True)
        assert _run_until(net, lambda: _received_payloads(net, 5) == [b"back"]
                          and any(ok == 1 for ok, _ in net.app_acks(1)), net.now + 90_000)


@pytest.mark.parametrize("options,expected", [(0, 0), (1, 2), (15, 2)])
def test_short_messages_wait_for_route_in_two_slots(options, expected):
    with CppNetwork(seed=712, tick_ms=10) as net:
        net.add_node(1)
        net.nodes[1].command(f"ROAMING {options}")
        assert not net.send(1, 2, b"x" * 512, timeout_ms=60000, e2e_ack=True)
        assert not net.send(1, 2, b"blind", timeout_ms=60000, e2e_ack=False)
        messages = [b"a", b"b", b"c"]
        ids = [net.send(1, 2, data, timeout_ms=60000, e2e_ack=True) for data in messages]
        assert sum(bool(i) for i in ids) == expected
        net.run(4000)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(80000)
        assert sorted(_received_payloads(net, 2)) == messages[:expected]
        assert sum(ok for ok, _ in net.app_acks(1)) == expected
        assert all(t >= 4000 for ok, t in net.app_acks(1) if ok)


def test_missing_route_does_not_block_known_neighbor_or_replay_expired_packet():
    with CppNetwork(seed=713, tick_ms=10) as net:
        net.add_node(1)
        net.add_node(3)
        net.add_link(1, 3, latency_ms=0, jitter_ms=0)
        net.run(50000)
        net.nodes[1].command("ROAMING 15")
        assert net.send(1, 2, b"late", timeout_ms=10000, e2e_ack=True)
        assert net.send(1, 3, b"now", timeout_ms=30000, e2e_ack=True)
        net.run(59000)
        assert _received_payloads(net, 3) == [b"now"]
        net.run(61000)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(110000)
        assert not _received_payloads(net, 2)
        assert [ok for ok, _ in net.app_acks(1)] == [1, 0]


@pytest.mark.parametrize("options", [0, 2, 15])
def test_confirmation_retires_only_remaining_link_retries(options):
    class MissingLinkAck(CppNetwork):
        armed = False
        count = 0

        def _start_tx(self, sender, tx, at):
            if self.armed and sender == 1 and tx.payload[3:4] == b"\x41":
                self.count += 1
            super()._start_tx(sender, tx, at)

        def _firmware_deliver(self, sender, receiver, epoch, target, payload):
            if self.armed and sender == 2 and payload[0] == 4:
                return
            super()._firmware_deliver(sender, receiver, epoch, target, payload)

    with MissingLinkAck(seed=933, tick_ms=10) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60000)
        net.nodes[1].command(f"ROAMING {options}")
        net.armed = True
        assert net.send(1, 2, b"confirmed", timeout_ms=60000, e2e_ack=True)
        net.run(85000)
        assert _received_payloads(net, 2) == [b"confirmed"]
        assert [ok for ok, _ in net.app_acks(1)] == [1]
        assert net.count == 1 if options else net.count > 1


def test_expired_local_single_retires_link_retries_but_not_next_send():
    class CountingSender(CppNetwork):
        starts = []

        def _start_tx(self, sender, tx, at):
            if sender == 1 and tx.payload[3:4] == b"\x41":
                self.starts.append(at)
            super()._start_tx(sender, tx, at)

    with CountingSender(seed=934, tick_ms=10) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60000)
        net.nodes[1].command("ROAMING 383")
        net.set_link(1, 2, False)
        assert net.send(1, 2, b"expired", timeout_ms=1000, e2e_ack=True)
        net.run(64000)
        assert len(net.starts) == 1
        assert net.app_acks(1) == [(0, 0)]
        net.set_link(1, 2, True)
        assert net.send(1, 2, b"next", timeout_ms=10000, e2e_ack=True)
        net.run(81000)
        assert _received_payloads(net, 2) == [b"next"]
        assert [ok for ok, _ in net.app_acks(1)] == [0, 1]
