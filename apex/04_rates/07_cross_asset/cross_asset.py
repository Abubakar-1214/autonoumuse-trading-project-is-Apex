"""Cross-asset dependencies: EURUSD ke saath equities, credit, dollar, gold, rates.

Contract: apex/04_rates/07_cross_asset/CONTEXT.md

Yeh component sirf correlation nikal kar chhorta nahi. Har driver ke saath teen
cheezein report hoti hain:

    level      poore capture par correlation aur beta
    stability  rolling windows mein sign kitni baar badla
    regime     risk-off aur risk-on mahinon mein correlation

Wajah: EURUSD ka equity ke saath correlation waqt ke saath **palat** jata hai. Jo
number 57 mahinon par +0.4 dikhta hai, woh aakhri 12 mahinon mein −0.2 ho sakta hai,
aur us par trade lena ek regime ka undha lagana hai. Is liye verdict `usable` sirf tab
hai jab sign rolling windows ke kam az kam `stability_floor` hisse mein barqarar rahe
aur |r| `beta_floor` se ooper ho. Warna verdict `unstable` ya `regime_dependent` hai —
jo bhi sach hai.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

STABLE = "stable"
REGIME_DEPENDENT = "regime_dependent"
UNSTABLE = "unstable"
ABSENT = "absent"


@dataclass(frozen=True)
class CrossAssetSpec:
    window: int = 12
    strength_floor: float = 0.3
    stability_floor: float = 0.75

    def to_dict(self):
        return {
            "window": self.window,
            "strength_floor": self.strength_floor,
            "stability_floor": self.stability_floor,
        }


def returns(rows):
    out = {}
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous:
            out[rows[index][0]] = round((rows[index][1] / previous - 1.0) * 100.0, 4)
    return out


def align(series):
    """Only months present in every series — comparing different windows is a bug."""
    converted = {name: returns(rows) for name, rows in series.items() if rows}
    common = None
    for month_map in converted.values():
        months = set(month_map)
        common = months if common is None else (common & months)
    common = sorted(common or set())
    return {name: [month_map[month] for month in common] for name, month_map in converted.items()}, common


def pearson(xs, ys):
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    dx = [value - mean_x for value in xs]
    dy = [value - mean_y for value in ys]
    numerator = sum(a * b for a, b in zip(dx, dy))
    denominator = math.sqrt(sum(a * a for a in dx) * sum(b * b for b in dy))
    if denominator == 0:
        return None
    return round(numerator / denominator, 3)


def beta(dependent, driver):
    if len(dependent) < 3 or len(dependent) != len(driver):
        return None
    mean_d, mean_x = statistics.fmean(dependent), statistics.fmean(driver)
    dx = [value - mean_x for value in driver]
    variance = sum(value * value for value in dx)
    if variance == 0:
        return None
    covariance = sum((d - mean_d) * (x - mean_x) for d, x in zip(dependent, driver))
    return round(covariance / variance, 3)


def rolling_correlations(dependent, driver, window):
    out = []
    for end in range(window, len(dependent) + 1):
        value = pearson(dependent[end - window:end], driver[end - window:end])
        if value is not None:
            out.append(round(value, 3))
    return out


def stability(rolls):
    if not rolls:
        return {"windows": 0, "share_positive": None, "share_negative": None, "flips": None}
    positive = sum(1 for value in rolls if value > 0)
    flips = sum(1 for a, b in zip(rolls, rolls[1:]) if (a > 0) != (b > 0))
    return {
        "windows": len(rolls),
        "share_positive": round(positive / len(rolls), 2),
        "share_negative": round(1 - positive / len(rolls), 2),
        "flips": flips,
        "min": min(rolls),
        "max": max(rolls),
    }


def dependency(dependent_name, dependent, drivers, spec=None, stress_months=None, as_of=None):
    """Correlation, beta, rolling stability and regime split for each driver."""
    spec = spec or CrossAssetSpec()
    stress = set(stress_months or ())

    rows = []
    for name, driver_rows in drivers.items():
        aligned, months = align({"dependent": dependent, "driver": driver_rows})
        series = aligned["dependent"]
        driver = aligned["driver"]
        if len(series) < spec.window + 2:
            rows.append({"driver": name, "available": False, "reason": "overlap is too short"})
            continue

        overall = pearson(series, driver)
        rolls = rolling_correlations(series, driver, spec.window)
        stable = stability(rolls)
        stress_pairs = [
            (a, b) for month, a, b in zip(months, series, driver) if month in stress
        ]
        calm_pairs = [
            (a, b) for month, a, b in zip(months, series, driver) if stress and month not in stress
        ]
        regime_corr = {
            "risk_off": pearson([a for a, _ in stress_pairs], [b for _, b in stress_pairs]),
            "risk_on": pearson([a for a, _ in calm_pairs], [b for _, b in calm_pairs]),
        }

        strength = abs(overall) if overall is not None else 0.0
        share = max(stable["share_positive"] or 0.0, stable["share_negative"] or 0.0)
        if strength < spec.strength_floor:
            label = UNSTABLE
            why = f"|r| {strength:.2f} < {spec.strength_floor}"
        elif share < spec.stability_floor:
            label = REGIME_DEPENDENT
            why = f"rolling sign holds only {share:.0%} of windows"
        elif _signs_differ(regime_corr.get("risk_off"), regime_corr.get("risk_on")):
            label = REGIME_DEPENDENT
            why = "risk-off aur risk-on regimes mein sign mukhtalif"
        else:
            label = STABLE
            why = "sign rolling windows aur dono regimes mein barqarar"

        rows.append(
            {
                "driver": name,
                "available": True,
                "observations": len(months),
                "period": [months[0], months[-1]],
                "correlation": overall,
                "beta": beta(series, driver),
                "stability": stable,
                "regime_correlation": regime_corr,
                "label": label,
                "why": why,
            }
        )

    usable = [row for row in rows if row.get("available") and row["label"] == STABLE]
    own = returns(dependent)
    own_months = sorted(own)
    return {
        "pair": dependent_name,
        "as_of": str(as_of)[:10] if as_of else None,
        "available": bool(own_months),
        "observations": len(own_months),
        "period": [own_months[0], own_months[-1]] if own_months else None,
        "drivers": rows,
        "usable_drivers": [row["driver"] for row in usable],
        "spec": spec.to_dict(),
        "limits": {
            "monthly": "per-driver observations alag hain kyunke har source ka span alag hai",
            "error_bars": "monthly returns par correlation ka confidence interval chaura hai",
            "small_n": "n < 30 par |r| ko evidence nahi, hint samajhna",
            "regimes": "risk-off months VIX ke top quantile se tay hote hain, macro regime se nahi",
            "not_causal": "beta ek saath chalne ka naap hai, wajah ka nahi",
        },
    }


def _signs_differ(left, right):
    if left is None or right is None:
        return False
    return (left > 0) != (right > 0)
