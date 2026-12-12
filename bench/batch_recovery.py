"""Measure permanent relay loss on a host binary compiled with DTP_BATCH_ROUTES."""
import argparse
import concurrent.futures
import json

from join import JoinNetwork
from service64 import Probes, failure, setup


def run(job):
    binary, case, seed, repair = job
    with JoinNetwork(seed=seed, sf=8, binary=binary, tick_ms=25, radio_contention=True) as net:
        row, links = setup(net, case, False)
        row.update(batch=True, maintenance=3, from_boot=True)
        if not row["warm"]:
            return row
        if repair:
            row["repair"] = repair
            for node in net.nodes.values():
                node.command("REPAIR_EXPERIMENT " + str(repair))
        before = net.frames_by_type.copy()
        probes = Probes(net)
        failure(net, probes, row, links, 900)
        row.update(messages=probes.records, frames=dict(net.frames_by_type - before))
        return row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--cases", nargs="+", choices=("detour", "equal"), default=["detour", "equal"])
    parser.add_argument("--repair", nargs="+", type=int, choices=range(4), default=[0])
    args = parser.parse_args()
    with concurrent.futures.ProcessPoolExecutor(6) as pool:
        jobs = [pool.submit(run, (args.binary, case, seed, mode))
                for case in args.cases for seed in range(91, 94) for mode in args.repair]
        for future in concurrent.futures.as_completed(jobs):
            print(json.dumps(future.result()), flush=True)
