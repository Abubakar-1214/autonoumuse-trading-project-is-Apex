"""Terms of trade: how the currency has actually moved with commodities, and how steadily.

Contract: apex/03_macro/09_terms_of_trade/CONTEXT.md

The research control is blunt: do not treat a commodity-price correlation as a
universal relationship. So this module does not assume one. It measures the
relationship in the data, then reports how much it moves around, because a beta
that flips sign every two years is not an exposure you can trade.

    monthly returns  of the currency against monthly returns of the commodity price
    rolling beta     fitted over a moving window, so its own history is visible
    regime spread    the range of betas across windows, reported as instability

A negative beta for the euro against oil is consistent with the euro area being a
net energy importer, but this module does not claim that mechanism: it has no trade
weights, so the association is labelled an association.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

STRONG = "strong"
MODERATE = "moderate"
WEAK = "weak"

POSITIVE = "positive"
NEGATIVE = "negative"
MIXED = "mixed"


@dataclass(frozen=True)
class TotSpec:
    window_months: int = 24
    min_observations: int = 60
    strong_beta: float = 0.5

    def to_dict(self):
        return {
            "window_months": self.window_months,
            "min_observations": self.min_observations,
            "strong_beta": self.strong_beta,
        }


def parse_levels(document_or_rows):
    """FRED document or ECB rows into [(period, level)] by month."""
    if isinstance(document_or_rows, dict):
        rows = []
        for observation in document_or_rows.get("observations", []):
            day = str(observation.get("date", ""))[:10]
            value = observation.get("value")
            if day and value not in (None, ""):
                rows.append((day[:7], float(value)))
        return sorted(rows)

    rows = []
    for line in str(document_or_rows).strip().splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            rows.append((parts[-2], float(parts[-1])))
        except ValueError:
            continue
    return sorted(rows)


def monthly_returns(levels):
    """Percent change month over month, which is what a beta is fitted on."""
    returns = {}
    for (previous_period, previous), (period, current) in zip(levels, levels[1:]):
        if previous:
            returns[period] = (current - previous) / previous * 100.0
    return returns


def align(currency_returns, commodity_returns):
    common = sorted(set(currency_returns) & set(commodity_returns))
    return [(month, currency_returns[month], commodity_returns[month]) for month in common]


def ols(xs, ys):
    if len(xs) < 3:
        return None
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / variance
    intercept = mean_y - slope * mean_x
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    return {
        "beta": round(slope, 4),
        "intercept": round(intercept, 4),
        "r_squared": round(1 - ss_res / ss_tot, 4) if ss_tot else None,
        "observations": len(xs),
    }


def rolling_beta(aligned, spec):
    """Beta over a moving window, so the relationship's own drift is visible."""
    betas = []
    for end in range(spec.window_months, len(aligned) + 1):
        window = aligned[end - spec.window_months : end]
        fit = ols([row[2] for row in window], [row[1] for row in window])
        if fit:
            betas.append({"month": window[-1][0], **fit})
    return betas


def stability(betas):
    if not betas:
        return {"windows": 0}
    values = [b["beta"] for b in betas]
    negative = sum(1 for v in values if v < 0)
    return {
        "windows": len(values),
        "min_beta": round(min(values), 3),
        "max_beta": round(max(values), 3),
        "mean_beta": round(statistics.fmean(values), 3),
        "stdev_beta": round(statistics.pstdev(values), 3),
        "share_negative": round(negative / len(values), 3),
        "sign_flips": sum(
            1 for a, b in zip(values, values[1:]) if (a < 0) != (b < 0)
        ),
        "regime_label": (
            MIXED
            if 0.2 < negative / len(values) < 0.8
            else NEGATIVE
            if negative / len(values) >= 0.8
            else POSITIVE
        ),
    }


def strength(beta, spec):
    size = abs(beta)
    if size >= spec.strong_beta:
        return STRONG
    if size >= spec.strong_beta / 2:
        return MODERATE
    return WEAK


def run(pair, currency_levels, commodity_levels, as_of, commodity_name="commodity", spec=None):
    spec = spec or TotSpec()
    currency_returns = monthly_returns(currency_levels)
    commodity_returns = monthly_returns(commodity_levels)
    aligned = align(currency_returns, commodity_returns)

    if len(aligned) < spec.min_observations:
        return {
            "pair": pair,
            "commodity": commodity_name,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(aligned)} overlapping months; {spec.min_observations} needed",
        }

    betas = rolling_beta(aligned, spec)
    latest = betas[-1] if betas else None
    regime = stability(betas)

    return {
        "pair": pair,
        "commodity": commodity_name,
        "as_of": str(as_of)[:10],
        "available": True,
        "months": len(aligned),
        "first_month": aligned[0][0],
        "last_month": aligned[-1][0],
        "full_sample_beta": ols([row[2] for row in aligned], [row[1] for row in aligned]),
        "latest_window_beta": latest,
        "strength": strength(latest["beta"], spec) if latest else None,
        "regime": regime,
        "spec": spec.to_dict(),
        "exposure": {
            "status": "association_only",
            "reason": (
                "trade weights and net import shares are not captured, so this is how the "
                "pair has moved with the commodity, not how exposed the economy is"
            ),
            "what_would_change_it": [
                "energy and commodity net import shares by value",
                "export concentration by destination",
                "futures curves for the commodity complex",
            ],
        },
        "limits": {
            "association_not_causation": "a fitted beta says nothing about why",
            "regime_dependence": "the rolling beta range shows how often this relationship changes",
            "single_commodity": "one commodity is not a terms-of-trade index",
        },
        "note": (
            "the beta is measured, its instability is measured, and the economic exposure "
            "behind it is marked as not captured"
        ),
    }
