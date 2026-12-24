"""Depth resilience: what the quote did after it got thin.

Contract: apex/02_microstructure/06_depth_resilience/CONTEXT.md

The contract asks for order-book depth, and this broker does not publish it. On
2026-12-18, with the market open, `mt5.market_book_add("XAUUSDm")` returned False
and `market_book_get` returned nothing, on gold and on EURUSD. So there is no DOM
to measure resilience from.

What the feed does publish is the quote, at tick resolution, and that answers a
narrower version of the same question: when liquidity thinned and the spread blew
out, how long did it take to come back? A market that recovers in 400ms is deep.
One that stays wide for a minute is not, and no amount of it looking normal on a
one-minute bar tells you that.

    widening   spread > factor x its own median
    recovery   time from the widening until spread <= median again
    resilience share of widenings that recovered, and how fast

Bar-level data cannot see any of this, which is why this component runs on ticks.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

TICKS = "ticks"
BARS = "bars"


@dataclass(frozen=True)
class ResilienceSpec:
    widen_factor: float = 3.0
    stale_seconds: float = 5.0
    recovery_target_fraction: float = 1.0

    def to_dict(self):
        return {
            "widen_factor": self.widen_factor,
            "stale_seconds": self.stale_seconds,
            "recovery_target_fraction": self.recovery_target_fraction,
        }


def spread_points(tick, point):
    if point <= 0:
        return 0.0
    return (tick["ask"] - tick["bid"]) / point


def series(ticks, point):
    """Tick rows with their spread in points, in time order."""
    rows = []
    for tick in sorted(ticks, key=lambda t: t["ms"]):
        rows.append(
            {
                "ms": int(tick["ms"]),
                "bid": float(tick["bid"]),
                "ask": float(tick["ask"]),
                "spread": round(spread_points(tick, point), 3),
            }
        )
    return rows


def widenings(rows, spec=None):
    """Episodes above the widening threshold, each with its recovery time."""
    spec = spec or ResilienceSpec()
    if not rows:
        return {"median_spread": None, "threshold": None, "episodes": []}

    median = statistics.median(r["spread"] for r in rows)
    threshold = median * spec.widen_factor

    episodes = []
    index = 0
    while index < len(rows):
        if rows[index]["spread"] <= threshold:
            index += 1
            continue

        start = index
        peak = rows[index]["spread"]
        while index < len(rows) and rows[index]["spread"] > threshold:
            peak = max(peak, rows[index]["spread"])
            index += 1

        recovered_at = None
        cursor = index
        while cursor < len(rows):
            if rows[cursor]["spread"] <= median:
                recovered_at = cursor
                break
            cursor += 1

        episodes.append(
            {
                "start_ms": rows[start]["ms"],
                "ticks_in_episode": index - start,
                "peak_spread": round(peak, 3),
                "peak_multiple": round(peak / median, 2) if median else None,
                "recovered": recovered_at is not None,
                "recovery_ms": (rows[recovered_at]["ms"] - rows[start]["ms"]) if recovered_at is not None else None,
            }
        )

    return {"median_spread": round(median, 3), "threshold": round(threshold, 3), "episodes": episodes}


def quote_gaps(rows, spec=None):
    """Tick intervals. Long silences are thin liquidity, not a slow tape."""
    spec = spec or ResilienceSpec()
    if len(rows) < 2:
        return {"ticks": len(rows), "p95_ms": None, "max_ms": None, "stale_episodes": 0}

    gaps = [b["ms"] - a["ms"] for a, b in zip(rows, rows[1:])]
    ordered = sorted(gaps)
    stale = [g for g in gaps if g >= spec.stale_seconds * 1000]
    return {
        "ticks": len(rows),
        "median_ms": int(statistics.median(gaps)),
        "p95_ms": int(ordered[int(0.95 * (len(ordered) - 1))]),
        "max_ms": int(max(gaps)),
        "stale_episodes": len(stale),
        "stale_share": round(len(stale) / len(gaps), 4),
    }


def resilience(rows, spec=None):
    """One score, built from parts a reader can check separately."""
    spec = spec or ResilienceSpec()
    widen = widenings(rows, spec)
    gaps = quote_gaps(rows, spec)
    episodes = widen["episodes"]

    if not episodes:
        recovered_share = 1.0
        median_recovery = 0
    else:
        recovered_share = sum(1 for e in episodes if e["recovered"]) / len(episodes)
        times = [e["recovery_ms"] for e in episodes if e["recovered"]]
        median_recovery = int(statistics.median(times)) if times else None

    speed = 0.0
    if median_recovery is not None:
        speed = max(0.0, 1.0 - min(median_recovery, 60000) / 60000.0)
    staleness = max(0.0, 1.0 - (gaps.get("stale_share") or 0.0) * 10)

    score = round(0.5 * recovered_share + 0.3 * speed + 0.2 * staleness, 3)

    if not episodes:
        verdict = "untested"
        caveat = (
            "no widening above the threshold occurred in this window, so recovery is "
            "unmeasured — not perfect. A window without a stress is not a passing grade"
        )
    elif recovered_share == 1.0 and (median_recovery or 0) <= 2000:
        verdict = "resilient"
        caveat = "every widening recovered quickly inside this window"
    elif recovered_share < 1.0:
        verdict = "fragile"
        caveat = "at least one widening did not recover to the median inside the window"
    else:
        verdict = "slow_recovery"
        caveat = "widenings recovered, but not quickly"

    return {
        "verdict": verdict,
        "caveat": caveat,
        "median_spread_points": widen["median_spread"],
        "widen_threshold_points": widen["threshold"],
        "episodes": len(episodes),
        "recovered_share": round(recovered_share, 3),
        "median_recovery_ms": median_recovery,
        "worst_episode": max(episodes, key=lambda e: e["peak_multiple"] or 0) if episodes else None,
        "gaps": gaps,
        "resilience_score": score,
        "score_basis": (
            "0.5 x recovered share + 0.3 x recovery speed + 0.2 x freshness; "
            "every part is reported so the score can be argued with"
        ),
    }


def run(captures, symbols, point_map, spec=None):
    """Whole component over the tick captures available."""
    spec = spec or ResilienceSpec()
    reports = []
    for symbol in symbols:
        ticks = captures.get(symbol)
        if not ticks:
            reports.append(
                {
                    "symbol": symbol,
                    "ticks": 0,
                    "verdict": "no_tick_capture",
                    "note": "nothing to measure without ticks",
                }
            )
            continue
        rows = series(ticks, point_map.get(symbol, 0.001))
        report = resilience(rows, spec)
        reports.append(dict({"symbol": symbol, "ticks": len(rows)}, **report))

    measured = [r for r in reports if r.get("verdict") in ("resilient", "fragile", "slow_recovery")]
    base = {
        "resolution": TICKS,
        "depth_available": False,
        "measured_symbols": len(measured),
        "untested_symbols": len([r for r in reports if r.get("verdict") == "untested"]),
    }

    return dict(
        base,
        depth_evidence=(
            "mt5.market_book_add returned False for XAUUSDm and EURUSDm on 2026-12-18 "
            "with the market open, so no order-book depth exists to measure"
        ),
        spec=spec.to_dict(),
        symbols=reports,
        limits={
            "order_book": "not published by this broker; depth and queue position are unobservable",
            "what_is_proxy": "spread recovery and quote freshness stand in for resilience, not for depth",
            "tick_history": "shallow; a 45-minute range returned 'Invalid arguments' while 15 minutes succeeded",
        },
        note=(
            "resilience is measured from how fast the quote recovers after it thins; "
            "the depth behind that quote stays unknown"
        ),
    )
