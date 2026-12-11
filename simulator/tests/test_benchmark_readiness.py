"""Regressions for what the readiness benchmark is allowed to conclude."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import benchmark_readiness as benchmark


class RouteSnapshot:
    def __init__(self, rows):
        self.rows = rows

    def routes(self, node):
        return self.rows[node]


def test_audit_rejects_long_forwarding_chain_with_correct_cached_metrics():
    # Every cached metric is 1 on this triangle, but 1 -> 2 -> 3 takes two hops.
    network = RouteSnapshot({
        1: {2: (2, 1), 3: (2, 1)},
        2: {1: (1, 1), 3: (3, 1)},
        3: {1: (1, 1), 2: (2, 1)},
    })
    result = benchmark.audit_routes(network, 3, [(1, 2), (2, 3), (1, 3)])
    assert result == {"correct": False, "non_shortest_chains": 1}
    network.rows[1][3] = (3, 1)
    assert benchmark.audit_routes(network, 3, [(1, 2), (2, 3), (1, 3)]) == {"correct": True}


@pytest.mark.parametrize("correct_from", [171_000, 180_000])
def test_warmup_requires_ten_seconds_of_correct_samples_at_budget_end(monkeypatch, correct_from):
    class Network:
        now = 0
        closed = False

        def run(self, when):
            self.now = when

        def close(self):
            self.closed = True

    network = Network()
    monkeypatch.setattr(benchmark, "make_network", lambda *a, **k: (network, [(1, 2)]))
    monkeypatch.setattr(benchmark, "audit_routes", lambda *a: {"correct": network.now >= correct_from})
    row = benchmark.throughput_case((1, 64, "random", 0.0, 611, 0, "unused"))
    assert "error" in row
    assert row["route_audit"] == {"correct": True}
    assert row["warmup_ms"] == 180_000
    assert network.closed


@pytest.mark.parametrize("result_after_ms", [150_000, None])
def test_gateway_request_observes_extended_multipart_budget(monkeypatch, result_after_ms):
    class Node:
        def compression_stats(self):
            return {"selected": 0, "encoded_bytes": 0}

    class Network:
        def __init__(self):
            self.now = 0
            self.nodes = {1: Node()}
            self.application_events = []
            self.sent_at = None
            self.reported = False
            self.closed = False

        def routes(self, source):
            return {4: (2, 3)}

        def run(self, when):
            self.now = when
            if (self.sent_at is not None and result_after_ms is not None
                    and not self.reported and when >= self.sent_at + result_after_ms):
                self.application_events.extend([
                    (when, 4, "APP_RX", ("1", "4", "1", self.payload.hex(), "0")),
                    (when, 1, "APP_ACK", (1, result_after_ms)),
                ])
                self.reported = True

        def send(self, source, target, payload, **kwargs):
            self.sent_at = self.now
            self.payload = payload
            assert kwargs["timeout_ms"] == 60_000
            return 1

        def close(self):
            self.closed = True

    network = Network()
    monkeypatch.setattr(benchmark, "make_network", lambda *a, **k: (network, []))
    monkeypatch.setattr(benchmark, "audit_routes", lambda *a: {"correct": True})
    monkeypatch.setattr(benchmark, "snapshot", lambda *a: {
        name: {} for name in ("frames", "bytes", "airtime_ms", "rf", "medium", "persistent_commits_by_node")
    })
    row = benchmark.throughput_case((3, 4096, "random", 0.0, 611, 60_000, "unused"))
    sample = row["samples"][0]
    assert sample["requested_timeout_ms"] == 60_000
    assert sample["effective_timeout_ms"] == 470_000
    assert sample["observation_budget_ms"] == 480_000
    assert row["failed_results"] == 0
    if result_after_ms is not None:
        assert sample["result_status"] == "success"
        assert sample["delivered"]
        assert sample["observed_window_ms"] == result_after_ms
        assert row["successful_results"] == 1
    else:
        assert sample["result_status"] == "unobserved"
        assert sample["ack_success"] is None
        assert row["unobserved_results"] == 1
        assert row["successful_results"] == 0
    assert network.closed
