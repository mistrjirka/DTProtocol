import sys
import time


def issue(line):
    with open("commands", "a") as f:
        f.write(line + "\n")


nodes = sys.argv[1]
issue(nodes + " noise")
time.sleep(1.5)
for repeat in range(3):
    for i in nodes:
        issue(f"{i} probe {i} 32 0")
        time.sleep(0.31)
for d in [0, 30, 110, 220]:
    for rep in range(6):
        a, b = ("1", "4") if rep % 2 == 0 else ("4", "1")
        issue(f"{a} probe {a} 32 0\n{b} probe {b} 32 {d}")
        time.sleep(0.33 + d / 1000)
