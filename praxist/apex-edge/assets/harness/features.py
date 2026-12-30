"""Small stdlib-only causal feature helpers for candidate strategies.

Every helper returns a list aligned with the input and only uses data up to and
including index i, so features can be consumed online.
"""
from __future__ import annotations


def _window_mean(values, start, end):
    chunk = values[start:end]
    return sum(chunk) / len(chunk)


def sma(values, window):
    out = [None] * len(values)
    for i in range(window - 1, len(values)):
        out[i] = _window_mean(values, i - window + 1, i + 1)
    return out


def roc(values, window):
    out = [None] * len(values)
    for i in range(window, len(values)):
        prev = values[i - window]
        if prev:
            out[i] = values[i] / prev - 1.0
    return out


def rolling_std(values, window):
    out = [None] * len(values)
    for i in range(window - 1, len(values)):
        chunk = values[i - window + 1 : i + 1]
        m = sum(chunk) / len(chunk)
        var = sum((v - m) ** 2 for v in chunk) / len(chunk)
        out[i] = var ** 0.5
    return out


def zscore(values, window):
    out = [None] * len(values)
    for i in range(window - 1, len(values)):
        chunk = values[i - window + 1 : i + 1]
        m = sum(chunk) / len(chunk)
        var = sum((v - m) ** 2 for v in chunk) / len(chunk)
        sd = var ** 0.5
        out[i] = (values[i] - m) / sd if sd > 0 else 0.0
    return out


def atr(bars, window=14):
    """Wilder-style average true range over close/high/low."""
    out = [None] * len(bars)
    tr = []
    for i, b in enumerate(bars):
        if i == 0:
            tr.append(b["high"] - b["low"])
        else:
            prev_close = bars[i - 1]["close"]
            tr.append(max(b["high"] - b["low"], abs(b["high"] - prev_close), abs(b["low"] - prev_close)))
        if i >= window - 1:
            out[i] = sum(tr[i - window + 1 : i + 1]) / window
    return out


def rolling_max(values, window):
    out = [None] * len(values)
    for i in range(window - 1, len(values)):
        out[i] = max(values[i - window + 1 : i + 1])
    return out


def rolling_min(values, window):
    out = [None] * len(values)
    for i in range(window - 1, len(values)):
        out[i] = min(values[i - window + 1 : i + 1])
    return out
