"""Fixing windows: intraday risk profile, direction ke bagair.

Contract: apex/05_positioning/04_fixing_window/CONTEXT.md

Benchmark fixes (WM/Reuters 4pm London, ECB 13:15 CET) par concentrated execution hota
hai. Iska matlab yeh **nahi** hai ke har fix par ek hi taraf ka flow hoga — woh assumption
is layer ke khilaf hai. Jo naapa ja sakta hai:

    variance share   window us ghante mein kul variance ka kitna hissa le raha hai
    time share       window din ka kitna hissa hai (2 ghante = 2/24)
    concentration    variance share / time share — 1 se zyada ka matlab "normal se zyada"

Aur spread: window ke andar mean spread points mein, taake execution cost ka andaza ho.

Capture chhoti ho to number phir bhi aate hain, magar verdict `thin_evidence` hota hai —
chhote sample par "fix par volatility barhti hai" kehna guess hai.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

ELEVATED = "elevated"
NORMAL = "normal"
THIN = "thin_evidence"

MINUTES_PER_YEAR = 1440 * 252

# UTC hours; London 16:00 fix December mein 16:00 UTC hota hai, ECB 13:15 CET = 12:15 UTC.
FIX_WINDOWS = {
    "wm_london": (16, 17),
    "ecb": (12, 13),
}


@dataclass(frozen=True)
class FixSpec:
    windows: dict = field(default_factory=lambda: dict(FIX_WINDOWS))
    min_days: int = 10
    min_bars: int = 500
    concentration_floor: float = 1.5
    point: float = 1e-5

    def to_dict(self):
        return {
            "windows": {name: list(hours) for name, hours in self.windows.items()},
            "min_days": self.min_days,
            "min_bars": self.min_bars,
            "concentration_floor": self.concentration_floor,
            "point": self.point,
        }


def hour_of(timestamp):
    text = str(timestamp)
    try:
        return int(text[11:13])
    except (ValueError, IndexError):
        return None


def day_of(timestamp):
    return str(timestamp)[:10]


def minute_returns(bars):
    """[(timestamp, hour, day, log return)] — pehla bar chhoot jata hai."""
    out = []
    previous = None
    for bar in bars:
        close = bar.get("close")
        stamp = bar.get("time")
        if not close or not stamp:
            continue
        if previous and previous > 0:
            out.append(
                (stamp, hour_of(stamp), day_of(stamp), math.log(float(close) / previous))
            )
        previous = float(close)
    return out


def sum_squares(samples):
    total = sum(value * value for value in samples)
    return total


def hour_profile(returns, spec=None):
    spec = spec or FixSpec()
    total_variance = sum_squares([value for _, _, _, value in returns])
    buckets = {}
    for _, hour, day, value in returns:
        if hour is None:
            continue
        bucket = buckets.setdefault(hour, {"values": [], "days": set()})
        bucket["values"].append(value)
        bucket["days"].add(day)

    rows = []
    for hour in sorted(buckets):
        values = buckets[hour]["values"]
        variance = sum_squares(values)
        sigma = statistics.stdev(values) if len(values) > 2 else None
        rows.append(
            {
                "hour_utc": hour,
                "bars": len(values),
                "days": len(buckets[hour]["days"]),
                "vol_ann_pct": round(sigma * math.sqrt(MINUTES_PER_YEAR) * 100.0, 2) if sigma else None,
                "variance_share": round(variance / total_variance, 4) if total_variance else None,
            }
        )
    return rows


def window_profile(bars, returns, hours, spec):
    start, end = hours
    in_window = [
        (stamp, value)
        for stamp, hour, _, value in returns
        if hour is not None and start <= hour <= end
    ]
    total_variance = sum_squares([value for _, _, _, value in returns])
    window_variance = sum_squares([value for _, value in in_window])
    days = {stamp[:10] for stamp, _ in in_window}
    span_hours = end - start + 1

    spreads = [
        float(bar.get("spread") or 0.0)
        for bar in bars
        if hour_of(bar.get("time")) is not None and start <= hour_of(bar.get("time")) <= end
    ]
    mean_spread_points = round(statistics.fmean(spreads), 2) if spreads else None
    price = statistics.fmean([float(bar["close"]) for bar in bars if bar.get("close")]) if bars else None

    time_share = span_hours / 24.0
    variance_share = window_variance / total_variance if total_variance else None
    concentration = (
        round(variance_share / time_share, 2) if variance_share is not None and time_share else None
    )

    if len(days) < spec.min_days:
        label = THIN
    elif concentration is not None and concentration >= spec.concentration_floor:
        label = ELEVATED
    else:
        label = NORMAL

    return {
        "window": f"{start:02d}:00-{end:02d}:59 UTC",
        "hours": [start, end],
        "days": len(days),
        "bars": len(in_window),
        "variance_share": round(variance_share, 4) if variance_share is not None else None,
        "time_share": round(time_share, 4),
        "concentration": concentration,
        "mean_spread_points": mean_spread_points,
        "mean_spread_bp": (
            round(mean_spread_points * spec.point / price * 10000.0, 3)
            if mean_spread_points is not None and price
            else None
        ),
        "label": label,
    }


def fixing_state(pair, bars, as_of, spec=None):
    spec = spec or FixSpec()
    returns = minute_returns(bars)
    if len(returns) < spec.min_bars:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(returns)} minute returns; {spec.min_bars} needed",
        }

    days = sorted({day for _, _, day, _ in returns})
    windows = {name: window_profile(bars, returns, hours, spec) for name, hours in spec.windows.items()}
    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "available": True,
        "observations": len(returns),
        "days": len(days),
        "period": [days[0], days[-1]],
        "windows": windows,
        "hourly": hour_profile(returns, spec),
        "direction": {
            "value": None,
            "reason": "fix window ka risk profile hai; one-way flow ka dawa jaan bujh kar nahi",
        },
        "spec": spec.to_dict(),
        "limits": {
            "thin": f"verdict `{THIN}` jab capture {spec.min_days} din se kam ho",
            "dst": "window hours UTC hain; London fix DST ke saath shift hota hai",
            "venue": "ek broker ki feed — interbank fix calculation nahi",
            "not_a_signal": "yeh execution risk profile hai, trade signal nahi",
        },
    }
