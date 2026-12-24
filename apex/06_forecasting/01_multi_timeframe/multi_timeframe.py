"""Multi-timeframe state: har horizon ka apna jawab.

Contract: apex/06_forecasting/01_multi_timeframe/CONTEXT.md

Is component ka pura maqsad ek ghalti rokna hai: **ek horizon ka signal doosre par lagana.**
1 hafte par trend upar ho sakta hai jab 12 mahine par neeche — dono sach hain, aur dono ka
matlab mukhtalif hai. Is liye:

    har horizon ka apna state   (return, vol, risk-adjusted z, label)
    conflicts list              kaunse horizons ek doosre ke khilaf hain
    merge kabhi nahi            koi "overall trend" field jaan bujh kar nahi

Risk-adjusted z = window return / (annualised vol * sqrt(window/252)). Yani "yeh move apni
vol ke hisaab se bara hai ya shor" — absolute return se behtar sawal.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

UP = "up"
DOWN = "down"
FLAT = "flat"

TRADING_DAYS = 252
DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63, "12m": 252}


@dataclass(frozen=True)
class MTFSpec:
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    flat_z: float = 1.0
    min_bars: int = 260
    intraday_min_bars: int = 120

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "flat_z": self.flat_z,
            "min_bars": self.min_bars,
            "intraday_min_bars": self.intraday_min_bars,
        }


def closes(bars):
    out = []
    for bar in bars:
        close = bar.get("close")
        day = str(bar.get("time", ""))[:10]
        if close and day:
            out.append((day, float(close)))
    return sorted(out)


def log_returns(rows):
    out = []
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous > 0 and rows[index][1] > 0:
            out.append(math.log(rows[index][1] / previous))
    return out


def window_state(rows, days, spec):
    """Ek horizon ka state: return, vol, z aur label."""
    if len(rows) <= days:
        return {"available": False, "reason": f"only {len(rows)} bars; {days + 1} needed"}
    start = rows[-1 - days][1]
    end = rows[-1][1]
    if start <= 0:
        return {"available": False, "reason": "non-positive start price"}

    window_returns = log_returns(rows[-days - 1:])
    vol_ann = None
    if len(window_returns) > 2:
        vol_ann = statistics.stdev(window_returns) * math.sqrt(TRADING_DAYS) * 100.0

    total_return = (end / start - 1.0) * 100.0
    z = None
    if vol_ann:
        standard_error = (vol_ann / 100.0) * math.sqrt(days / TRADING_DAYS) * 100.0
        z = round(total_return / standard_error, 2) if standard_error else None

    if z is None:
        label = FLAT
    elif z >= spec.flat_z:
        label = UP
    elif z <= -spec.flat_z:
        label = DOWN
    else:
        label = FLAT

    return {
        "available": True,
        "days": days,
        "return_pct": round(total_return, 2),
        "vol_ann_pct": round(vol_ann, 2) if vol_ann is not None else None,
        "z": z,
        "label": label,
        "period": [rows[-1 - days][0], rows[-1][0]],
    }


def horizon_days(name):
    """Label se horizon ki lambai, taake conflicts chhote se bade tarteeb mein aayen."""
    if name in DEFAULT_HORIZONS:
        return DEFAULT_HORIZONS[name]
    text = str(name)
    unit = text[-1:]
    try:
        size = float(text[:-1])
    except ValueError:
        return 10 ** 6
    return size * {"w": 5, "m": 21, "d": 1, "y": 252}.get(unit, 21)


def conflicts(states):
    """Opposite labels wale horizons — inhein merge nahi karna."""
    directional = {name: state["label"] for name, state in states.items()
                   if state.get("available") and state["label"] in (UP, DOWN)}
    out = []
    names = sorted(directional, key=horizon_days)
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            if directional[left] != directional[right]:
                out.append(
                    {
                        "between": [left, right],
                        "labels": [directional[left], directional[right]],
                        "note": "dono sach hain; horizon-specific decision chahiye",
                    }
                )
    return out


def intraday_state(bars, spec):
    """Session-level state, thin capture par `thin_evidence` ke saath."""
    rows = [(str(bar.get("time", ""))[:16], float(bar["close"])) for bar in bars if bar.get("close")]
    if len(rows) < spec.intraday_min_bars:
        return {
            "available": False,
            "reason": f"only {len(rows)} intraday bars; {spec.intraday_min_bars} needed",
        }
    values = [math.log(rows[index][1] / rows[index - 1][1]) for index in range(1, len(rows))]
    sigma = statistics.stdev(values) if len(values) > 2 else None
    change = (rows[-1][1] / rows[0][1] - 1.0) * 100.0
    return {
        "available": True,
        "bars": len(rows),
        "period": [rows[0][0], rows[-1][0]],
        "change_pct": round(change, 3),
        "vol_per_bar_pct": round(sigma * 100.0, 4) if sigma else None,
        "thin_evidence": len(rows) < 1000,
        "note": "intraday capture ke andar ka change hai (period dekho); horizon state nahi",
    }


def multi_timeframe_state(pair, bars, as_of, spec=None, intraday_bars=None):
    spec = spec or MTFSpec()
    rows = closes(bars)
    if len(rows) < spec.min_bars:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(rows)} daily bars; {spec.min_bars} needed",
        }

    states = {name: window_state(rows, days, spec) for name, days in spec.horizons.items()}
    clashes = conflicts(states)
    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "available": True,
        "observations": len(rows),
        "period": [rows[0][0], rows[-1][0]],
        "horizons": states,
        "conflicts": clashes,
        "intraday": intraday_state(intraday_bars, spec) if intraday_bars else {
            "available": False,
            "reason": "koi intraday capture nahi diya gaya",
        },
        "spec": spec.to_dict(),
        "limits": {
            "no_merge": "horizons ko jaan bujh kar merge nahi kiya — koi overall trend field nahi",
            "daily_only": "states daily bars se hain; intraday state alag aur thin hai",
            "z_meaning": "z = window return / (annualised vol * sqrt(window/252))",
        },
    }
