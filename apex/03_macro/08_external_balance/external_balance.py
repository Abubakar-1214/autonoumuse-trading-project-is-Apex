"""External balance: what the euro area earns from the rest of the world, and how it is financed.

Contract: apex/03_macro/08_external_balance/CONTEXT.md

The failure this guards against is the one the research names: a current-account
surplus read as an automatic appreciation signal. A surplus financed by portfolio
inflows that reverse is a different animal from a surplus of retained export
earnings, and a monthly balance of +34bn on its own says nothing about either.

So the record always carries three things:

    the rolling 12-month balance   (monthly numbers are seasonal noise)
    its structure                  (goods and services vs income and transfers)
    its own history                (this year's surplus against last year's)

What it cannot carry, and says so: reserves, external debt and financing
composition are not in this capture, so the vulnerability verdict is `unavailable`
rather than a guess with a confident tone.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date

SURPLUS = "surplus"
DEFICIT = "deficit"
BALANCED = "balanced"
UNAVAILABLE = "unavailable"

IMPROVING = "improving"
DETERIORATING = "deteriorating"
STABLE = "stable"


@dataclass(frozen=True)
class ExternalSpec:
    rolling_months: int = 12
    balanced_band_pct: float = 0.5
    stable_band_pct: float = 5.0
    max_stale_days: int = 180

    def to_dict(self):
        return {
            "rolling_months": self.rolling_months,
            "balanced_band_pct": self.balanced_band_pct,
            "stable_band_pct": self.stable_band_pct,
            "max_stale_days": self.max_stale_days,
        }


def parse_series(text):
    """ECB csvdata into [(period, value in EUR millions)], oldest first."""
    rows = []
    lines = [line for line in text.strip().splitlines() if line.strip()]
    for line in lines[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            continue
        period, value = parts[-2], parts[-1]
        try:
            rows.append((period, float(value)))
        except ValueError:
            continue
    rows.sort(key=lambda r: r[0])
    return rows


def age_days(period, as_of):
    year, month = period.split("-")[:2]
    end = date(int(year), int(month), 1)
    end = date(end.year + (end.month == 12), (end.month % 12) + 1, 1)
    from datetime import timedelta

    end = end - timedelta(days=1)
    as_of_date = date.fromisoformat(str(as_of)[:10])
    return max(0, (as_of_date - end).days)


def rolling(rows, months):
    """Rolling sum in EUR millions: monthly seasonality cancels inside the window."""
    out = []
    for index in range(months - 1, len(rows)):
        window = rows[index - months + 1 : index + 1]
        out.append((window[-1][0], sum(value for _, value in window)))
    return out


def _bn(value):
    return round(value / 1000.0, 3)


def structure(current_account, goods_services, as_of=None):
    """Split the balance into what was traded and what was earned."""
    if not current_account or not goods_services:
        return {"available": False}

    latest_period, latest = current_account[-1]
    goods = dict(goods_services).get(latest_period)
    if goods is None:
        return {"available": False, "reason": "goods and services do not cover this period"}

    income_transfers = latest - goods
    return {
        "available": True,
        "period": latest_period,
        "staleness_days": age_days(latest_period, as_of) if as_of else None,
        "current_account_eur_bn": _bn(latest),
        "goods_services_eur_bn": _bn(goods),
        "income_and_transfers_eur_bn": _bn(income_transfers),
        "goods_services_share_of_ca_pct": round(goods / latest * 100.0, 1) if latest else None,
        "note": (
            "income and transfers are derived as current account minus goods and services; "
            "the goods and services share can exceed 100% when income is negative"
        ),
    }


def assess(ca_rows, spec=None, as_of=None):
    """The verdict, from the rolling balance and its own history."""
    spec = spec or ExternalSpec()
    if len(ca_rows) < spec.rolling_months + 1:
        return {"status": UNAVAILABLE, "reason": "not enough history for a rolling balance"}

    window = rolling(ca_rows, spec.rolling_months)
    latest_period, latest_sum = window[-1]
    prior_period, prior_sum = window[-2] if len(window) > 1 else (None, latest_sum)

    age = age_days(latest_period, as_of) if as_of else None
    if age is not None and age > spec.max_stale_days:
        return {
            "status": UNAVAILABLE,
            "reason": f"latest rolling window ends {latest_period}, {age} days old",
            "latest_period": latest_period,
            "staleness_days": age,
        }

    scale = statistics.fmean(abs(value) for _, value in window) or 1.0
    change_pct = (latest_sum - prior_sum) / scale * 100.0

    if latest_sum > 0:
        direction = SURPLUS
    elif latest_sum < 0:
        direction = DEFICIT
    else:
        direction = BALANCED

    if change_pct > spec.stable_band_pct:
        trend = IMPROVING
    elif change_pct < -spec.stable_band_pct:
        trend = DETERIORATING
    else:
        trend = STABLE

    return {
        "status": direction,
        "rolling_months": spec.rolling_months,
        "latest_period": latest_period,
        "rolling_balance_eur_bn": _bn(latest_sum),
        "prior_period": prior_period,
        "prior_rolling_balance_eur_bn": _bn(prior_sum),
        "change_vs_prior_window_pct": round(change_pct, 2),
        "trend": trend,
        "staleness_days": age,
        "monthly_volatility_eur_bn": _bn(statistics.pstdev([v for _, v in ca_rows])),
        "months_of_history": len(ca_rows),
    }


def run(captures, country, as_of, spec=None):
    """Whole component: balance, structure, trend and the gaps that remain."""
    spec = spec or ExternalSpec()
    ca_rows = captures.get("current_account", [])
    gs_rows = captures.get("goods_services", [])

    return {
        "country": country,
        "as_of": str(as_of)[:10],
        "unit": "EUR millions as published; EUR billions in this report",
        "balance": assess(ca_rows, spec, as_of),
        "structure": structure(ca_rows, gs_rows, as_of) if gs_rows else {"available": False},
        "spec": spec.to_dict(),
        "financing": {
            "status": UNAVAILABLE,
            "reason": (
                "reserves, external debt and the capital/financial account are not in this "
                "capture, so how the balance is financed cannot be judged"
            ),
            "what_would_change_it": [
                "reserve assets (ECB RES dataflow)",
                "external debt and its maturity profile",
                "portfolio vs direct investment flows (BPS financial account)",
            ],
        },
        "vulnerability": {
            "status": UNAVAILABLE,
            "reason": "a vulnerability verdict needs financing composition, not just the balance",
        },
        "limits": {
            "seasonal_adjustment": "series is not seasonally adjusted; the rolling window absorbs it",
            "ratio_to_gdp": "nominal GDP is not captured here, so no % of GDP is reported",
            "surplus_meaning": (
                "a surplus is not an appreciation signal by itself; financing composition "
                "decides whether it is durable"
            ),
        },
        "note": (
            "the balance is reported as a rolling window against its own history; "
            "the financing half is marked unavailable rather than filled in"
        ),
    }
