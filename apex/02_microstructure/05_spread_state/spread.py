"""Spread state: what a trade actually costs before it starts.

The failure this prevents is the most expensive one in retail backtesting: a
model trained on mid prices, traded at the bid/ask, with the gap never modelled.
One lot of gold at a 0.20 spread pays 20 USD a round trip.

    points -> price   spread_points * point_size
    price  -> bps     spread_price / mid * 10000

A point is not a pip: EURUSD on this broker has five digits, so one pip is ten
points.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

UTC = timezone.utc

SESSION_UNKNOWN = "off_session"


@dataclass(frozen=True)
class SpreadSpec:
    symbol: str
    point: Decimal
    contract_size: Decimal
    digits: int

    @classmethod
    def from_broker_spec(cls, symbol, spec):
        return cls(
            symbol=symbol,
            point=Decimal(str(spec["point"])),
            contract_size=Decimal(str(spec["contract_size"])),
            digits=int(spec["digits"]),
        )

    def to_dict(self):
        return {
            "symbol": self.symbol,
            "point": str(self.point),
            "contract_size": str(self.contract_size),
            "digits": self.digits,
        }


def spread_price(spread_points, spec):
    """Points to price units. A spread is never left in points."""
    return Decimal(str(spread_points)) * spec.point


def spread_bps(price_spread, mid):
    mid = Decimal(str(mid))
    if mid == 0:
        return 0.0
    return float(Decimal(str(price_spread)) / mid * Decimal(10000))


def round_trip_cost(price_spread, spec, lots):
    """Enter and exit cost, in the quote currency."""
    return Decimal(str(price_spread)) * spec.contract_size * Decimal(str(lots))


def label_session(timestamp_iso, open_sessions_fn=None):
    if open_sessions_fn is None:
        try:
            from trading_calendar import open_sessions as open_sessions_fn
        except ImportError:
            return SESSION_UNKNOWN

    moment = datetime.fromisoformat(str(timestamp_iso).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    names = open_sessions_fn(moment.astimezone(UTC))
    if not names:
        return SESSION_UNKNOWN
    for name in ("London", "NewYork", "Tokyo", "Sydney"):
        if name in names:
            return name
    return SESSION_UNKNOWN


def _percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def analyse(bars, spec, widen_factor=2.0, open_sessions_fn=None):
    """Spread state for a run of bars, baselined by session.

    A global average is not the baseline: Asia and the London-New York overlap
    have structurally different spreads.
    """
    rows = []
    for bar in bars:
        price_spread = spread_price(bar["spread"], spec)
        rows.append(
            {
                "time": bar["time"],
                "session": label_session(bar["time"], open_sessions_fn),
                "spread_points": int(bar["spread"]),
                "spread_price": float(price_spread),
                "spread_bps": round(spread_bps(price_spread, bar["close"]), 3),
                "mid": bar["close"],
            }
        )

    by_session = {}
    for row in rows:
        by_session.setdefault(row["session"], []).append(row)

    baselines = {}
    for session, group in by_session.items():
        points = [r["spread_points"] for r in group]
        bps = [r["spread_bps"] for r in group]
        baselines[session] = {
            "bars": len(group),
            "median_points": statistics.median(points),
            "median_bps": round(statistics.median(bps), 3),
            "p95_points": _percentile(points, 0.95),
            "max_points": max(points),
        }

    widenings = []
    for row in rows:
        baseline = baselines[row["session"]]["median_points"]
        if baseline and row["spread_points"] > baseline * widen_factor:
            widenings.append(
                {
                    "time": row["time"],
                    "session": row["session"],
                    "spread_points": row["spread_points"],
                    "session_median": baseline,
                    "multiple": round(row["spread_points"] / baseline, 2),
                }
            )

    all_bps = [r["spread_bps"] for r in rows]
    median_points = statistics.median([r["spread_points"] for r in rows]) if rows else None

    return {
        "symbol": spec.symbol,
        "spec": spec.to_dict(),
        "bars": len(rows),
        "spread_points_median": median_points,
        "spread_bps_median": round(statistics.median(all_bps), 3) if all_bps else None,
        "spread_bps_p95": round(_percentile(all_bps, 0.95), 3) if all_bps else None,
        "cost_per_lot_round_trip": (
            float(round_trip_cost(spread_price(median_points, spec), spec, 1))
            if median_points is not None
            else None
        ),
        "baselines": baselines,
        "widenings": widenings,
        "widen_factor": widen_factor,
        "rows": rows,
    }


def cost_table(report, lots=("0.01", "0.1", "1")):
    spec = SpreadSpec(
        symbol=report["symbol"],
        point=Decimal(report["spec"]["point"]),
        contract_size=Decimal(report["spec"]["contract_size"]),
        digits=report["spec"]["digits"],
    )
    median_points = report["spread_points_median"]
    if median_points is None:
        return []
    price_spread = spread_price(median_points, spec)
    return [
        {"lots": lot, "cost_quote": float(round_trip_cost(price_spread, spec, lot))}
        for lot in lots
    ]
