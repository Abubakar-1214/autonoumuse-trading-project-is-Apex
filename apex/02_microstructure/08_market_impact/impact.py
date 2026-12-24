"""Market impact: what an order of a given size is expected to move the price.

Contract: apex/02_microstructure/08_market_impact/CONTEXT.md

The contract asks for fills, and there are no fills yet — no trade has been placed.
Rather than invent them, this calibrates on the only thing the data actually has:
the relationship between how much volume went through a bar and how far the price
moved in it. That is the square-root law, and it is measured here, not assumed:

    impact_bps = Y * sigma_bps * sqrt(participation)

`participation` is the order's share of a typical bar's volume, so the curve lives
in participation space and never pretends to convert lots into ticks. Without an
average trade size, lots -> participation is not identifiable, and a number
invented for it would be worse than no number.

What this cannot give you, and says so:

- real implementation shortfall from your own fills (needs fills)
- the permanent/temporary split (not identifiable from bars)
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timezone

UTC = timezone.utc

BAR_VOLUME_PROXY = "bar_volume_proxy"

SIZE_BUCKETS = (0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0)


@dataclass(frozen=True)
class ImpactSpec:
    buckets: tuple = SIZE_BUCKETS
    min_bars: int = 30

    def to_dict(self):
        return {"buckets": list(self.buckets), "min_bars": self.min_bars}


def _returns_bps(bars):
    """Close-to-close returns in bps, within one day."""
    rows = []
    for previous, current in zip(bars, bars[1:]):
        if previous["time"][:10] != current["time"][:10]:
            continue
        left, right = float(previous["close"]), float(current["close"])
        if left == 0:
            continue
        rows.append((current["time"], (right - left) / left * 10000.0))
    return rows


def bar_stats(bars):
    """Per-bar move and participation against the median bar's volume."""
    volumes = [int(b.get("tick_volume") or 0) for b in bars]
    typical = statistics.median(volumes) if volumes else 0
    if typical <= 0:
        return {"typical_volume": 0, "rows": []}

    moves = dict(_returns_bps(bars))
    rows = []
    for bar in bars:
        if bar["time"] not in moves:
            continue
        rows.append(
            {
                "time": bar["time"],
                "return_bps": moves[bar["time"]],
                "volume": int(bar.get("tick_volume") or 0),
                "participation": round(int(bar.get("tick_volume") or 0) / typical, 4),
            }
        )
    return {"typical_volume": typical, "rows": rows}


def calibrate(bars):
    """Fit Y from the bars themselves and report the spread of the fit."""
    stats = bar_stats(bars)
    rows = stats["rows"]
    if len(rows) < 10:
        return None

    sigma = statistics.pstdev([r["return_bps"] for r in rows])
    if sigma <= 0:
        return None

    estimates = []
    for row in rows:
        participation = row["participation"]
        if participation <= 0:
            continue
        denominator = sigma * (participation**0.5)
        if denominator <= 0:
            continue
        estimates.append(abs(row["return_bps"]) / denominator)

    if not estimates:
        return None
    estimates.sort()
    return {
        "Y": round(statistics.median(estimates), 4),
        "Y_low": round(estimates[int(0.25 * (len(estimates) - 1))], 4),
        "Y_high": round(estimates[int(0.75 * (len(estimates) - 1))], 4),
        "sigma_bps": round(sigma, 4),
        "typical_volume": stats["typical_volume"],
        "bars": len(estimates),
    }


def kyle_lambda(bars):
    """Signed price response per unit of signed volume, with its R squared."""
    stats = bar_stats(bars)
    rows = stats["rows"]
    if len(rows) < 10:
        return None

    closes = {bar["time"]: float(bar["close"]) for bar in bars}
    signed = []
    previous_close = None
    for bar in bars:
        close = float(bar["close"])
        direction = 0
        if previous_close is not None:
            direction = 1 if close > previous_close else -1 if close < previous_close else 0
        previous_close = close
        if direction:
            signed.append((bar["time"], direction * int(bar.get("tick_volume") or 0)))

    signed_by_time = dict(signed)
    pairs = [
        (signed_by_time[row["time"]], row["return_bps"])
        for row in rows
        if row["time"] in signed_by_time
    ]
    if len(pairs) < 10:
        return None

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        return None

    slope = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / variance
    predicted = [mean_y + slope * (x - mean_x) for x in xs]
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, predicted))
    ss_tot = sum((y - mean_y) ** 2 for y in ys)

    return {
        "lambda_bps_per_tick": round(slope * 1000.0, 8),
        "lambda_bps_per_tick_1k": round(slope * 1000.0 * 1000.0, 4),
        "r_squared": round(1 - ss_res / ss_tot, 4) if ss_tot else None,
        "samples": len(pairs),
        "units": "bps per 1000 ticks of signed volume",
    }


def curve(bars, spec=None):
    """Impact per size bucket, with the fit's own spread as the band."""
    spec = spec or ImpactSpec()
    fit = calibrate(bars)
    if fit is None:
        return {"calibrated": False, "reason": "not enough bars or zero volatility"}

    buckets = []
    for participation in spec.buckets:
        point = fit["Y"] * fit["sigma_bps"] * (participation**0.5)
        buckets.append(
            {
                "participation": participation,
                "expected_impact_bps": round(point, 4),
                "band_low_bps": round(fit["Y_low"] * fit["sigma_bps"] * (participation**0.5), 4),
                "band_high_bps": round(fit["Y_high"] * fit["sigma_bps"] * (participation**0.5), 4),
            }
        )

    return {
        "calibrated": True,
        "model": "sqrt_law",
        "Y": fit["Y"],
        "Y_band": [fit["Y_low"], fit["Y_high"]],
        "sigma_bps": fit["sigma_bps"],
        "typical_volume": fit["typical_volume"],
        "calibration_bars": fit["bars"],
        "buckets": buckets,
    }


def impact_for_participation(bars, participation, spec=None):
    """One number for one order size, with the band attached."""
    table = curve(bars, spec)
    if not table["calibrated"]:
        return table
    point = table["Y"] * table["sigma_bps"] * (participation**0.5)
    return {
        "participation": participation,
        "expected_impact_bps": round(point, 4),
        "band_low_bps": round(table["Y_band"][0] * table["sigma_bps"] * (participation**0.5), 4),
        "band_high_bps": round(table["Y_band"][1] * table["sigma_bps"] * (participation**0.5), 4),
    }


def spread_crossover(bars, cost_bps, spec=None):
    """The size at which your own impact stops being smaller than the spread.

    Below this participation the spread is what a trade costs; above it, the trade
    is what it costs. It is the single most useful line on the curve.
    """
    table = curve(bars, spec)
    if not table["calibrated"]:
        return table
    per_unit = table["Y"] * table["sigma_bps"]
    if per_unit <= 0:
        return None
    participation = (cost_bps / per_unit) ** 2
    return {
        "cost_bps": round(cost_bps, 4),
        "participation": round(participation, 4),
        "impact_at_crossover_bps": round(per_unit * (participation**0.5), 4),
        "meaning": (
            "below this share of a median bar's volume the spread dominates; "
            "above it, own impact does"
        ),
    }


def run(bars, instrument, spec=None):
    spec = spec or ImpactSpec()
    table = curve(bars, spec)
    lambda_estimate = kyle_lambda(bars)

    return {
        "instrument": instrument.upper(),
        "scope": "broker_only",
        "calibration_source": BAR_VOLUME_PROXY,
        "volume_basis": "broker tick count, not market volume",
        "spec": spec.to_dict(),
        "curve": table,
        "kyle_lambda": lambda_estimate,
        "spread_crossover": spread_crossover(bars, 0.549, spec),
        "limits": {
            "lots_to_participation": "not identifiable without an average trade size",
            "permanent_vs_temporary": "not identifiable from bars",
            "own_fills": "none yet; forecast error unmeasured until the first trade",
        },
        "note": (
            "impact is a square-root law calibrated on bar volume, reported in "
            "participation space; it is a prior until real fills exist"
        ),
    }
