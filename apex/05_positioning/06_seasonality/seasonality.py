"""Seasonality — patterns ko statistically test karna, dhoondhna nahi.

Contract: apex/05_positioning/06_seasonality/CONTEXT.md

Calendar patterns ka masla yeh hai ke **60+ patterns test karne par kuch na kuch significant
nikal aata hai** — aur woh sab ke sab bhi. Is component mein teen filters hain, aur pattern
sirf tab edge kehlata hai jab teeno se guzre:

    corrected threshold  Bonferroni: p < alpha / tests  (60 tests par p < 0.00083)
    walk-forward         pehle aadhe aur doosre aadhe sample mein same sign
    cost                 effect spread se bara ho

Yeh filters lagane se nateeja aksar "koi edge nahi" hota hai — aur wohi sach hota hai.
Doosri taraf, jo pattern teeno se guzre woh likhne ke qabil hai, aur uska p-value,
per-bucket n aur dono halves ka number saath jata hai taake koi bhi dobara check kar sake.

Returns trading-week series par hain (Friday se Friday), is liye weekend ka gap har hafte
mein same tarah shamil hai. Weekday bucket ke liye daily returns liye jate hain.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date

PERSISTENT = "persistent_edge"
IN_SAMPLE = "in_sample_only"
INSIGNIFICANT = "insignificant"
BELOW_COST = "below_cost"


@dataclass(frozen=True)
class SeasonalitySpec:
    alpha: float = 0.05
    min_observations: int = 30
    cost_bp: dict = None  # instrument -> one-round-trip cost in bp

    def to_dict(self):
        return {
            "alpha": self.alpha,
            "min_observations": self.min_observations,
            "cost_bp": self.cost_bp,
        }


DEFAULT_COST_BP = {"EURUSD": 1.0, "XAUUSD": 1.5}


def daily_returns(bars):
    """[(date, log return)] from daily bars, oldest first."""
    rows = []
    previous = None
    for bar in bars:
        close = bar.get("close")
        day = str(bar.get("time", ""))[:10]
        if not close or not day:
            continue
        if previous:
            rows.append((day, math.log(close / previous)))
        previous = close
    return rows


def bucket_of(day, family):
    """Pattern family ke hisaab se bucket name."""
    try:
        current = date.fromisoformat(day)
    except ValueError:
        return None
    if family == "weekday":
        return current.strftime("%a")
    if family == "month":
        return f"M{current.month:02d}"
    if family == "quarter":
        return f"Q{(current.month - 1) // 3 + 1}"
    if family == "month_end":
        return "last_3_days" if current.day >= 28 else "rest"
    return None


def z_score(values):
    if len(values) < 3:
        return None
    sigma = statistics.stdev(values)
    if sigma <= 0:
        return None
    return statistics.fmean(values) / (sigma / math.sqrt(len(values)))


def two_sided_p(z):
    if z is None:
        return None
    return math.erfc(abs(z) / math.sqrt(2.0))


def bucket_stats(returns, family, spec):
    groups = {}
    for day, value in returns:
        name = bucket_of(day, family)
        if name:
            groups.setdefault(name, []).append(value)
    rows = []
    for name, values in sorted(groups.items()):
        z = z_score(values)
        rows.append(
            {
                "family": family,
                "bucket": name,
                "observations": len(values),
                "mean_bp": round(statistics.fmean(values) * 10000.0, 3),
                "z": round(z, 2) if z is not None else None,
                "p": round(two_sided_p(z), 5) if z is not None else None,
            }
        )
    return rows


def walk_forward(values_by_bucket, returns, family, spec):
    """Same sign in both halves — aur dono halves mein kam az kam min_observations/2."""
    midpoint = len(returns) // 2
    first = {day: value for day, value in returns[:midpoint]}
    second = {day: value for day, value in returns[midpoint:]}
    out = {}
    for bucket in values_by_bucket:
        halves = []
        for half in (first, second):
            values = [value for day, value in half.items() if bucket_of(day, family) == bucket]
            halves.append(statistics.fmean(values) * 10000.0 if len(values) >= 5 else None)
        both = None not in halves
        same_sign = both and (halves[0] > 0) == (halves[1] > 0)
        out[bucket] = {
            "first_half_bp": round(halves[0], 3) if halves[0] is not None else None,
            "second_half_bp": round(halves[1], 3) if halves[1] is not None else None,
            "same_sign": bool(same_sign),
        }
    return out


def seasonality_state(instrument, bars, as_of, spec=None):
    spec = spec or SeasonalitySpec()
    returns = daily_returns(bars)
    if len(returns) < spec.min_observations * 2:
        return {
            "instrument": instrument,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(returns)} daily returns; {spec.min_observations * 2} needed",
        }

    families = ("weekday", "month", "quarter", "month_end")
    rows = []
    for family in families:
        rows.extend(bucket_stats(returns, family, spec))

    tests = len(rows)
    threshold = spec.alpha / tests if tests else spec.alpha
    cost = (spec.cost_bp or DEFAULT_COST_BP).get(instrument, 1.0)

    for family in families:
        buckets = {row["bucket"]: row for row in rows if row["family"] == family}
        halves = walk_forward(buckets, returns, family, spec)
        for bucket, row in buckets.items():
            walk = halves.get(bucket, {})
            row["first_half_bp"] = walk.get("first_half_bp")
            row["second_half_bp"] = walk.get("second_half_bp")
            row["same_sign"] = walk.get("same_sign")
            p = row["p"]
            if p is None or row["observations"] < spec.min_observations:
                row["verdict"] = INSIGNIFICANT
            elif p >= threshold:
                row["verdict"] = INSIGNIFICANT
            elif not row["same_sign"]:
                row["verdict"] = IN_SAMPLE
            elif abs(row["mean_bp"]) <= cost:
                row["verdict"] = BELOW_COST
            else:
                row["verdict"] = PERSISTENT

    edges = [row for row in rows if row["verdict"] == PERSISTENT]
    return {
        "instrument": instrument,
        "as_of": str(as_of)[:10],
        "available": True,
        "observations": len(returns),
        "period": [returns[0][0], returns[-1][0]],
        "tests": tests,
        "corrected_threshold": round(threshold, 6),
        "cost_bp": cost,
        "patterns": rows,
        "edges_found": [
            {"family": row["family"], "bucket": row["bucket"], "mean_bp": row["mean_bp"]}
            for row in edges
        ],
        "spec": spec.to_dict(),
        "limits": {
            "multiple_testing": f"{tests} comparisons; Bonferroni threshold p < {threshold:.5f}",
            "walk_forward": "sample do hisson mein; dono mein same sign lazmi",
            "cost": f"effect {cost}bp se bara hona chahiye (ek round trip, spread-based)",
            "not_a_finding": "jo pattern filters se nahi guzra woh `insignificant` hai, chhupaya nahi gaya",
        },
    }
