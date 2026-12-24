"""Yield curve: the slope, and what is moving the long end.

Contract: apex/04_rates/01_yield_curve/CONTEXT.md

The research control is one sentence long and worth the whole component: a nominal
yield rising is not automatically currency-positive. A 10-year yield at 4.93% built
from 2.78% real and 2.15% expected inflation is a different object from one built
from 1.5% real and 3.4% expected inflation, and the currency implications differ.

So every curve record carries three numbers rather than one:

    slope        10y - 2y, with the shape named (inverted / flat / normal / steep)
    level        the long yield itself
    driver       which half moved: real yield or inflation expectations

The decomposition is an accounting identity (nominal = real + breakeven), not a term
premium model. No ACM or Kim-Wright term premium is computed here, and the record
says so instead of implying otherwise.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

INVERTED = "inverted"
FLAT = "flat"
NORMAL = "normal"
STEEP = "steep"

REAL_YIELD = "real_yield"
INFLATION_EXPECTATIONS = "inflation_expectations"
MIXED = "mixed"
UNCHANGED = "unchanged"


@dataclass(frozen=True)
class CurveSpec:
    flat_below: float = 0.25
    steep_above: float = 1.0
    change_window: int = 3
    driver_floor_bps: float = 5.0

    def to_dict(self):
        return {
            "flat_below": self.flat_below,
            "steep_above": self.steep_above,
            "change_window": self.change_window,
            "driver_floor_bps": self.driver_floor_bps,
        }


def parse_levels(source):
    """ECB csvdata text or a FRED document into [(period, level)], oldest first."""
    if isinstance(source, dict):
        rows = []
        for observation in source.get("observations", []):
            day = str(observation.get("date", ""))[:10]
            value = observation.get("value")
            if not day or value in (None, "", "."):
                continue
            try:
                rows.append((day[:7], float(value)))
            except (TypeError, ValueError):
                continue
        return sorted(rows)

    rows = []
    for line in str(source).strip().splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            rows.append((parts[-2], float(parts[-1])))
        except ValueError:
            continue
    return sorted(rows)


def latest(rows):
    return rows[-1][1] if rows else None


def change(rows, window):
    if len(rows) <= window:
        return None
    return round((rows[-1][1] - rows[-1 - window][1]) * 100.0, 1)


def shape(slope_value, spec=None):
    spec = spec or CurveSpec()
    if slope_value is None:
        return None
    if slope_value < 0:
        return INVERTED
    if slope_value < spec.flat_below:
        return FLAT
    if slope_value > spec.steep_above:
        return STEEP
    return NORMAL


def decompose(nominal, real, breakeven):
    """Nominal = real + breakeven. The residual shows how good the identity is."""
    if None in (nominal, real, breakeven):
        return {"available": False, "reason": "one of nominal, real or breakeven is missing"}
    return {
        "available": True,
        "nominal": nominal,
        "real": real,
        "breakeven": breakeven,
        "residual": round(nominal - (real + breakeven), 4),
        "note": "an accounting identity, not a term-premium model",
    }


def driver(nominal_change, real_change, breakeven_change, spec=None):
    """Which half moved. A breakeven-led rise is not the same signal as a real one."""
    spec = spec or CurveSpec()
    if None in (nominal_change, real_change, breakeven_change):
        return {"label": UNCHANGED, "reason": "not enough history to attribute the change"}

    if abs(nominal_change) < spec.driver_floor_bps:
        return {
            "label": UNCHANGED,
            "nominal_change_bps": nominal_change,
            "real_change_bps": real_change,
            "breakeven_change_bps": breakeven_change,
        }

    if abs(real_change) >= 2 * abs(breakeven_change):
        label = REAL_YIELD
    elif abs(breakeven_change) >= 2 * abs(real_change):
        label = INFLATION_EXPECTATIONS
    else:
        label = MIXED

    return {
        "label": label,
        "nominal_change_bps": nominal_change,
        "real_change_bps": real_change,
        "breakeven_change_bps": breakeven_change,
        "why": (
            "real yields moved at least twice as much as breakevens"
            if label == REAL_YIELD
            else "breakevens moved at least twice as much as real yields"
            if label == INFLATION_EXPECTATIONS
            else "both halves moved by comparable amounts"
        ),
    }


def curve_state(currency, long_rows, short_rows, as_of, nominal_rows=None, real_rows=None,
                breakeven_rows=None, spec=None):
    spec = spec or CurveSpec()
    long_level, short_level = latest(long_rows), latest(short_rows)
    if long_level is None or short_level is None:
        return {"currency": currency, "available": False, "reason": "missing a yield series"}

    long_level = round(long_level, 3)
    short_level = round(short_level, 3)
    slope_value = round(long_level - short_level, 3)
    report = {
        "currency": currency,
        "as_of": str(as_of)[:10],
        "available": True,
        "period": long_rows[-1][0],
        "long_yield": long_level,
        "short_yield": short_level,
        "slope": slope_value,
        "shape": shape(slope_value, spec),
        "long_change_bps": change(long_rows, spec.change_window),
        "short_change_bps": change(short_rows, spec.change_window),
        "spec": spec.to_dict(),
        "limits": {
            "term_premium": "no ACM or Kim-Wright term premium is computed; the split is an identity",
            "curve_source": "government yields, not OIS; they carry credit and liquidity premium",
        },
    }

    if nominal_rows and real_rows and breakeven_rows:
        report["decomposition"] = decompose(
            latest(nominal_rows), latest(real_rows), latest(breakeven_rows)
        )
        report["driver"] = driver(
            change(nominal_rows, spec.change_window),
            change(real_rows, spec.change_window),
            change(breakeven_rows, spec.change_window),
            spec,
        )
    else:
        report["decomposition"] = {"available": False, "reason": "no real/breakeven capture for this currency"}
        report["driver"] = {"label": UNCHANGED, "reason": "not captured"}

    return report


def relative(left, right):
    """Two curves side by side: the yield differential is the FX-relevant number."""
    if right is None or not left.get("available") or not right.get("available"):
        return {"available": False, "reason": "two comparable curves are needed"}
    return {
        "available": True,
        "left": left["currency"],
        "right": right["currency"],
        "left_long_yield": left["long_yield"],
        "right_long_yield": right["long_yield"],
        "long_differential": round(left["long_yield"] - right["long_yield"], 3),
        "left_slope": left["slope"],
        "right_slope": right["slope"],
        "slope_difference": round(left["slope"] - right["slope"], 3),
        "caveat": (
            "US Treasuries and AAA euro-area yields differ in credit and liquidity, "
            "so the differential is not a clean rate spread"
        ),
    }


def summarise_left_right(reports):
    longs = [r["long_yield"] for r in reports if r.get("available")]
    return round(statistics.fmean(longs), 3) if longs else None
