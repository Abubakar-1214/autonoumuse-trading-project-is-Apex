"""Test candidate: 63-bar ROC momentum sign, gated by |z| >= 0.5 (APEX 06.04 style)."""
from assets.harness.features import roc, zscore


def positions(bars, instrument, horizon):
    close = [b["close"] for b in bars]
    z = zscore(close, 63)
    r = roc(close, 63)
    out = []
    for i in range(len(bars)):
        if z[i] is None or r[i] is None:
            out.append(0)
        elif z[i] >= 0.5:
            out.append(1)
        elif z[i] <= -0.5:
            out.append(-1)
        else:
            out.append(0)
    return out
