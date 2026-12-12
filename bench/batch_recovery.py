"""Measure permanent relay loss on a host binary compiled with DTP_BATCH_ROUTES."""
import argparse
import concurrent.futures
import json

from join import JoinNetwork
from service64 import Probes, failure, setup


def run(job):
    binary, case, seed, repair, roaming, limit = job
    with JoinNetwork(seed=seed, sf=8, binary=binary, tick_ms=25, radio_contention=True) as net:
        row, links = setup(net, case, False)
        row.update(batch=True, maintenance=3, from_boot=True)
        if not row["warm"]:
            return row
        if roaming:
            row["roaming"] = roaming
            for node in net.nodes.values():
                node.command("ROAMING " + str(roaming))
        if repair:
            row["repair"] = repair
            for node in net.nodes.values():
                node.command("REPAIR_EXPERIMENT " + str(repair))
        before = net.frames_by_type.copy()
        probes = Probes(net)
        row["limit"] = limit
        failure(net, probes, row, links, limit)
        row.update(messages=probes.records, frames=dict(net.frames_by_type - before))
        return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--cases", nargs="+", choices=("detour", "equal"), default=["detour", "equal"])
    parser.add_argument("--repair", nargs="+", type=int, choices=range(4), default=[0])
    parser.add_argument("--roaming", nargs="+", type=int, default=[0])
    parser.add_argument("--limit", type=int, default=900)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--seeds", nargs="+", type=int, default=[91,92,93])
    args = parser.parse_args()
    with concurrent.futures.ProcessPoolExecutor(args.workers) as pool:
        jobs = [pool.submit(run, (args.binary, case, seed, mode, opt, args.limit))
                for case in args.cases for seed in args.seeds for mode in args.repair for opt in args.roaming]
        for future in concurrent.futures.as_completed(jobs):
            print(json.dumps(future.result()), flush=True)
