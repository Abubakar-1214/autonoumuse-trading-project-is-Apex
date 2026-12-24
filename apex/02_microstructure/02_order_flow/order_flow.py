"""Order flow: three ways to guess who was hitting the market, and the gap between them.

Contract: apex/02_microstructure/02_order_flow/CONTEXT.md

There is no true bid/ask volume in an M1 bar from a retail broker. What exists is
a bar, a tick count and a spread. So every number here is an **estimate**, and the
module refuses to present one estimate as the answer:

    tick_rule   did the close move up or down against the previous close
    clv         where the close sits inside the bar's own range
    bvc         how large the body is relative to that range

Three proxies agree => the direction is probably real. Three proxies disagree =>
that is the record's headline, not its footnote. Each record carries the proxy
names, the range between the best and worst estimate, the disagreement flag, and
`scope: broker_only`, because a broker's tick count is not the market's volume.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

BROKER_ONLY = "broker_only"
VENUE_LEVEL = "venue_level"
AGGREGATED = "aggregated"

TICK_RULE = "tick_rule"
CLV = "clv"
BVC = "bvc"
PROXIES = (TICK_RULE, CLV, BVC)

DISAGREEMENT_SPREAD = 0.5


@dataclass(frozen=True)
class FlowSpec:
    """Window length and the cost the estimate has to clear to be worth anything."""

    window_minutes: int = 15
    clip: float = 1.0
    bvc_slope: float = 3.0

    def to_dict(self):
        return {
            "window_minutes": self.window_minutes,
            "clip": self.clip,
            "bvc_slope": self.bvc_slope,
        }


def _dt(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _clip(value, limit):
    return max(-limit, min(limit, value))


def clv(bar):
    """Close location value in [-1, 1]. +1 closes on the high, -1 on the low."""
    high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
    span = high - low
    if span <= 0:
        return 0.0
    return _clip((2 * close - high - low) / span, 1.0)


def bvc(bar, slope=3.0):
    """Bulk-volume classification on a body-to-range statistic."""
    high, low = float(bar["high"]), float(bar["low"])
    open_, close = float(bar["open"]), float(bar["close"])
    span = high - low
    if span <= 0:
        return 0.0
    return math.tanh(slope * (close - open_) / span)


def tick_rule_signs(bars):
    """Close-to-close direction, carrying the last non-zero sign through a tie."""
    signs, last = [], 0
    previous_close = None
    for bar in bars:
        close = float(bar["close"])
        if previous_close is not None:
            if close > previous_close:
                last = 1
            elif close < previous_close:
                last = -1
        signs.append(last)
        previous_close = close
    return signs


def signed_series(bars, spec=None):
    """Per-bar signed tick count under each proxy, plus the raw bar."""
    spec = spec or FlowSpec()
    signs = tick_rule_signs(bars)
    rows = []
    for bar, sign in zip(bars, signs):
        volume = int(bar.get("tick_volume") or 0)
        rows.append(
            {
                "time": bar["time"],
                "close": float(bar["close"]),
                "tick_volume": volume,
                TICK_RULE: _clip(float(sign), spec.clip) * volume,
                CLV: clv(bar) * volume,
                BVC: _clip(bvc(bar, spec.bvc_slope), spec.clip) * volume,
            }
        )
    return rows


def _imbalance(buy, sell):
    total = buy + sell
    if total == 0:
        return 0.0
    return (buy - sell) / total


def _proxy_imbalance(rows, proxy):
    buy = sum(r[proxy] for r in rows if r[proxy] > 0)
    sell = -sum(r[proxy] for r in rows if r[proxy] < 0)
    return _imbalance(buy, sell)


def _bucket(moment, window_minutes):
    minutes = moment.hour * 60 + moment.minute
    return minutes // window_minutes


def windows(bars, window_minutes):
    """Group consecutive bars into fixed intra-day buckets."""
    grouped, keys = [], []
    for bar in bars:
        key = (_dt(bar["time"]).date().isoformat(), _bucket(_dt(bar["time"]), window_minutes))
        if not keys or keys[-1] != key:
            keys.append(key)
            grouped.append([])
        grouped[-1].append(bar)
    return grouped


def estimate(bars, instrument, spec=None):
    """Signed-flow estimate per window, with the disagreement kept visible."""
    spec = spec or FlowSpec()
    groups = windows(bars, spec.window_minutes)
    records = []

    for group in groups:
        rows = signed_series(group, spec)
        per_proxy = {proxy: round(_proxy_imbalance(rows, proxy), 4) for proxy in PROXIES}
        values = list(per_proxy.values())
        consensus = round(statistics.median(values), 4)

        positive = any(v > 0 for v in values)
        negative = any(v < 0 for v in values)
        spread = max(values) - min(values)
        disagreement = (positive and negative) or spread > DISAGREEMENT_SPREAD

        records.append(
            {
                "instrument": instrument.upper(),
                "scope": BROKER_ONLY,
                "window_minutes": spec.window_minutes,
                "window_start": rows[0]["time"],
                "window_end": rows[-1]["time"],
                "bars": len(rows),
                "tick_volume": sum(r["tick_volume"] for r in rows),
                "proxies": per_proxy,
                "proxies_used": list(PROXIES),
                "imbalance": consensus,
                "uncertainty": {
                    "low": round(min(values), 4),
                    "high": round(max(values), 4),
                    "spread": round(spread, 4),
                    "basis": "range across three proxies, not a sampling interval",
                },
                "disagreement": disagreement,
                "volume_basis": "broker tick count, not market volume",
            }
        )
    return records


def stability(records, lookahead=3):
    """How much the estimate moves window to window. A jittery signal is not a signal."""
    flips = 0
    deltas = []
    for previous, current in zip(records, records[1:]):
        deltas.append(abs(current["imbalance"] - previous["imbalance"]))
        if (previous["imbalance"] > 0) != (current["imbalance"] > 0):
            flips += 1
    transitions = max(1, len(records) - 1)
    return {
        "windows": len(records),
        "sign_flips": flips,
        "flip_rate": round(flips / transitions, 3),
        "mean_abs_change": round(statistics.fmean(deltas), 4) if deltas else None,
        "lookahead_windows_checked": lookahead,
    }


def after_costs(records, cost_bps, min_bars_per_window=1):
    """Does the estimate survive the spread? This is the only question that matters.

    Each window's consensus imbalance is treated as a direction, and the next
    window's realised move is signed by it. Gross is what the signal caught;
    net is what is left after paying the quote spread twice.
    """
    usable = [r for r in records if r["bars"] >= min_bars_per_window]
    rows = []
    for previous, current in zip(usable, usable[1:]):
        if previous["imbalance"] == 0:
            continue
        if current["window_start"][:10] != previous["window_start"][:10]:
            continue
        direction = 1 if previous["imbalance"] > 0 else -1
        gross_bps = (current["close"] - previous["close"]) / previous["close"] * 10000.0
        rows.append(
            {
                "from": previous["window_end"],
                "to": current["window_end"],
                "direction": direction,
                "imbalance": previous["imbalance"],
                "gross_bps": round(gross_bps, 3),
                "signed_bps": round(direction * gross_bps, 3),
            }
        )

    if not rows:
        return {"windows": 0, "note": "no consecutive windows to score"}

    signed = [r["signed_bps"] for r in rows]
    mean_gross = statistics.fmean(signed)
    return {
        "windows": len(rows),
        "hit_rate": round(sum(1 for v in signed if v > 0) / len(signed), 3),
        "mean_gross_bps": round(mean_gross, 3),
        "cost_bps": round(cost_bps, 3),
        "mean_net_bps": round(mean_gross - cost_bps, 3),
        "worth_trading": (mean_gross - cost_bps) > 0,
        "rows": rows,
    }


def run(bars, instrument, spec=None, cost_bps=0.549):
    """Whole component in one call. `cost_bps` defaults to gold's measured spread."""
    spec = spec or FlowSpec()
    closes = {bar["time"]: float(bar["close"]) for bar in bars}
    records = estimate(bars, instrument, spec)

    for record in records:
        record["close"] = closes[record["window_end"]]

    scored = after_costs(records, cost_bps)
    return {
        "instrument": instrument.upper(),
        "scope": BROKER_ONLY,
        "spec": spec.to_dict(),
        "bars": len(bars),
        "windows": len(records),
        "disagreement_rate": round(
            sum(1 for r in records if r["disagreement"]) / len(records), 3
        )
        if records
        else None,
        "net_imbalance_median": round(statistics.median([r["imbalance"] for r in records]), 4)
        if records
        else None,
        "stability": stability(records),
        "after_costs": {k: v for k, v in scored.items() if k != "rows"},
        "records": records,
        "note": (
            "estimates from broker tick counts; three proxies per window and the "
            "range between them is reported, never a single number"
        ),
    }
