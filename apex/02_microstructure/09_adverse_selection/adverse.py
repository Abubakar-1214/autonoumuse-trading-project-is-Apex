"""Adverse selection: did the price move against the side that just got filled?

Contract: apex/02_microstructure/09_adverse_selection/CONTEXT.md

Two honest limits, stated before any number:

1. **There are no real fills here.** What exists is bars with a spread, so a fill
   is a *proxy*: assume the aggressor at every bar crosses the quote, paying half
   the spread. That is the pessimistic case for a maker, and it is what `fill_source`
   says on every score. Real fills replace this module's input, not its maths.
2. **M1 bars cannot see 1-second markouts.** The contract asks for 1s/10s/60s;
   from one-minute bars the shortest honest horizon is one minute. Sub-minute
   markouts need the tick path in `01_integrity/01_market_ingest`, so the horizons
   here are expressed in bars and every score carries `resolution: M1`.

The failure this guards against is calling a volatile day "toxic". A maker losing
2 bps on a day when every random direction moved 2 bps learned nothing. So the
markout is measured as **excess over the matched benchmark** — the mean signed move
of the same horizon over the same bars — and reported in units of that horizon's
own volatility, not in bare basis points.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timezone

UTC = timezone.utc

TOXIC = "toxic"
NEUTRAL = "neutral"
BENIGN = "benign"
INCONCLUSIVE = "inconclusive"

QUOTE_CROSS = "quote_cross_proxy"


@dataclass(frozen=True)
class MarkoutSpec:
    horizons: tuple = (1, 5, 15)
    point: float = 0.001
    min_samples: int = 20
    toxic_sigma: float = -0.25
    adverse_share_floor: float = 0.55

    def to_dict(self):
        return {
            "horizons_bars": list(self.horizons),
            "point": self.point,
            "min_samples": self.min_samples,
            "toxic_sigma": self.toxic_sigma,
            "adverse_share_floor": self.adverse_share_floor,
        }


def _dt(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def aggressor_side(bar):
    """Which side crossed the quote. Close near the high is a buyer."""
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    span = high - low
    if span <= 0:
        return 0
    position = (2 * close - high - low) / span
    if position > 0.0:
        return 1
    if position < 0.0:
        return -1
    return 0


def fills_from_bars(bars, spec):
    """One synthetic fill per bar where the quote-cross proxy has a side."""
    rows = []
    for bar in bars:
        side = aggressor_side(bar)
        if side == 0:
            continue
        mid = float(bar["close"])
        half_spread = int(bar["spread"]) * spec.point / 2.0
        rows.append(
            {
                "time": bar["time"],
                "side": side,
                "mid": mid,
                "fill": mid + side * half_spread,
                "half_spread": half_spread,
            }
        )
    return rows


def horizon_returns(bars, horizon):
    """Signed horizon return in bps for every bar, plus the means and the sigma."""
    closes = [float(b["close"]) for b in bars]
    times = [b["time"] for b in bars]
    returns = []
    for index in range(len(bars) - horizon):
        if times[index][:10] != times[index + horizon][:10]:
            continue
        returns.append((closes[index + horizon] - closes[index]) / closes[index] * 10000.0)
    if not returns:
        return {"n": 0}
    magnitudes = [abs(value) for value in returns]
    return {
        "n": len(returns),
        "mean_bps": statistics.fmean(returns),
        "sigma_bps": statistics.pstdev(magnitudes),
    }


def markouts(bars, spec, horizon):
    """Per-fill markout in bps, measured from the crossed price, not the mid."""
    fills = fills_from_bars(bars, spec)
    index_of = {bar["time"]: i for i, bar in enumerate(bars)}
    rows = []
    for fill in fills:
        index = index_of[fill["time"]]
        exit_index = index + horizon
        if exit_index >= len(bars):
            continue
        if bars[exit_index]["time"][:10] != fill["time"][:10]:
            continue
        exit_mid = float(bars[exit_index]["close"])
        gross = fill["side"] * (exit_mid - fill["fill"]) / fill["fill"] * 10000.0
        rows.append(
            {
                "time": fill["time"],
                "side": fill["side"],
                "fill": fill["fill"],
                "exit_mid": exit_mid,
                "markout_bps": round(gross, 4),
            }
        )
    return rows


def summarise(bars, spec=None):
    """Markout per horizon, scored against the matched benchmark."""
    spec = spec or MarkoutSpec()
    scores = []
    for horizon in spec.horizons:
        rows = markouts(bars, spec, horizon)
        benchmark = horizon_returns(bars, horizon)
        if not rows or benchmark["n"] == 0:
            scores.append(
                {
                    "horizon_bars": horizon,
                    "n": 0,
                    "verdict": INCONCLUSIVE,
                    "note": "no fills with that horizon in this sample",
                }
            )
            continue

        values = [r["markout_bps"] for r in rows]
        mean_markout = statistics.fmean(values)
        adverse_share = sum(1 for v in values if v < 0) / len(values)
        excess = mean_markout - benchmark["mean_bps"]
        sigma = benchmark["sigma_bps"] or 0.0
        in_sigma = round(excess / sigma, 3) if sigma else None

        if len(rows) < spec.min_samples:
            verdict = INCONCLUSIVE
        elif in_sigma is not None and in_sigma <= spec.toxic_sigma and adverse_share >= spec.adverse_share_floor:
            verdict = TOXIC
        elif excess >= 0:
            verdict = BENIGN
        else:
            verdict = NEUTRAL

        scores.append(
            {
                "horizon_bars": horizon,
                "n": len(rows),
                "mean_markout_bps": round(mean_markout, 4),
                "median_markout_bps": round(statistics.median(values), 4),
                "adverse_share": round(adverse_share, 3),
                "benchmark_mean_bps": round(benchmark["mean_bps"], 4),
                "benchmark_sigma_bps": round(sigma, 4),
                "excess_bps": round(excess, 4),
                "excess_in_sigma": in_sigma,
                "verdict": verdict,
            }
        )
    return scores


def sample_bias(bars, spec=None):
    """Guard against scoring only the fills that flattered the maker."""
    spec = spec or MarkoutSpec()
    fills = fills_from_bars(bars, spec)
    return {
        "bars": len(bars),
        "fills": len(fills),
        "coverage": round(len(fills) / len(bars), 3) if bars else None,
        "selection": "every bar with a non-zero aggressor proxy, unconditioned on outcome",
        "buys": sum(1 for f in fills if f["side"] > 0),
        "sells": sum(1 for f in fills if f["side"] < 0),
    }


def run(bars, instrument, spec=None):
    spec = spec or MarkoutSpec()
    scores = summarise(bars, spec)
    decided = [s for s in scores if s["verdict"] != INCONCLUSIVE]
    if not decided:
        overall = INCONCLUSIVE
    elif any(s["verdict"] == TOXIC for s in decided):
        overall = TOXIC
    elif all(s["verdict"] == BENIGN for s in decided):
        overall = BENIGN
    else:
        overall = NEUTRAL

    return {
        "instrument": instrument.upper(),
        "scope": "broker_only",
        "resolution": "M1",
        "fill_source": "quote_cross_proxy",
        "sub_minute_horizons": "not available from bars; needs the tick path",
        "spec": spec.to_dict(),
        "scores": scores,
        "overall": overall,
        "sample_bias": sample_bias(bars, spec),
        "note": (
            "markout is measured from the crossed price and scored as excess over the "
            "matched benchmark for the same horizon, never as a raw loss"
        ),
    }
