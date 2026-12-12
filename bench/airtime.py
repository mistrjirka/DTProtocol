"""Hold routing fixed at startup, then vary beacon priority under load."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json

from ack_echo import trial


def run(params):
    binary, hops, duty, seed, guard = params
    return trial((binary, 'stream', duty, True, hops, 0, seed, 8), beacon=guard)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--seeds', type=int, default=20)
    options = parser.parse_args()
    # (0, 0) is stock. (1, 0) mutes discovery after warm-up as a control.
    guards = [(0, 0), (150, 6000), (1700, 6000), (1700, 16000), (1, 0)]
    guards = [(g, c, False) for g, c in guards] + [(1700, 16000, True)]
    tasks = product([options.binary], (1, 2), (30, 50, 75, 100),
                    range(101, 101 + options.seeds), guards)
    with ProcessPoolExecutor(options.workers) as pool:
        for record in pool.map(run, tasks):
            print(json.dumps(record), flush=True)
