#!/usr/bin/env python3
"""Bounded model-derived routing/transfer measurements using production C++.

No calibrated RF capacity claim is made. C++ nodes run independently, but the
timed adapter models clear-channel CCA, not the production busy-CCA handshake.
"""
from __future__ import annotations

import argparse
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import time

from environment import MAC_OVERHEAD
from timed_cpp_backend import TimedSharedCppNetwork
from topology_validation import topology_edges


WIRE_TYPES = {
    0x40: "CRYST", 0x41: "DATA_SINGLE", 0x42: "E2E_ACK",
    0x43: "NACK", 0x44: "HELLO", 0x45: "CRYST_REQ",
    0x46: "SEQ_REQ", 0x47: "DATA_FRAGMENT",
    0x48: "FRAGMENT_STATUS", 0x49: "FRAGMENT_QUERY", 0x4A: "CRYST_DELTA", 0x4B: "CRYST_BATCH",
}
DATA_TYPES = {"DATA_SINGLE", "DATA_FRAGMENT"}
ROUTING_TYPES = {"CRYST", "CRYST_DELTA", "CRYST_BATCH", "HELLO", "CRYST_REQ", "SEQ_REQ"}


class ObservedNetwork(TimedSharedCppNetwork):
    def __init__(self, *args, **kwargs):
        self.frames_by_type = Counter()
        self.bytes_by_type = Counter()
        self.airtime_by_type = Counter()
        self.application_events = []
        super().__init__(*args, **kwargs)

    def add_node(self, node_id, **kwargs):
        super().add_node(node_id, **kwargs)
        node = self.nodes[node_id]
        original = node.command

        def command(line):
            before = len(node.events)
            result = original(line)
            for kind, values in node.events[before:]:
                if kind in {"APP_RX", "APP_ACK"}:
                    self.application_events.append((self.now, node_id, kind, values))
            return result
        node.command = command

    def _begin_rf_tx(self, sender, tx, start, end, ready, epoch):
        if self.node_up.get(sender, False) and self.node_epoch.get(sender, 0) == epoch:
            kind = ("LINK_ACK" if tx.is_link_ack else
                    WIRE_TYPES.get(tx.payload[3], "OTHER") if len(tx.payload) >= 4
                    else "OTHER")
            self.frames_by_type[kind] += 1
            self.bytes_by_type[kind] += MAC_OVERHEAD + len(tx.payload)
            self.airtime_by_type[kind] += end - start
        return super()._begin_rf_tx(sender, tx, start, end, ready, epoch)


def make_network(binary, family, nodes, seed, loss=0.0, tick_ms=50):
    network = ObservedNetwork(binary=binary, seed=seed, tick_ms=tick_ms,
                              radio_contention=False, duty_cycle_percent=0.0)
    edges = topology_edges(family, nodes, seed)
    for node in range(1, nodes + 1):
        network.add_node(node, k_limit=20)
    for a, b in edges:
        network.add_link(a, b, loss=loss, ack_loss=loss, latency_ms=0, jitter_ms=0)
    return network, edges


def audit_routes(network, nodes, edges):
    """Check cached metrics and actual forwarding lengths against BFS."""
    adjacency = {node: set() for node in range(1, nodes + 1)}
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    snapshots = {node: network.routes(node) for node in adjacency}
    problems = Counter()
    for source in adjacency:
        distance = {source: 0}
        queue = deque([source])
        while queue:
            node = queue.popleft()
            for peer in adjacency[node]:
                if peer not in distance:
                    distance[peer] = distance[node] + 1
                    queue.append(peer)
        for target in adjacency:
            if source == target:
                continue
            route = snapshots[source].get(target)
            if route is None:
                if target in distance:
                    problems["missing"] += 1
                continue
            if target not in distance:
                problems["stale"] += 1
                continue
            if route[1] != distance[target]:
                problems["wrong_metric"] += 1
            current = source
            seen = set()
            forwarding_hops = 0
            while current != target:
                if current in seen:
                    problems["loops"] += 1
                    break
                seen.add(current)
                next_route = snapshots[current].get(target)
                if next_route is None or next_route[0] not in adjacency[current]:
                    problems["broken_chains"] += 1
                    break
                current = next_route[0]
                forwarding_hops += 1
            if current == target and forwarding_hops != distance[target]:
                problems["non_shortest_chains"] += 1
    return {"correct": not problems, **dict(problems)}


def snapshot(network):
    return {
        "frames": dict(network.frames_by_type),
        "bytes": dict(network.bytes_by_type),
        "airtime_ms": dict(network.airtime_by_type),
        "rf": asdict(network.rf_metrics),
        "medium": asdict(network.medium_metrics),
        "persistent_commits_by_node": {str(node): process.state_write_count()
                                      for node, process in network.nodes.items()},
    }


def delta_metrics(network, before):
    after = snapshot(network)
    result = {}
    for key in ["frames", "bytes", "airtime_ms", "rf", "medium", "persistent_commits_by_node"]:
        result[key] = {name: after[key].get(name, 0) - before[key].get(name, 0)
                       for name in set(after[key]) | set(before[key])}
    result["persistent_state_commits"] = sum(result["persistent_commits_by_node"].values())
    result["tx_frames"] = sum(result["frames"].values())
    result["tx_bytes"] = sum(result["bytes"].values())
    result["tx_airtime_sum_ms"] = sum(result["airtime_ms"].values())
    result["routing_frames"] = sum(result["frames"].get(k, 0) for k in ROUTING_TYPES)
    result["application_data_frames"] = sum(result["frames"].get(k, 0) for k in DATA_TYPES)
    return result


def convergence_case(case):
    started = time.monotonic()
    family, nodes, seed, binary = case
    network, edges = make_network(binary, family, nodes, seed)
    empty = snapshot(network)
    first_correct = None
    confirmed = False
    samples = []
    observed_loops = 0
    try:
        # 5 s observation intervals, with a 10 s confirmation period.
        budget_ms = 600_000
        for elapsed in range(5_000, budget_ms + 1, 5_000):
            network.run(elapsed)
            state = audit_routes(network, nodes, edges)
            observed_loops += state.get("loops", 0)
            if state["correct"]:
                if first_correct is None:
                    first_correct = elapsed
                if elapsed - first_correct >= 10_000:
                    confirmed = True
                    break
            else:
                first_correct = None
            if elapsed <= 30_000 or elapsed % 60_000 == 0:
                samples.append({"time_ms": elapsed, **state})
        return {
            "kind": "convergence", "topology": family, "nodes": nodes,
            "seed": seed, "loss": 0.0, "tick_ms": 50,
            "check_interval_ms": 5000, "budget_ms": budget_ms,
            "first_confirmed_convergence_ms": first_correct if confirmed else None,
            "confirmed_at_ms": network.now if confirmed else None,
            "final_audit": state, "sampled_loop_pairs": observed_loops,
            "samples": samples, "traffic": delta_metrics(network, empty),
            "wall_seconds": round(time.monotonic() - started, 3),
        }
    finally:
        network.close()


def payload_for(mode, size, seed):
    if mode == "random":
        return random.Random(seed).randbytes(size)
    text = b"Temperature 21.5 C. Pressure 1013 hPa. Sensor readings stable. "
    return (text * ((size + len(text) - 1) // len(text)))[:size]


def effective_timeout_ms(requested_ms, transmitted_bytes, route_hops):
    """Derive the current C++ waiting budget after compression, in milliseconds.

    This mirrors DTPKApi.cpp, not an observed timeout. Its source files are
    fingerprinted in metadata. Wire capacities are 233 B single / 230 B fragment.
    """
    requested = max(1, int(requested_ms))
    if transmitted_bytes <= 233:
        return requested
    fragments = (transmitted_bytes + 229) // 230
    minimum = 20_000 + (fragments + 1) * 20_000 + (2 * max(1, route_hops) + 1) * 10_000
    return min(max(requested, minimum), 0x7FFFFFFF)


def throughput_case(case):
    started = time.monotonic()
    hops, size, mode, loss, seed, deadline_override, binary = case
    nodes = hops + 1
    network, edges = make_network(binary, "line", nodes, seed, loss=loss, tick_ms=10)
    try:
        # Warm routing independently, outside the transfer denominator.
        stable_since = None
        warmup_confirmed = False
        for elapsed in range(1000, 180_001, 1000):
            network.run(elapsed)
            state = audit_routes(network, nodes, edges)
            if state["correct"]:
                if stable_since is None:
                    stable_since = elapsed
                if elapsed >= 60_000 and elapsed - stable_since >= 10_000:
                    warmup_confirmed = True
                    break
            else:
                stable_since = None
        if not warmup_confirmed:
            return {"kind": "transfer", "hops": hops, "payload_bytes": size,
                    "payload_kind": mode, "loss": loss, "seed": seed,
                    "error": "routing did not remain correct for 10 s within warmup budget",
                    "warmup_ms": network.now, "route_audit": state,
                    "wall_seconds": round(time.monotonic() - started, 3)}
        warmup = network.now
        baseline = snapshot(network)
        samples = []
        unique_bytes = 0
        successful = 0
        failed = 0
        unobserved = 0
        # Three serial requests for short messages, two for multipart messages.
        repetitions = 1 if deadline_override else (3 if size <= 512 else 2)
        timeout_ms = deadline_override or (180_000 if size <= 512 else 600_000)
        for repetition in range(repetitions):
            payload = payload_for(mode, size, seed + repetition)
            event_start = len(network.application_events)
            send_at = network.now
            source_hops = network.routes(1)[nodes][1]
            compression_before = network.nodes[1].compression_stats()
            packet_id = network.send(1, nodes, payload, timeout_ms=timeout_ms, e2e_ack=True)
            compression_after = network.nodes[1].compression_stats()
            compressed = compression_after["selected"] > compression_before["selected"]
            transmitted_size = (compression_after["encoded_bytes"] - compression_before["encoded_bytes"]
                                if compressed else len(payload))
            effective_budget = effective_timeout_ms(timeout_ms, transmitted_size, source_hops)
            observation_budget = effective_budget + 10_000
            result = None
            result_time = None
            for _ in range((observation_budget + 99) // 100):
                network.run(network.now + 100)
                acknowledgments = [(at, values) for at, node, kind, values in
                                   network.application_events[event_start:]
                                   if node == 1 and kind == "APP_ACK"]
                if acknowledgments:
                    result_time, result = acknowledgments[0]
                    break
            arrivals = [(at, values) for at, node, kind, values in
                        network.application_events[event_start:]
                        if node == nodes and kind == "APP_RX"
                        and int(values[0]) == 1 and int(values[2]) == packet_id]
            valid = [(at, values) for at, values in arrivals
                     if bytes.fromhex(values[3]) == payload]
            delivered = bool(valid)
            unique_bytes += len(payload) if delivered else 0
            successful += bool(result and result[0] == 1)
            failed += bool(result is not None and result[0] != 1)
            unobserved += result is None
            samples.append({
                "packet_id": packet_id, "payload_sha256": hashlib.sha256(payload).hexdigest(),
                "delivered": delivered, "application_deliveries": len(valid),
                "corrupt_deliveries": len(arrivals) - len(valid),
                "ack_success": None if result is None else result[0] == 1,
                "result_status": ("unobserved" if result is None else
                                  "success" if result[0] == 1 else "failure"),
                "requested_timeout_ms": timeout_ms,
                "effective_timeout_ms": effective_budget,
                "effective_timeout_basis": "calculated from current C++ policy and compression counters",
                "observation_budget_ms": observation_budget,
                "source_route_hops": source_hops,
                "transmitted_payload_bytes": transmitted_size,
                "compressed": compressed,
                "delivery_latency_ms": round(valid[0][0] - send_at, 3) if valid else None,
                "result_latency_ms": round(result_time - send_at, 3) if result_time is not None else None,
                "observed_window_ms": network.now - send_at,
            })
        duration_ms = network.now - warmup
        return {
            "kind": "transfer", "hops": hops, "nodes": nodes,
            "payload_bytes": size, "payload_kind": mode, "loss": loss, "seed": seed,
            "tick_ms": 10, "warmup_ms": warmup, "requests": repetitions,
            "request_timeout_ms": timeout_ms,
            "deadline_profile": "gateway-request-60s" if deadline_override else "capacity",
            "successful_results": successful, "failed_results": failed,
            "unobserved_results": unobserved, "unique_delivered_bytes": unique_bytes,
            "transfer_window_ms": duration_ms,
            "unique_bytes_per_second": round(unique_bytes * 1000 / duration_ms, 3),
            "samples": samples, "traffic": delta_metrics(network, baseline),
            "compression": network.nodes[1].compression_stats(),
            "final_audit": audit_routes(network, nodes, edges),
            "wall_seconds": round(time.monotonic() - started, 3),
        }
    finally:
        network.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--output", default="docs/audit/measurements.json")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--mode", choices=["all", "convergence", "transfer", "gateway"], default="all")
    parser.add_argument("--seeds", type=int, nargs="+", default=[611, 612])
    args = parser.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    binary_bytes = Path(args.binary).read_bytes()
    with tempfile.TemporaryDirectory(prefix="dtp-readiness-binary-") as directory:
        binary = Path(directory) / "dtprotocol_host_node"
        binary.write_bytes(binary_bytes)
        binary.chmod(0o755)
        metadata = {
            "model_only": True, "backend": "TimedSharedCppNetwork / real C++ DTPK + LCMM",
            "binary_sha256": hashlib.sha256(binary_bytes).hexdigest(),
            "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            "phy": {"spreading_factor": 9, "bandwidth_hz": 125000, "coding_rate": "4/7"},
            "radio_contention": False, "duty_cycle_percent": 0.0,
            "seeds": args.seeds,
            "source_sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in [Path("simulator/benchmark_readiness.py"),
                                        Path("simulator/cpp_backend.py"),
                                        Path("simulator/cpp_sim_adapter.py"),
                                        Path("simulator/timed_cpp_backend.py"),
                                        Path("simulator/shared_backends.py"),
                                        Path("simulator/environment.py"),
                                        Path("lib/DTPK/DTPKApi.cpp"),
                                        Path("lib/DTPK/DTPKPayload.cpp"),
                                        Path("include/DTPK.h"),
                                        Path("include/generalsettings.h")]},
            "limitations": [
                "No calibrated signal power, capture effect or busy RSSI-CCA handshake.",
                "Collisions are disabled. Node half-duplex/setup receive gaps still apply.",
                "No regional duty-cycle throttling. Rates are not legal RF deployment budgets.",
                "Convergence uses 50 ms firmware ticks and 5 s observations plus 10 s confirmation.",
                "Route audits compare both cached metrics and actual forwarding-chain hop counts with BFS shortest paths.",
                "Transfers use 10 ms ticks, 100 ms result observation windows, and at least 60 s warmup with 10 s stable routes.",
                "Capacity rows request 180 s for short messages and 600 s for 4096 B; gateway-request-60s rows pass the gateway requested budget of 60 s.",
                "Multipart C++ may raise the requested budget. Effective budgets are calculated from transmitted bytes, route hops, and fingerprinted C++ policy; observations allow that budget plus 10 s.",
                "Unobserved results are unknown, not failed callbacks. Delivery counts cover only the recorded observation window.",
                "Goodput is unique delivered application bytes divided by serial transfer window, including retries, ACKs and routing traffic.",
                "Airtime is summed transmitter occupancy and can exceed wall time when transmitters overlap.",
                "Persistence counters count changed successful state saves, not flash latency or endurance; host storage callback is instantaneous.",
                "Bounded seeds and topologies are measurements, not proof or worst-case guarantees."
            ],
        }
        rows = []
        tasks = []
        if args.mode in {"all", "convergence"}:
            tasks += [(convergence_case, (family, nodes, seed, str(binary)))
                      for seed in args.seeds for family in ["line", "star", "ring"] for nodes in [2, 4, 8, 16, 32]]
        if args.mode in {"all", "transfer"}:
            tasks += [(throughput_case, (hops, size, mode, loss, seed, 0, str(binary)))
                      for seed in args.seeds for hops in [1, 3] for size in [64, 200, 512, 4096]
                      for mode in ["random", "text"] for loss in [0.0, 0.05]]
        if args.mode in {"all", "transfer", "gateway"}:
            tasks += [(throughput_case, (hops, 4096, "random", loss, seed, 60_000, str(binary)))
                      for seed in args.seeds for hops in [1, 3] for loss in [0.0, 0.05]]
        started = time.monotonic()
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(function, case): (function.__name__, case[:-1]) for function, case in tasks}
            for future in as_completed(futures):
                label = futures[future]
                try:
                    row = future.result()
                except Exception as error:
                    row = {"kind": label[0], "case": label[1], "error": repr(error)}
                rows.append(row)
                data = {"metadata": metadata, "complete": len(rows) == len(tasks),
                        "completed": len(rows), "total": len(tasks),
                        "rows": sorted(rows, key=lambda row: (row.get("kind", ""), row.get("topology", ""),
                            row.get("nodes", 0), row.get("hops", 0), row.get("payload_bytes", 0),
                            row.get("payload_kind", ""), row.get("loss", 0), row.get("seed", 0),
                            row.get("deadline_profile", ""))),
                        "wall_seconds": round(time.monotonic() - started, 3)}
                temporary = output.with_suffix(".tmp")
                temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
                temporary.replace(output)
                print(json.dumps({"completed": len(rows), "total": len(tasks), "case": label,
                                  "goodput": row.get("unique_bytes_per_second"),
                                  "convergence": row.get("first_confirmed_convergence_ms"),
                                  "error": row.get("error")}), flush=True)


if __name__ == "__main__":
    main()
