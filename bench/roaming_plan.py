"""One schedule for both the radio console and the C++ simulation.

Nodes 1 and 4 are Heltecs. The watch (6) starts as the only relay, drops
transit service, returns to service, then joins 4 as a second endpoint.
"""
BRIDGE = [(1, 6), (4, 6)]
PAIR = [(1, 4), (1, 6)]
FULL = PAIR + [(4, 6)]
WEAK = PAIR + [(1, 2), (4, 2), (6, 2)]
PLAN = [
    (45, "send", 1, 4, "via-watch", 48),
    (80, "send", 4, 1, "bulk-via-watch", 512),
    (155, "role", 6, 1),
    (240, "send", 1, 4, "wait-for-relay", 48),
    (258, "role", 6, 0),
    (315, "send", 4, 1, "restored", 48),
    (355, "mask", PAIR),
    (356, "role", 6, 1),
    (357, "role", 4, 1),
    (399, "send", 4, 6, "mobile-to-mobile", 48),
    (445, "mask", FULL),
    (473, "send", 6, 4, "direct-bulk", 512),
    (542, "mask", PAIR),
    (542, "send", 6, 4, "peer-lost", 48),
    (610, "send", 4, 6, "return-via-hub", 48),
    (625, "weak"),
    (655, "send", 2, 1, "weak-uplink", 48),
    # Near-simultaneous presses from two hidden application peers.
    (686, "send", 6, 1, "contended-watch", 48),
    (686, "send", 4, 1, "contended-heltec", 48),
    (756, "send", 4, 6, "with-weak", 48),
    (771, "stop-weak"),
    (788, "send", 6, 4, "after-weak", 48),
]
