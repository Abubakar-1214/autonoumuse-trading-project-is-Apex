"""Macro state: what each indicator says, and how old that sentence is.

Contract: apex/03_macro/01_macro_state/CONTEXT.md

Macro data does not arrive together, and the failure this module exists to prevent
is pretending it does. On 2026-12-18 the euro area had unemployment through
October 2026, GDP through 2026-Q1, and inflation through December 2025 — a year
old. Averaging those into one "euro area score" would produce a confident number
assembled from three different eras.

So the state is a set of dimensions, each carrying its own `as_of`,
`staleness_days` and confidence, and a dimension that is too old reports
`stale` rather than a level. There is also no single-currency verdict: a currency
is only rich or cheap against another, so without a second currency the module says
`relative_view: unavailable` instead of calling the euro strong.

The three dimensions and why each threshold sits where it does:

    inflation   annual HICP, compared with the 2% target band
    labour      unemployment against its own trailing mean, not an absolute level
    growth      annual real GDP growth; zero is the only threshold that is not a choice
"""

from __future__ import annotations

import csv
import io
import statistics
from dataclasses import dataclass
from datetime import date, timedelta

ABOVE_BAND = "above_band"
IN_BAND = "in_band"
BELOW_BAND = "below_band"

TIGHT = "tight"
NORMAL = "normal"
LOOSE = "loose"

EXPANDING = "expanding"
STALLING = "stalling"
CONTRACTING = "contracting"

HEATING = "heating"
COOLING = "cooling"
FLAT = "flat"
LOOSENING = "loosening"
TIGHTENING = "tightening"
ACCELERATING = "accelerating"
DECELERATING = "decelerating"

AVAILABLE = "available"
STALE = "stale"
THIN = "thin_evidence"

INFLATION = "inflation"
LABOUR = "labour"
GROWTH = "growth"
DIMENSIONS = (INFLATION, LABOUR, GROWTH)


@dataclass(frozen=True)
class StateSpec:
    target_inflation: float = 2.0
    inflation_band: float = 1.0
    inflation_momentum: float = 0.2
    tight_relative: float = 0.97
    loose_relative: float = 1.03
    growth_expanding: float = 1.0
    productivity_floor: float = 0.0
    max_stale_days: int = 120
    momentum_lookback: int = 3

    def to_dict(self):
        return {
            "target_inflation": self.target_inflation,
            "inflation_band": self.inflation_band,
            "max_stale_days": self.max_stale_days,
            "momentum_lookback": self.momentum_lookback,
        }


def parse_csv(text):
    """ECB SDMX csvdata (detail=dataonly) into [(period, value)] oldest first."""
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for raw in reader:
        # SDMX csvdata pads the header and every value with a space.
        row = {
            (k if isinstance(k, str) else "").strip(): str(v).strip() if v is not None else ""
            for k, v in raw.items()
        }
        value = row.get("OBS_VALUE")
        period = row.get("TIME_PERIOD")
        if value in (None, "") or not period:
            continue
        rows.append((period, float(value)))
    rows.sort(key=lambda r: r[0])
    return rows


def _month_end(year, month):
    """Last day of a calendar month, without assuming any month's length."""
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def period_end(period):
    """End of the reporting period, which is the earliest the number can be true."""
    if "-Q" in period:
        year, quarter = period.split("-Q")
        return _month_end(int(year), int(quarter) * 3)
    if len(period) == 7 and "-" in period:
        year, month = period.split("-")
        return _month_end(int(year), int(month))
    return date.fromisoformat(period[:10])


def parse_fred(document):
    """FRED observations into [(period, value)], with quarterly dates as YYYY-Qn."""
    rows = []
    for observation in document.get("observations", []):
        day = str(observation.get("date", ""))[:10]
        value = observation.get("value")
        if not day or value in (None, ""):
            continue
        month = int(day[5:7])
        if month in (1, 4, 7, 10) and day[8:10] == "01" and document.get("frequency") == "quarterly":
            period = f"{day[:4]}-Q{((month - 1) // 3) + 1}"
        else:
            period = day[:7] if document.get("frequency") == "monthly" else day
        rows.append((period, float(value)))
    rows.sort(key=lambda r: r[0])
    return rows


def year_over_year(rows, periods_per_year):
    """Percent change against the same period a year earlier, dropping the base."""
    out = []
    for index in range(periods_per_year, len(rows)):
        period, value = rows[index]
        base = rows[index - periods_per_year][1]
        if base:
            out.append((period, (value - base) / base * 100.0))
    return out


def staleness_days(period, as_of):
    as_of_date = as_of if isinstance(as_of, date) else date.fromisoformat(str(as_of)[:10])
    return max(0, (as_of_date - period_end(period)).days)


def _momentum(values, lookback, labels):
    """Direction of travel, named for the dimension it belongs to.

    Unemployment rising is loosening; inflation rising is heating. Sharing one
    label set across dimensions makes the output read backwards to anyone who
    knows the indicator.
    """
    up, down, flat = labels
    if len(values) <= lookback:
        return None, None
    change = values[-1] - values[-1 - lookback]
    if change > 0:
        return round(change, 3), up
    if change < 0:
        return round(change, 3), down
    return round(change, 3), flat


def _dimension(name, rows, as_of, spec, level_rule, momentum_labels=(HEATING, COOLING, FLAT)):
    """One dimension: a level, a direction, and how much to trust either."""
    if not rows:
        return {
            "dimension": name,
            "status": THIN,
            "level": None,
            "momentum": None,
            "reason": "no observations",
        }

    period, value = rows[-1]
    age = staleness_days(period, as_of)
    values = [v for _, v in rows]
    change, direction = _momentum(values, spec.momentum_lookback, momentum_labels)

    if age > spec.max_stale_days:
        return {
            "dimension": name,
            "status": STALE,
            "level": None,
            "momentum": None,
            "latest_value": value,
            "latest_period": period,
            "staleness_days": age,
            "reason": f"latest observation is {age} days old; older than {spec.max_stale_days}",
        }

    level = level_rule(value, values, spec)
    return {
        "dimension": name,
        "status": AVAILABLE,
        "level": level,
        "momentum": direction,
        "momentum_change": change,
        "latest_value": round(value, 3),
        "latest_period": period,
        "staleness_days": age,
        "evidence_count": len(values),
        "confidence": _confidence(age, len(values), spec),
    }


def _confidence(age, observations, spec):
    freshness = max(0.0, 1.0 - age / max(1, spec.max_stale_days))
    depth = min(1.0, observations / 24.0)
    return round(0.6 * freshness + 0.4 * depth, 3)


def _inflation_level(value, values, spec):
    if value > spec.target_inflation + spec.inflation_band:
        return ABOVE_BAND
    if value < spec.target_inflation - spec.inflation_band:
        return BELOW_BAND
    return IN_BAND


def _labour_level(value, values, spec):
    baseline = statistics.fmean(values[-12:]) if len(values) >= 6 else statistics.fmean(values)
    if baseline == 0:
        return NORMAL
    if value <= baseline * spec.tight_relative:
        return TIGHT
    if value >= baseline * spec.loose_relative:
        return LOOSE
    return NORMAL


def _growth_level(value, values, spec):
    if value < spec.productivity_floor:
        return CONTRACTING
    if value < spec.growth_expanding:
        return STALLING
    return EXPANDING


def state(series, currency, as_of, spec=None):
    """The macro state for one currency, with every dimension's own clock attached."""
    spec = spec or StateSpec()
    dimensions = {
        INFLATION: _dimension(
            INFLATION, series.get(INFLATION, []), as_of, spec, _inflation_level, (HEATING, COOLING, FLAT)
        ),
        LABOUR: _dimension(
            LABOUR, series.get(LABOUR, []), as_of, spec, _labour_level, (LOOSENING, TIGHTENING, FLAT)
        ),
        GROWTH: _dimension(
            GROWTH, series.get(GROWTH, []), as_of, spec, _growth_level, (ACCELERATING, DECELERATING, FLAT)
        ),
    }

    usable = [d for d in dimensions.values() if d["status"] == AVAILABLE]
    stale = [d["dimension"] for d in dimensions.values() if d["status"] == STALE]
    thin = [d["dimension"] for d in dimensions.values() if d["status"] == THIN]

    return {
        "currency": currency,
        "as_of": str(as_of)[:10],
        "dimensions": dimensions,
        "usable_dimensions": len(usable),
        "stale_dimensions": stale,
        "thin_dimensions": thin,
        "confidence": round(statistics.fmean([d["confidence"] for d in usable]), 3) if usable else 0.0,
        "spec": spec.to_dict(),
        "note": (
            "each dimension carries its own as_of; a stale dimension reports no level "
            "rather than an old one dressed as current"
        ),
    }


def relative(left, right):
    """Two states, side by side. This is the only form in which a state means anything."""
    if right is None:
        return {
            "available": False,
            "reason": (
                "no second currency state; a currency is only strong or weak "
                "against another, so no absolute verdict is issued"
            ),
        }

    comparison = {}
    for name in DIMENSIONS:
        l_dim = left["dimensions"][name]
        r_dim = right["dimensions"][name]
        both = l_dim["status"] == AVAILABLE and r_dim["status"] == AVAILABLE
        comparison[name] = {
            "left_level": l_dim["level"],
            "right_level": r_dim["level"],
            "left_value": l_dim.get("latest_value"),
            "right_value": r_dim.get("latest_value"),
            "comparable": both,
            "difference": (
                round(l_dim["latest_value"] - r_dim["latest_value"], 3) if both else None
            ),
        }
    return {
        "available": True,
        "left": left["currency"],
        "right": right["currency"],
        "dimensions": comparison,
        "caveat": "different reporting calendars; check each dimension's as_of before comparing",
    }
