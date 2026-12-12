#!/usr/bin/env python3
"""Run bounded route-safety checks and verify that negative controls fail."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
JAR_VERSION = "1.7.4"
JAR_SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
LOOP = "Invariant NoRoutingLoop is violated"
WRONG_TABLE = "Invariant SnapshotEquivalent is violated"
CASES = (
    ("DeferredAck", "ack-queue.cfg", None),
    ("DeferredAck", "ack-ignore-peer.cfg", "Invariant QueueMatches is violated"),
    ("RepairPacing", "pace-positive.cfg", None),
    ("RepairPacing", "pace-negative.cfg", "Invariant BoundedWait is violated"),
    ("RouteFeasibility", "route-safety.cfg", None),
    ("RouteFeasibility", "route-nonstrict-negative.cfg", LOOP),
    ("RouteFeasibility", "route-restart-counterexample.cfg", LOOP),
    ("RouteFeasibility", "route-persistent-restart.cfg", None),
    ("RouteDelta", "batch-safety.cfg", None),
    ("RouteDelta", "batch-omitRemoval.cfg", WRONG_TABLE),
    ("RouteDelta", "batch-recovery.cfg", None),
    ("RouteDelta", "delta-safety.cfg", None),
    ("RouteDelta", "delta-skipBase.cfg", WRONG_TABLE),
    ("RouteDelta", "delta-skipEpoch.cfg", WRONG_TABLE),
    ("RouteDelta", "delta-omitRemoval.cfg", WRONG_TABLE),
    ("RouteDelta", "delta-recovery.cfg", None),
    ("RouteDelta", "delta-unfair.cfg", "Temporal properties were violated"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, default=Path(
        os.environ.get("TLA2TOOLS_JAR", str(Path.home() / ".cache/dtprotocol/tla2tools-1.7.4.jar"))))
    parser.add_argument("--output", type=Path, default=ROOT / "formal/results.json")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    if not args.jar.exists():
        args.jar.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(
            f"https://github.com/tlaplus/tlaplus/releases/download/v{JAR_VERSION}/tla2tools.jar",
            timeout=60,
        ) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != JAR_SHA256:
            raise RuntimeError("Downloaded TLA+ tool checksum mismatch")
        args.jar.write_bytes(data)
    if hashlib.sha256(args.jar.read_bytes()).hexdigest() != JAR_SHA256:
        raise RuntimeError("Unexpected TLA+ tool checksum")
    logs = ROOT / "simulator/results/tla"
    logs.mkdir(parents=True, exist_ok=True)
    results = []
    for model, config, expected_error in CASES:
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="dtp-tlc-") as metadir:
            cmd = ["java", "-XX:+UseParallelGC", f"-Djava.io.tmpdir={metadir}", "-Xmx1g", "-jar", str(args.jar.resolve()),
                   "-workers", "1", "-config", str(ROOT / "formal" / config),
                   "-metadir", metadir, str(ROOT / "formal" / (model + ".tla"))]
            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=args.timeout)
        log = result.stdout
        (logs / (config + ".log")).write_text(log)
        expect_counterexample = expected_error is not None
        counterexample = expect_counterexample and expected_error in log
        success = (result.returncode != 0 and counterexample) if expect_counterexample else (
            result.returncode == 0 and "Model checking completed. No error has been found." in log)
        counts = re.search(r"([\d,]+) states generated, ([\d,]+) distinct states found", log)
        depth = re.search(r"The depth of the complete state graph search is (\d+)", log)
        row = dict(model=model, config=config, expected_counterexample=expect_counterexample,
                   counterexample_found=counterexample, passed=success,
                   exit_code=result.returncode, seconds=round(time.monotonic() - started, 3),
                   generated_states=int(counts.group(1).replace(",", "")) if counts else None,
                   distinct_states=int(counts.group(2).replace(",", "")) if counts else None,
                   depth=int(depth.group(1)) if depth else None)
        results.append(row)
        print(json.dumps(row), flush=True)
        if not success:
            print(log[-6000:], flush=True)
    output = dict(tool_version=JAR_VERSION, tool_sha256=JAR_SHA256,
                  model_sha256=hashlib.sha256((ROOT / "formal/RouteFeasibility.tla").read_bytes()).hexdigest(),
                  delta_model_sha256=hashlib.sha256((ROOT / "formal/RouteDelta.tla").read_bytes()).hexdigest(),
                  pacing_model_sha256=hashlib.sha256((ROOT / "formal/RepairPacing.tla").read_bytes()).hexdigest(),
                  ack_model_sha256=hashlib.sha256((ROOT / "formal/DeferredAck.tla").read_bytes()).hexdigest(),
                  scope="DeferredAck: 2 peers, 2 IDs, capacity 2, 2 ticks lifetime, clock modulo 4. "
                        "RepairPacing: 1 sender, 3 IDs, arbitrary due-set changes between scheduling opportunities. "
                        "RouteFeasibility: 3 nodes, 1 destination, 2 generations, 2 messages, 1 restart. "
                        "RouteDelta: 1 link, 2 records, 2 messages, 1 restart, 3 changes for safety "
                        "or 2 for conditional recovery.",
                  results=results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n")
    raise SystemExit(0 if all(row["passed"] for row in results) else 1)


if __name__ == "__main__":
    main()
