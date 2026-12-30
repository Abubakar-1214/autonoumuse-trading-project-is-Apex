"""Frozen random-walk baseline: deterministic pseudo-random positions.

Its expected net edge per trade equals minus the mean round-trip cost.
"""


def positions(bars, instrument, horizon):
    state = (sum(ord(ch) for ch in instrument) * 131 + horizon * 17) % 2147483647 or 1
    out = []
    for _ in bars:
        state = (state * 1103515245 + 12345) % 2147483648
        r = state % 3
        out.append(1 if r == 0 else (-1 if r == 1 else 0))
    return out
