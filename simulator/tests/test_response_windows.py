"""Integration checks for the host-only beacon scheduler."""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'simulator'))
sys.path.insert(0, str(ROOT / 'bench'))

from cpp_backend import CppNodeProcess
from response_windows import MeasuredStream, run

pytestmark = pytest.mark.skipif(not CppNodeProcess.available(), reason='host C++ node not built')


def isolated(cap):
    class Trace(MeasuredStream):
        def _begin_rf_tx(self, sender, tx, start, end, ready, epoch):
            if hasattr(self, 'frames'):
                self.frames.append((sender, tx.target, start, tx.payload))
            super()._begin_rf_tx(sender, tx, start, end, ready, epoch)

    with Trace(seed=201, sf=8, duty_cycle_percent=30, tick_ms=10,
               carrier_sense=True, radio_contention=True) as net:
        for i in (4, 1, 6):
            net.add_node(i, mobile_hint=i == 6)
        net.nodes[6].command('MOBILE_ENDPOINT 1')
        net.add_link(4, 1)
        net.add_link(1, 6)
        net.run(75000)
        net.frames = []
        if cap:
            for node in net.nodes.values():
                node.command(f'RESPONSE_WINDOW {cap} 1')
        for start in (75000, 115000):
            net.run(start)
            assert net.send(4, 6, bytes(range(32)), 30000, True)
        net.run(155000)
        assert [ok for ok, _ in net.app_acks(4)] == [1, 1]
        return net.frames


def test_repeated_mode_leaves_isolated_messages_and_discovery_unchanged():
    assert isolated(10000) == isolated(0)


def test_confirmed_stream_delays_beacons_without_silencing_discovery():
    def measure(cap):
        return run((CppNodeProcess.default_binary(), (2, 30, 184, 8, 0, False),
                    201, (cap, True)))

    stock, active = measure(0), measure(10000)
    assert stock['status'] == active['status'] == 'ok'
    assert 0 < active['beacons'] < stock['beacons']
    assert active['received'] > 0 and active['deferrals'] == 0
