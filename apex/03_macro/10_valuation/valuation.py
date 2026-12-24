"""Long-run valuation: where EURUSD sits against prices, and against itself.

Contract: apex/03_macro/10_valuation/CONTEXT.md

Two models, both crude on purpose, and both reported instead of one hidden answer:

    relative_ppp      EURUSD implied by euro-area and US consumer prices since a base
    long_run_mean     where the rate sits inside its own multi-year range

They answer different questions. PPP asks "has the exchange rate kept up with
relative prices"; the mean asks "is this cheap by its own recent standards". When
they disagree, that disagreement is the output — a single fair-value number would
hide it.

The rule the research insists on, and this module enforces structurally: a
valuation gap is a one-to-three-year statement, never an entry signal. Every record
carries `horizon_years` and a `not_an_entry_signal` field.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

CHEAP = "cheap"
RICH = "rich"
FAIR = "fair"
UNAVAILABLE = "unavailable"

RELATIVE_PPP = "relative_ppp"
LONG_RUN_MEAN = "long_run_mean"


@dataclass(frozen=True)
class ValuationSpec:
    base_period: str = "2016-01"
    mean_window: int = 120
    cheap_pct: float = -5.0
    rich_pct: float = 5.0
    max_stale_days: int = 180
    horizon_years: tuple = (1, 3)

    def to_dict(self):
        return {
            "base_period": self.base_period,
            "mean_window": self.mean_window,
            "cheap_pct": self.cheap_pct,
            "rich_pct": self.rich_pct,
            "max_stale_days": self.max_stale_days,
            "horizon_years": list(self.horizon_years),
        }


def _age_days(period, as_of):
    """Days since the end of the valuation month, so a stale gap can say so."""
    from datetime import date, timedelta

    year, month = (int(part) for part in period.split("-")[:2])
    end = (date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)) - timedelta(days=1)
    return max(0, (date.fromisoformat(str(as_of)[:10]) - end).days)


def parse_periods(text):
    """ECB csvdata into [(period, value)] for the TIME_PERIOD/OBS_VALUE columns."""
    rows = []
    lines = [line for line in text.strip().splitlines() if line.strip()]
    for line in lines[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            rows.append((parts[-2], float(parts[-1])))
        except ValueError:
            continue
    rows.sort(key=lambda r: r[0])
    return rows


def align(fx_rows, domestic_prices, foreign_prices):
    """Keep only months where the rate and both price levels exist."""
    fx = dict(fx_rows)
    domestic = dict(domestic_prices)
    foreign = dict(foreign_prices)
    common = sorted(set(fx) & set(domestic) & set(foreign))
    return [(period, fx[period], domestic[period], foreign[period]) for period in common]


def relative_ppp(aligned, spec):
    """EURUSD implied by relative prices, and how far the market is from it."""
    base = next((row for row in aligned if row[0] == spec.base_period), None)
    if base is None:
        base = aligned[0] if aligned else None
    if base is None:
        return {"model": RELATIVE_PPP, "available": False, "reason": "no overlapping months"}

    base_period, base_fx, base_domestic, base_foreign = base
    rows = []
    for period, fx, domestic, foreign in aligned:
        implied = base_fx * (domestic / base_domestic) / (foreign / base_foreign)
        rows.append((period, fx, implied))

    if not rows:
        return {"model": RELATIVE_PPP, "available": False, "reason": "no months after the base"}

    period, fx, implied = rows[-1]
    return {
        "model": RELATIVE_PPP,
        "available": True,
        "base_period": base_period,
        "period": period,
        "actual": round(fx, 5),
        "implied_fair_value": round(implied, 5),
        "gap_pct": round((fx - implied) / implied * 100.0, 2),
        "means": "the currency is above (rich) or below (cheap) its relative-price path",
    }


def long_run_mean(aligned, spec):
    """Where the rate sits in its own window, in standard deviations."""
    if len(aligned) < 12:
        return {"model": LONG_RUN_MEAN, "available": False, "reason": "not enough history"}

    values = [row[1] for row in aligned][-spec.mean_window :]
    mean = statistics.fmean(values)
    sigma = statistics.pstdev(values)
    latest_period, latest = aligned[-1][0], aligned[-1][1]

    return {
        "model": LONG_RUN_MEAN,
        "available": True,
        "period": latest_period,
        "actual": round(latest, 5),
        "window": len(values),
        "mean": round(mean, 5),
        "sigma": round(sigma, 5),
        "z_score": round((latest - mean) / sigma, 2) if sigma else None,
        "gap_pct": round((latest - mean) / mean * 100.0, 2) if mean else None,
        "means": "the currency is above (rich) or below (cheap) its own multi-year average",
    }


def verdict(models, spec):
    """One label across the models that actually produced a gap."""
    gaps = [m["gap_pct"] for m in models if m.get("available")]
    if not gaps:
        return {"status": UNAVAILABLE, "reason": "no model produced a valuation gap"}

    average = statistics.fmean(gaps)
    if average <= spec.cheap_pct:
        status = CHEAP
    elif average >= spec.rich_pct:
        status = RICH
    else:
        status = FAIR

    signs = {1 if gap > 0 else -1 for gap in gaps if gap != 0}
    return {
        "status": status,
        "average_gap_pct": round(average, 2),
        "gap_range_pct": [round(min(gaps), 2), round(max(gaps), 2)],
        "models_agree": len(signs) <= 1,
        "models_used": len(gaps),
    }


def run(pair, fx_rows, domestic_prices, foreign_prices, as_of, spec=None):
    spec = spec or ValuationSpec()
    aligned = align(fx_rows, domestic_prices, foreign_prices)

    models = [
        relative_ppp(aligned, spec),
        long_run_mean(aligned, spec),
    ]

    last_month = aligned[-1][0] if aligned else None
    age = _age_days(last_month, as_of) if last_month else None

    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "months": len(aligned),
        "first_month": aligned[0][0] if aligned else None,
        "last_month": last_month,
        "staleness_days": age,
        "is_stale": bool(age is not None and age > spec.max_stale_days),
        "models": {model["model"]: model for model in models},
        "verdict": verdict(models, spec),
        "horizon_years": list(spec.horizon_years),
        "not_an_entry_signal": True,
        "spec": spec.to_dict(),
        "limits": {
            "horizon": (
                "valuation is a one-to-three-year statement; it says nothing about the next "
                "week and is not a timing signal"
            ),
            "consumer_prices": (
                "HICP and CPI are consumer prices, not tradeable-goods prices; traded-goods "
                "prices converge far faster than the index used here"
            ),
            "real_rate_differences": (
                "relative prices ignore interest-rate differentials, which can keep a currency "
                "away from PPP for years"
            ),
            "sample": "the base month is a choice; a different base gives a different fair value",
        },
        "note": (
            "two models, both reported; disagreement between them is part of the answer, "
            "not something to average away"
        )
        + (
            f". The valuation month ({last_month}) is {age} days old; a one-to-three-year "
            "statement tolerates that, an entry decision would not."
            if age is not None and age > spec.max_stale_days
            else ""
        ),
    }
