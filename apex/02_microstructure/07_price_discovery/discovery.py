"""Price discovery: which venue moves first, and whether we can even say.

Contract: apex/02_microstructure/07_price_discovery/CONTEXT.md

Two pieces of machinery live here, both standard and both simple:

    lead_lag          cross-correlation of returns at lags -k..+k
    hasbrouck_share   simplified Gonzalo-Granger split of the common factor

The estimate is only meaningful when the inputs are: at least two **tradable**
venues, and intraday observations. Those are not stylistic preferences. A daily
fixing against a daily close cannot reveal who moved first — both are averages of
the same day — and a single venue has nothing to lead.

So the component checks its own preconditions and returns `insufficient_venues` or
`insufficient_resolution` instead of a number. Today that is the honest answer for
this book: gold has one venue, and the only independent EURUSD price is a daily
fixing. The machinery is written and tested so that the day a second intraday feed
lands, the answer arrives without new code.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

A_LEADS = "a_leads"
B_LEADS = "b_leads"
CONTEMPORANEOUS = "contemporaneous"
INSUFFICIENT_VENUES = "insufficient_venues"
INSUFFICIENT_RESOLUTION = "insufficient_resolution"
INSUFFICIENT_OBSERVATIONS = "insufficient_observations"

INTRADAY = "intraday"


@dataclass(frozen=True)
class DiscoverySpec:
    lags: int = 3
    min_observations: int = 100
    significance_sigma: float = 2.0

    def to_dict(self):
        return {
            "lags": self.lags,
            "min_observations": self.min_observations,
            "significance_sigma": self.significance_sigma,
        }


def returns_bps(values):
    return [
        (b - a) / a * 10000.0
        for a, b in zip(values, values[1:])
        if a
    ]


def correlation(xs, ys):
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x == 0 or var_y == 0:
        return None
    return cov / ((var_x**0.5) * (var_y**0.5))


def lead_lag(returns_a, returns_b, lags=3):
    """Positive lag means A leads: A's move today correlates with B's tomorrow."""
    table = {}
    for lag in range(-lags, lags + 1):
        if lag == 0:
            xs, ys = returns_a, returns_b
        elif lag > 0:
            xs, ys = returns_a[:-lag], returns_b[lag:]
        else:
            xs, ys = returns_a[-lag:], returns_b[:lag]
        value = correlation(xs, ys)
        table[lag] = None if value is None else round(value, 4)
    return table


def _ols_residuals(ys, xs):
    mean_y, mean_x = statistics.fmean(ys), statistics.fmean(xs)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        return None, None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / variance
    intercept = mean_y - slope * mean_x
    return [y - (intercept + slope * x) for x, y in zip(xs, ys)], slope


def hasbrouck_share(returns_a, returns_b, lags=1):
    """Share of the common factor's variance attributable to A and to B.

    A simplified Gonzalo-Granger decomposition: with only two series and no
    structural identification, the honest output is a share with bounds, not a
    point estimate. Values are clamped to [0, 1] and flagged when they land on the
    boundary, because a clamped number is a warning sign, not a result.
    """
    if len(returns_a) < 10 or len(returns_b) < 10:
        return None

    lagged_a = returns_a[:-lags]
    lagged_b = returns_b[:-lags]
    resid_a, _ = _ols_residuals(returns_a[lags:], lagged_a)
    resid_b, _ = _ols_residuals(returns_b[lags:], lagged_b)
    if not resid_a or not resid_b:
        return None

    var_a = statistics.pvariance(resid_a)
    var_b = statistics.pvariance(resid_b)
    if var_a + var_b == 0:
        return None

    share_a = var_a / (var_a + var_b)
    return {
        "a_share": round(min(1.0, max(0.0, share_a)), 4),
        "b_share": round(min(1.0, max(0.0, 1 - share_a)), 4),
        "clamped": share_a in (0.0, 1.0) or share_a > 1 or share_a < 0,
        "method": "simplified_gonzalo_granger",
        "note": "unidentified without intraday data; treat as bounds, not a measurement",
    }


def preconditions(pair, spec):
    problems = []
    if pair.get("tradable_venues", 0) < 2:
        problems.append(INSUFFICIENT_VENUES)
    if pair.get("resolution") != INTRADAY:
        problems.append(INSUFFICIENT_RESOLUTION)
    if len(pair.get("a_values", [])) - 1 < spec.min_observations:
        problems.append(INSUFFICIENT_OBSERVATIONS)
    return problems


def analyse(pair, spec=None):
    """Lead-lag for one pair, refusing to answer when the inputs cannot support it."""
    spec = spec or DiscoverySpec()
    problems = preconditions(pair, spec)

    base = {
        "pair": pair["pair"],
        "instrument": pair.get("instrument"),
        "resolution": pair.get("resolution"),
        "tradable_venues": pair.get("tradable_venues"),
        "observations": max(0, len(pair.get("a_values", [])) - 1),
        "a": pair.get("a"),
        "b": pair.get("b"),
    }

    if problems:
        return dict(base, verdict=problems[0], blockers=problems, lead_lag=None, share=None)

    returns_a = returns_bps(pair["a_values"])
    returns_b = returns_bps(pair["b_values"])
    table = lead_lag(returns_a, returns_b, spec.lags)

    usable = {lag: value for lag, value in table.items() if value is not None}
    if not usable:
        return dict(base, verdict=INSUFFICIENT_OBSERVATIONS, blockers=[], lead_lag=table, share=None)

    best_lag = max(usable, key=lambda lag: abs(usable[lag]))
    threshold = spec.significance_sigma / (len(returns_a) ** 0.5)
    significant = abs(usable[best_lag]) >= threshold and best_lag != 0

    if not significant:
        verdict = CONTEMPORANEOUS if best_lag == 0 else INSUFFICIENT_OBSERVATIONS
    else:
        verdict = A_LEADS if best_lag > 0 else B_LEADS

    return dict(
        base,
        verdict=verdict,
        blockers=[],
        best_lag=best_lag,
        best_correlation=usable[best_lag],
        significance_threshold=round(threshold, 4),
        lead_lag=table,
        share=hasbrouck_share(returns_a, returns_b),
    )


def run(pairs, spec=None):
    spec = spec or DiscoverySpec()
    results = [analyse(pair, spec) for pair in pairs]
    answered = [r for r in results if r["verdict"] in (A_LEADS, B_LEADS, CONTEMPORANEOUS)]
    return {
        "spec": spec.to_dict(),
        "pairs": results,
        "answered": len(answered),
        "blocked": len(results) - len(answered),
        "headline": (
            f"{len(answered)} of {len(results)} pairs could be scored"
            if results
            else "no pairs supplied"
        ),
        "what_this_needs": [
            "two tradable venues for the same instrument",
            "intraday observations from both (M1 preferred)",
            "at least 100 overlapping returns",
        ],
    }
