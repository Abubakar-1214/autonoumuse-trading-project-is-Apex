"""Fiscal and sovereign risk: the pressures, not a currency forecast.

Contract: apex/03_macro/07_fiscal_sovereign/CONTEXT.md

The research names the failure exactly: turning a headline debt ratio into a
currency call. A 121% debt ratio is a fact about a balance sheet; whether it
pressures the currency depends on the deficit financing it, the interest bill, the
currency it is issued in, and whether growth outruns the rate. This module reports
those pieces and refuses the leap.

Four pressures are checked, because each is a different mechanism:

    high_debt        the stock, already large enough to matter
    large_deficit    the flow that keeps adding to it
    rising_interest  the bill that competes with everything else in the budget
    debt_rising      the direction, which is what changes a stable picture

The euro-area side is `unavailable`: the ECB fiscal capture does not exist yet, so
the US profile stands alone and says so.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, timedelta

PRESSURE = "pressured"
WATCH = "watch"
STABLE = "stable"
UNAVAILABLE = "unavailable"

RISING = "rising"
FALLING = "falling"
FLAT = "flat"
WIDENING = "widening"
NARROWING = "narrowing"

HIGH_DEBT = "high_debt"
LARGE_DEFICIT = "large_deficit"
RISING_INTEREST = "rising_interest"
DEBT_RISING = "debt_rising"


@dataclass(frozen=True)
class FiscalSpec:
    debt_pressure_pct: float = 90.0
    deficit_pressure_pct: float = 3.0
    interest_pressure_yoy_pct: float = 10.0
    lookback_periods: int = 4
    max_stale_days: int = 400

    def to_dict(self):
        return {
            "debt_pressure_pct": self.debt_pressure_pct,
            "deficit_pressure_pct": self.deficit_pressure_pct,
            "interest_pressure_yoy_pct": self.interest_pressure_yoy_pct,
            "lookback_periods": self.lookback_periods,
            "max_stale_days": self.max_stale_days,
        }


def quarter_label(day):
    year, month = int(day[:4]), int(day[5:7])
    return f"{year}-Q{((month - 1) // 3) + 1}"


def parse_fred(document, frequency="quarterly"):
    rows = []
    for observation in document.get("observations", []):
        day = str(observation.get("date", ""))[:10]
        value = observation.get("value")
        if not day or value in (None, ""):
            continue
        rows.append((quarter_label(day) if frequency == "quarterly" else day[:4], float(value)))
    rows.sort(key=lambda r: r[0])
    return rows


def _age_days(period, as_of):
    if "-Q" in period:
        year, quarter = period.split("-Q")
        month = int(quarter) * 3
        end = (date(int(year) + 1, 1, 1) if month == 12 else date(int(year), month + 1, 1)) - timedelta(days=1)
    else:
        end = date(int(period), 12, 31)
    return max(0, (date.fromisoformat(str(as_of)[:10]) - end).days)


def trend_of_magnitude(rows, lookback):
    """A deficit getting bigger is 'widening', not 'rising' — the sign confuses people."""
    result = trend(rows, lookback, magnitude=True)
    if result["direction"] == RISING:
        result["direction"] = WIDENING
    elif result["direction"] == FALLING:
        result["direction"] = NARROWING
    result["measured_on"] = "absolute value"
    return result


def trend(rows, lookback, magnitude=False):
    if len(rows) <= lookback:
        return {"direction": FLAT, "change": None, "from_period": None}
    latest_period, latest = rows[-1]
    prior_period, prior = rows[-1 - lookback]
    if magnitude:
        latest, prior = abs(latest), abs(prior)
    change = latest - prior
    threshold = abs(prior) * 0.02 or 0.1
    direction = RISING if change > threshold else FALLING if change < -threshold else FLAT
    return {
        "direction": direction,
        "change": round(change, 2),
        "from_period": prior_period,
        "latest_period": latest_period,
        "lookback_periods": lookback,
    }


def _series_block(rows, as_of, spec, label, magnitude=False):
    if not rows:
        return {"status": UNAVAILABLE, "reason": f"no {label} series captured"}
    period, value = rows[-1]
    age = _age_days(period, as_of)
    change = trend(rows, spec.lookback_periods, magnitude=magnitude)
    if magnitude:
        change = trend_of_magnitude(rows, spec.lookback_periods)
    return {
        "status": "available" if age <= spec.max_stale_days else UNAVAILABLE,
        "period": period,
        "value": round(value, 2),
        "staleness_days": age,
        "trend": change,
    }


def profile(debt_rows, deficit_rows, interest_rows, country, as_of, spec=None):
    spec = spec or FiscalSpec()
    debt = _series_block(debt_rows, as_of, spec, "debt")
    deficit = _series_block(deficit_rows, as_of, spec, "deficit", magnitude=True)
    interest = _series_block(interest_rows, as_of, spec, "interest")

    flags = []
    if debt["status"] == "available" and debt["value"] > spec.debt_pressure_pct:
        flags.append(HIGH_DEBT)
    if deficit["status"] == "available" and abs(deficit["value"]) > spec.deficit_pressure_pct:
        flags.append(LARGE_DEFICIT)
    if debt["status"] == "available" and debt["trend"]["direction"] == RISING:
        flags.append(DEBT_RISING)

    if len(interest_rows) > 4 and interest["status"] == "available":
        yoy = (interest_rows[-1][1] - interest_rows[-5][1]) / interest_rows[-5][1] * 100.0
        interest["yoy_pct"] = round(yoy, 2)
        if yoy > spec.interest_pressure_yoy_pct:
            flags.append(RISING_INTEREST)

    if debt["status"] != "available":
        verdict = UNAVAILABLE
    elif len(flags) >= 2:
        verdict = PRESSURE
    elif len(flags) == 1:
        verdict = WATCH
    else:
        verdict = STABLE

    return {
        "country": country,
        "as_of": str(as_of)[:10],
        "debt": debt,
        "deficit": deficit,
        "interest": interest,
        "pressure_flags": flags,
        "verdict": verdict,
        "spec": spec.to_dict(),
        "not_a_currency_forecast": True,
        "limits": {
            "why_not_a_forecast": (
                "a debt ratio is a balance-sheet fact; its currency effect depends on "
                "denomination, financing and growth versus the rate"
            ),
            "gross_debt": "the US series includes intragovernmental holdings, not just marketable debt",
            "maturity": "no maturity profile here, so rollover risk is not measured",
            "currency_denomination": "the euro-area side is absent, so the relative question cannot be asked",
        },
        "note": (
            "pressure flags describe mechanisms, not a direction for the currency; "
            "two flags bring the profile to `pressured`, one to `watch`"
        ),
    }


def run(captures, country, as_of, spec=None):
    spec = spec or FiscalSpec()
    return profile(
        captures.get("debt_gdp", []),
        captures.get("deficit_gdp", []),
        captures.get("interest", []),
        country,
        as_of,
        spec,
    )


def summary(report):
    """One line for a log, with the verdict and the flag count."""
    if report["verdict"] == UNAVAILABLE:
        return f"{report['country']}: fiscal profile unavailable"
    debt = report["debt"]
    return (
        f"{report['country']}: debt {debt['value']}% of GDP ({debt['trend']['direction']}), "
        f"deficit {report['deficit']['value']}%, flags {report['pressure_flags']} "
        f"-> {report['verdict']}"
    )


def median_debt(series):
    return round(statistics.median(value for _, value in series), 2) if series else None
