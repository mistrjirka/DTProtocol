"""Regression tests for the RF adapter, independent of firmware policy."""
import pathlib
import struct
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from cpp_backend import CppNetwork, Tx
from cpp_sim_adapter import CppSimNetwork
from timed_cpp_backend import TimedSharedCppNetwork


@pytest.mark.parametrize("network_type", [CppNetwork, TimedSharedCppNetwork])
@pytest.mark.parametrize("loss,ack_loss", [(0.0, 1.0), (1.0, 0.0)])
def test_cpp_air_transmissions_use_distinct_link_ack_loss(network_type, loss, ack_loss):
    net = network_type(seed=1801)
    net.register_node(1)
    net.register_node(2)
    net.add_link(1, 2, loss=loss, ack_loss=ack_loss, latency_ms=0)
    delivered = []
    net._phy_done = lambda *args: None
    net._firmware_deliver = lambda *args: delivered.append(args[-1])
    net._firmware_deliver_after_read = lambda *args: delivered.append(args[-1])

    ack = struct.pack("<BH", 4, 17)
    data = struct.pack("<BH", 0, 18) + b"payload"
    for token, payload in enumerate((ack, data), 1):
        net._start_tx(1, Tx(token, 2, payload), net.now)
        net.run_events(net.now + 2000)

    assert delivered == ([data] if ack_loss else [ack])
    assert net.rf_metrics.rf_loss_drops == 1


def test_reboot_during_cpp_cca_discards_old_firmware_transmission():
    net = TimedSharedCppNetwork(seed=1802, radio_contention=True)
    net.register_node(1)
    net._phy_done = lambda *args: None
    net._start_tx(1, Tx(1, 0, b"old-boot"), 0)
    net.fail_node_at(5, 1)
    net.recover_node_at(10, 1)
    net.run_events(2000)
    assert net.rf_metrics.tx_frames == 0
    assert net._medium_tx == []


@pytest.mark.parametrize("network_type", [CppNetwork, TimedSharedCppNetwork])
def test_reboot_discards_transmission_waiting_for_duty_window(network_type):
    net = network_type(seed=1803, duty_cycle_percent=1)
    net.register_node(1)
    net._phy_done = lambda *args: None
    net._tx_policy_until[1] = 100
    net._start_tx(1, Tx(1, 0, b"old-boot"), 0)
    net.fail_node_at(10, 1)
    net.recover_node_at(20, 1)
    net.run_events(2000)
    assert net.rf_metrics.tx_frames == 0


def test_rebooted_cpp_application_apis_keep_local_clock_and_flags():
    class RecordingNode:
        def __init__(self):
            self.calls = []

        def send_and_collect(self, *args):
            self.calls.append(args)
            return 7, []

        def send_chain_and_collect(self, *args):
            self.calls.append(args)
            return 8, []

    net = CppSimNetwork()
    node = RecordingNode()
    net.nodes[1] = node
    net.register_node(1)
    net.boot_time_ms[1] = 100_000
    net.now = 100_250
    assert net.send(1, 2, b"one", application_flags=0x40) == 7
    assert net.send_chain(1, 2, b"first", b"second") == 8
    assert node.calls[0] == (250, 2, b"one", 10000, True, 0x40)
    assert node.calls[1] == (250, 2, b"first", b"second", 10000)
