"""Dealer inventory: inference from what the quotes did, never a look at positions.

Contract: apex/02_microstructure/04_dealer_inventory/CONTEXT.md

Nobody outside a dealer sees its book. What is visible is the consequence: flow
arrives, price moves less than that flow should have moved it, and something took
the other side and is now carrying the risk. That gap is measurable.

    expected_move = lambda * signed_ticks        (what the flow should have moved)
    absorbed      = (expected - actual) / lambda (what someone else swallowed)

Absorbed flow accumulates in one direction => a dealer is longer or shorter than
it wants to be, and its next quote is likely to lean the other way. That is the
hypothesis, and the module treats it as a hypothesis.

Two things are enforced, because both are how this component goes wrong:

1. **Alternative explanations are attached, not optional.** Month-end, session
   open/close, scheduled events and a volatility regime shift all widen spreads
   without any inventory story. If one of them plausibly explains the window,
   the label says so and the confidence drops.
2. **Redundancy with spread is measured.** If the pressure score is just the
   spread wearing a hat, the record says `redundant_with_spread: true` instead of
   presenting a restatement as a new insight.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

UTC = timezone.utc

UNEXPLAINED = "unexplained"
EXPLAINED_SESSION = "explained_by_session"
EXPLAINED_VOLATILITY = "explained_by_volatility"
EXPLAINED_CALENDAR = "explained_by_calendar"
EXPLAINED_EVENT = "explained_by_event"
INSUFFICIENT = "insufficient_evidence"


@dataclass(frozen=True)
class PressureSpec:
    window_minutes: int = 15
    spread_multiple: float = 1.5
    imbalance_floor: float = 0.25
    event_window_minutes: int = 60
    month_end_days: int = 3
    min_windows: int = 3

    def to_dict(self):
        return {
            "window_minutes": self.window_minutes,
            "spread_multiple": self.spread_multiple,
            "imbalance_floor": self.imbalance_floor,
            "event_window_minutes": self.event_window_minutes,
            "month_end_days": self.month_end_days,
            "min_windows": self.min_windows,
        }


def _dt(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _session_of(time_iso):
    try:
        from trading_calendar import open_sessions
    except ImportError:
        return "off_session"
    names = open_sessions(_dt(time_iso))
    for name in ("London", "NewYork", "Tokyo", "Sydney"):
        if name in names:
            return name
    return names[0] if names else "off_session"


def _bucket(moment, window_minutes):
    return (moment.date().isoformat(), (moment.hour * 60 + moment.minute) // window_minutes)


def group_windows(bars, window_minutes):
    groups, keys = [], []
    for bar in bars:
        key = _bucket(_dt(bar["time"]), window_minutes)
        if not keys or keys[-1] != key:
            keys.append(key)
            groups.append([])
        groups[-1].append(bar)
    return groups


def signed_ticks(bars):
    """Direction from the close's place in the bar, volume from the tick count."""
    rows = []
    for bar in bars:
        high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
        span = high - low
        position = (2 * close - high - low) / span if span > 0 else 0.0
        rows.append(
            {
                "time": bar["time"],
                "signed_ticks": int(bar.get("tick_volume") or 0) * (1 if position > 0 else -1 if position < 0 else 0),
                "spread_points": int(bar["spread"]),
                "close": close,
            }
        )
    return rows


def lambda_bps_per_tick(bars):
    """Price response per signed tick, from these bars. Falls back to None."""
    try:
        from impact import kyle_lambda
    except ImportError:
        return None
    estimate = kyle_lambda(bars)
    if not estimate:
        return None
    return {"value": estimate["lambda_bps_per_tick"], "r_squared": estimate["r_squared"]}


def window_stats(bars, spec=None):
    """Spread, one-sidedness, move and absorption for each window."""
    spec = spec or PressureSpec()
    groups = group_windows(bars, spec.window_minutes)
    stats = []

    all_spreads = [int(b["spread"]) for b in bars]
    session_spread = statistics.median(all_spreads) if all_spreads else 0
    price_sigma = statistics.pstdev(
        [
            (float(b["close"]) - float(a["close"])) / float(a["close"]) * 10000.0
            for a, b in zip(bars, bars[1:])
            if float(a["close"])
        ]
    ) if len(bars) > 2 else 0.0

    for group in groups:
        rows = signed_ticks(group)
        volume = sum(int(b.get("tick_volume") or 0) for b in group)
        net = sum(r["signed_ticks"] for r in rows)
        spread = statistics.median([r["spread_points"] for r in rows])
        first, last = rows[0]["close"], rows[-1]["close"]
        stats.append(
            {
                "window_start": group[0]["time"],
                "window_end": group[-1]["time"],
                "session": _session_of(group[-1]["time"]),
                "bars": len(group),
                "tick_volume": volume,
                "net_signed_ticks": net,
                "imbalance": round(net / volume, 4) if volume else 0.0,
                "spread_points": spread,
                "spread_multiple": round(spread / session_spread, 3) if session_spread else None,
                "move_bps": round((last - first) / first * 10000.0, 4) if first else 0.0,
            }
        )
    return {"windows": stats, "session_spread_points": session_spread, "price_sigma_bps": price_sigma}


def absorption(stats, lam):
    """Flow that should have moved price further than it did, in ticks."""
    if not lam or not lam.get("value"):
        return []
    rows = []
    for window in stats["windows"]:
        expected_bps = lam["value"] * window["net_signed_ticks"] / 1000.0
        gap_bps = expected_bps - window["move_bps"]
        rows.append(
            dict(
                window,
                expected_move_bps=round(expected_bps, 4),
                absorbed_ticks=int(round(gap_bps / lam["value"] * 1000.0)),
            )
        )
    return rows


def _near_session_open(time_iso, tolerance_minutes=30):
    """Is this instant inside the first half hour of a real session?

    Matching on the hour is not enough: 13:00 UTC is New York's open and 14:00 is
    an ordinary afternoon, and flagging a whole hour as "session open" would
    explain away most of the day.
    """
    try:
        from trading_calendar import SESSIONS
    except ImportError:
        return False

    moment = _dt(time_iso)
    for session in SESSIONS:
        opens, _closes = session.window(moment.date())
        if timedelta(0) <= (moment - opens) <= timedelta(minutes=tolerance_minutes):
            return True
    return False


def month_end(day, trading_days=3):
    """Is this window inside the last few business days of its month?"""
    moment = date.fromisoformat(day)
    cursor = moment
    counted = 0
    while cursor.month == moment.month:
        if cursor.weekday() < 5:
            counted += 1
        cursor += timedelta(days=1)
    return counted <= trading_days


def alternatives(window, spec, lam, events=None, sigma=None):
    """Every explanation that is not inventory, evaluated rather than assumed."""
    found = []

    if month_end(window["window_start"][:10], spec.month_end_days):
        found.append(
            {
                "explanation": "month_end",
                "supported": True,
                "detail": "inside the last trading days of the month; balance-sheet and rebalancing flows peak here",
            }
        )

    if _near_session_open(window["window_start"]):
        found.append(
            {
                "explanation": "session_open",
                "supported": True,
                "detail": "session handover windows routinely widen quotes with no inventory involved",
            }
        )

    if sigma and window.get("move_bps") and abs(window["move_bps"]) > 2 * sigma:
        found.append(
            {
                "explanation": "volatility_regime",
                "supported": True,
                "detail": f"move {window['move_bps']} bps against a {round(sigma, 2)} bps per-bar sigma",
            }
        )

    if events:
        for event in events:
            moment = _dt(event if isinstance(event, str) else event["time"])
            delta = abs((_dt(window["window_start"]) - moment).total_seconds()) / 60.0
            if delta <= spec.event_window_minutes:
                found.append(
                    {
                        "explanation": "scheduled_event",
                        "supported": True,
                        "detail": f"within {int(delta)} minutes of a scheduled event",
                    }
                )
                break

    if lam and lam.get("r_squared") is not None and lam["r_squared"] < 0.1:
        found.append(
            {
                "explanation": "weak_impact_fit",
                "supported": True,
                "detail": "lambda explains almost none of the bar-to-bar variance; absorption is not identifiable here",
            }
        )

    return found


def pressure(rows, spec, lam, sigma, events=None):
    """Score each window and label it with what would explain it besides inventory."""
    scored = []
    for window in rows:
        reasons = alternatives(window, spec, lam, events, sigma)
        leaned = abs(window["imbalance"]) >= spec.imbalance_floor
        widened = (window["spread_multiple"] or 0) >= spec.spread_multiple

        score = 0.0
        if leaned:
            score += 0.4
        if widened:
            score += 0.3
        if window.get("absorbed_ticks"):
            score += 0.3
        score = round(score, 2)

        if reasons:
            label = reasons[0]["explanation"].replace("_", " ")
            label = {
                "month end": EXPLAINED_CALENDAR,
                "session open": EXPLAINED_SESSION,
                "volatility regime": EXPLAINED_VOLATILITY,
                "scheduled event": EXPLAINED_EVENT,
                "weak impact fit": INSUFFICIENT,
            }.get(label, UNEXPLAINED)
        elif score >= 0.7:
            label = UNEXPLAINED
        else:
            label = INSUFFICIENT

        scored.append(
            dict(
                window,
                pressure_score=score,
                label=label,
                alternative_explanations=reasons,
                confidence=round(max(0.0, score - 0.15 * len(reasons)), 2),
            )
        )
    return scored


def redundancy(scored):
    """Does the pressure score say anything the spread did not already say?"""
    pairs = [
        (row["spread_multiple"], row["pressure_score"])
        for row in scored
        if row["spread_multiple"] is not None
    ]
    if len(pairs) < 3:
        return {"correlation": None, "redundant_with_spread": None, "samples": len(pairs)}

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in pairs)
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x == 0:
        return {
            "correlation": None,
            "redundant_with_spread": None,
            "samples": len(pairs),
            "reason": "spread never varied, so there is nothing to be redundant with",
        }
    if var_y == 0:
        return {
            "correlation": None,
            "redundant_with_spread": None,
            "samples": len(pairs),
            "reason": "pressure score never varied",
        }

    correlation = cov / ((var_x**0.5) * (var_y**0.5))
    return {
        "correlation": round(correlation, 3),
        "redundant_with_spread": abs(correlation) > 0.8,
        "samples": len(pairs),
    }


def run(bars, instrument, spec=None, events=None):
    spec = spec or PressureSpec()
    stats = window_stats(bars, spec)
    lam = lambda_bps_per_tick(bars)
    rows = absorption(stats, lam)
    scored = pressure(rows, spec, lam, stats["price_sigma_bps"], events) if rows else []

    absorbed = [row["absorbed_ticks"] for row in scored]
    cumulative = sum(absorbed)
    band = 0.0
    if len(absorbed) > 1:
        band = 1.96 * statistics.pstdev(absorbed) * (len(absorbed) ** 0.5)

    labels = {}
    for row in scored:
        labels[row["label"]] = labels.get(row["label"], 0) + 1

    distinguishable = abs(cumulative) > band
    return {
        "instrument": instrument.upper(),
        "scope": "broker_only",
        "inference": "dealer_inventory_inferred",
        "spec": spec.to_dict(),
        "lambda": lam,
        "windows": len(scored),
        "cumulative_absorbed_ticks": cumulative,
        "absorbed_band_ticks": int(round(band)),
        "skew_direction": (
            "absorbed_buying" if cumulative > 0 else "absorbed_selling" if cumulative < 0 else "flat"
        ),
        "distinguishable_from_zero": distinguishable,
        "headline": (
            "no inventory skew is readable: the estimate is smaller than its own band"
            if not distinguishable
            else f"absorbed {abs(cumulative)} ticks beyond the band"
        ),
        "labels": labels,
        "unexplained_windows": sum(1 for row in scored if row["label"] == UNEXPLAINED),
        "redundancy": redundancy(scored),
        "rows": scored,
        "what_this_is_not": [
            "an observation of any dealer's positions",
            "attribution to a named desk or venue",
            "proof that spread widening was caused by inventory",
        ],
        "note": (
            "inventory is inferred from absorbed flow; every window carries the "
            "alternative explanations that could produce the same quotes"
        ),
    }
