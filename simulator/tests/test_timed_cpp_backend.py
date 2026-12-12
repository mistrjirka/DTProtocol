import pathlib
import sys

import pytest

SIM_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_ROOT))

from cpp_backend import CppNodeProcess, Tx
from environment import MAC_OVERHEAD
from radio_timing import (
    rssi_cca_duration_ms,
    rx_packet_read_ms,
    rx_rearm_ms,
    tx_startup_ms,
)
from scenario import Scenario
from timed_cpp_backend import TimedSharedCppNetwork


requires_cpp = pytest.mark.skipif(
    not CppNodeProcess.available(),
    reason="host C++ node not built",
)


def test_scenario_cpp_default_tick_is_accuracy_oriented_without_starting_processes():
    # Scenario construction with no nodes does not need the host binary. Keep
    # the user-facing default much closer to the continuously-spinning Pico
    # firmware loop; scale tests can still request 50-100 ms explicitly.
    net = Scenario().build("cpp")
    try:
        assert isinstance(net, TimedSharedCppNetwork)
        assert net.tick_ms == pytest.approx(10.0)
    finally:
        net.close()


def test_cpp_rf_start_waits_for_clear_cca_and_radio_setup_without_host_binary():
    net = TimedSharedCppNetwork(seed=901, radio_contention=True)
    net.register_node(1, up=True)
    net._radio_rx_ready_at[1] = 0.0

    payload = b"x" * 20
    tx = Tx(token=123, target=0, payload=payload)
    requested_at = 100.0
    frame_bytes = MAC_OVERHEAD + len(payload)
    expected_rf_start = (
        requested_at
        + rssi_cca_duration_ms()
        + tx_startup_ms(frame_bytes)
    )
    expected_rf_end = expected_rf_start + net.airtime_ms(frame_bytes)
    expected_rx_ready = expected_rf_end + rx_rearm_ms()

    net.now = requested_at
    net._start_tx(1, tx, requested_at)

    assert net._medium_tx == []
    assert net._radio_rx_ready_at[1] == pytest.approx(expected_rx_ready)

    net.run_events(expected_rf_start - 1e-6)
    assert net._medium_tx == []

    net.run_events(expected_rf_start)
    assert len(net._medium_tx) == 1
    medium = net._medium_tx[0]
    assert medium["sender"] == 1
    assert medium["start"] == pytest.approx(expected_rf_start)
    assert medium["end"] == pytest.approx(expected_rf_end)

    # Stop before PHYDONE: no subprocess is required for this scheduler test.
    net.run_events(expected_rx_ready - 1e-6)


def test_cpp_continuous_rx_stays_rf_ready_during_host_buffer_read():
    net = TimedSharedCppNetwork(seed=902, radio_contention=False)
    net.register_node(1, up=True)
    net.register_node(2, up=True)
    net._radio_rx_ready_at[1] = 0.0
    net._radio_rx_ready_at[2] = 0.0
    net.add_link(1, 2, latency_ms=0.0, jitter_ms=0.0)

    payload = b"y" * 17
    frame_bytes = MAC_OVERHEAD + len(payload)
    rf_start = 10.0
    rf_end = rf_start + net.airtime_ms(frame_bytes)
    sender_epoch, receiver_epoch, link_epoch = net.capture_frame_epochs(1, 2)

    net.now = rf_end
    net._rf_complete_timed(
        1,
        sender_epoch,
        2,
        receiver_epoch,
        2,
        link_epoch,
        rf_start,
        rf_end,
        0.0,
        payload,
    )

    expected_read_done = rf_end + rx_packet_read_ms(frame_bytes)
    # SX1262 Rx Continuous mode automatically searches for the next packet
    # after RX_DONE. Host SPI reading delays firmware processing, not RF RX.
    assert net._radio_rx_ready_at[2] == pytest.approx(0.0)
    net.now = expected_read_done - 1e-6
    assert net.frame_start_valid(1, 2)
    net.now = expected_read_done
    assert net.frame_start_valid(1, 2)


@requires_cpp
def test_scenario_cpp_uses_timed_backend_and_still_delivers_acknowledged_data():
    scenario = Scenario.line(2, seed=903, latency_ms=0.0, jitter_ms=0.0)
    with scenario.build("cpp", tick_ms=10.0) as net:
        assert isinstance(net, TimedSharedCppNetwork)
        net.run(60_000)
        assert net.routes(1).get(2) == (2, 1)
        assert net.routes(2).get(1) == (1, 1)

        start = net.now
        packet_id = net.send(
            1, 2, b"timed-cpp", timeout_ms=10_000, e2e_ack=True
        )
        assert packet_id != 0
        net.run(start + 15_000)
        assert any(result == 1 for result, _ping in net.app_acks(1))


@requires_cpp
def test_carrier_defers_queued_tx_and_silence_releases_it():
    with TimedSharedCppNetwork(seed=172, sf=8, tick_ms=10) as net:
        net.add_node(1)
        net.nodes[1].command("CARRIER_UNTIL 8000")
        net.nodes[1].command("CARRIER_UNTIL 2000")
        net.run(7990)
        assert not net.rf_metrics.tx_frames
        net.run(9500)
        assert net.rf_metrics.tx_frames


@requires_cpp
def test_late_join_carrier_does_not_block_link_ack():
    sys.path.insert(0, str(SIM_ROOT.parent / "bench"))
    try:
        from join import JoinNetwork, attach
    finally:
        sys.path.pop(0)
    with JoinNetwork(seed=91, sf=8, tick_ms=25, radio_contention=True) as net:
        net.add_node(1)
        net.run(60000)
        net.add_node(2)
        attach(net, 1, 2)
        net.run(90000)
        assert net.routes(2)[1] == (1, 1)
        assert net.send(2, 1, b"one hop", timeout_ms=10000, e2e_ack=True)
        net.run(93000)
        assert [ok for ok, _ in net.app_acks(2)] == [1]
        assert net.frames_by_type["DATA_SINGLE"] == 1
        assert net.frames_by_type["E2E_ACK"] == 1


@requires_cpp
def test_inaudible_direction_does_not_interfere_but_a_software_mask_does():
    with TimedSharedCppNetwork(seed=91, sf=8, radio_contention=True) as net:
        for i in (1, 2, 3):
            net.add_node(i)
        net.add_link(1, 3)
        net.add_link(2, 3)
        net._record_medium_tx(2, 10, 200)
        net.rx_blocked.add((2, 3))
        assert net._medium_interference(1, 3, 10, 120) == "collision"
        assert net._rssi_cca_busy(3, 20)
        net.inaudible.add((2, 3))
        assert net._medium_interference(1, 3, 10, 120) is None
        assert not net._rssi_cca_busy(3, 20)
        net._record_medium_tx(3, 220, 400)
        assert net._rssi_cca_busy(2, 230)


@requires_cpp
def test_cpp_carrier_uses_receiver_floor_and_ignores_software_filters():
    with TimedSharedCppNetwork(seed=12, sf=8, radio_contention=True, carrier_sense=True) as net:
        for i in (1, 2, 3, 4):
            net.add_node(i)
        seen = []
        for i in (2, 3, 4):
            net.add_link(1, i)
            node = net.nodes[i]
            original = node.command

            def logged(command, original=original, i=i):
                if command.startswith("CARRIER_UNTIL"):
                    seen.append(i)
                return original(command)

            node.command = logged
        net.rx_blocked.add((1, 2))
        net.inaudible.add((1, 3))
        net.rx_dbm[1, 4] = -115
        net.noise_dbm[4] = -120
        net.run(12000)
        assert set(seen) == {2}
        assert 1 not in net.routes(2) and 1 not in net.routes(3)


@requires_cpp
def test_confirmed_message_can_expire_while_waiting_for_a_busy_radio():
    with TimedSharedCppNetwork(seed=93, sf=8, tick_ms=10, radio_contention=True) as net:
        net.add_node(1)
        net.add_node(2)
        net.add_link(1, 2, latency_ms=0, jitter_ms=0)
        net.run(60000)
        assert 2 in net.routes(1)
        net.nodes[1].command("ROAMING 55")
        net.nodes[1].command("CARRIER_UNTIL 71000")
        assert net.send(1, 2, b"expired", timeout_ms=3000, e2e_ack=True)
        net.run(63500)
        assert net.app_acks(1) == [(0, 0)]
        net.run(80000)
        assert not any(k == "APP_RX" for k, _ in net.nodes[2].events)
        assert net.send(1, 2, b"fresh", timeout_ms=10000, e2e_ack=True)
        net.run(95000)
        assert [ok for ok, _ in net.app_acks(1)] == [0, 1]


@requires_cpp
def test_timed_duty_wait_stays_in_mac_until_actual_rf_deadline():
    # A nonzero boot epoch catches sending a global deadline to the MCU.
    with TimedSharedCppNetwork(seed=105, sf=8, tick_ms=10, duty_cycle_percent=50,
                               radio_contention=True, carrier_sense=True) as net:
        net.run(120000)
        for node in (4, 6):
            net.add_node(node, mobile_hint=node == 6)
        net.add_link(4, 6, latency_ms=0, jitter_ms=0)
        net.run(180000)
        assert 6 in net.routes(4)
        for i in range(10):
            assert net.send(4, 6, bytes(range(183)) + bytes([i]), 30000, True)
            net.run(net.now + 3000)
        assert sum(ok for ok, _ in net.app_acks(4)) >= 5
        # The environment must never need to postpone an already committed TX.
        assert net.rf_metrics.regulatory_deferrals == 0
