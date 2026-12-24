"""Market regime: trend/range × volatility, sirf online features se.

Contract: apex/06_forecasting/02_market_regime/CONTEXT.md

Sab se bara khatra is layer mein yeh hai: **regime ko baad mein label karna.** Jab market
gir jata hai to sab kehte hain "crisis regime tha" — magar us waqt system ko kya pata tha?
Is liye har label sirf us waqt tak ke data se banta hai:

    efficiency ratio   |net move| / sum(|moves|) over 21 bars  -> trend vs range
    vol percentile     aaj ki vol, pichhli vol history ke muqable -> calm/normal/stressed

Donoin online hain: index i ka label sirf i tak ka data dekhta hai. Aur transition alert
mein `uncertainty` field hai — regime badalna ek process hai, ek din ka switch nahi.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

TREND = "trend"
RANGE = "range"
TRANSITION = "transition"

CALM = "calm"
NORMAL = "normal"
STRESSED = "stressed"

MIN_VOL_HISTORY = 60


@dataclass(frozen=True)
class RegimeSpec:
    er_window: int = 21
    trend_er: float = 0.35
    range_er: float = 0.20
    vol_window: int = 21
    vol_lookback: int = 252
    calm_quantile: float = 0.33
    stressed_quantile: float = 0.66
    transition_lookback: int = 5
    min_bars: int = 300

    def to_dict(self):
        return {
            "er_window": self.er_window,
            "trend_er": self.trend_er,
            "range_er": self.range_er,
            "vol_window": self.vol_window,
            "vol_lookback": self.vol_lookback,
            "calm_quantile": self.calm_quantile,
            "stressed_quantile": self.stressed_quantile,
            "transition_lookback": self.transition_lookback,
            "min_bars": self.min_bars,
        }


def closes(bars):
    rows = []
    for bar in bars:
        close = bar.get("close")
        day = str(bar.get("time", ""))[:10]
        if close and day:
            rows.append((day, float(close)))
    return sorted(rows)


def efficiency_ratio(prices, window):
    """|net move| / sum absolute moves — 1 ka matlab seedha trend, 0 ka matlab shor."""
    if len(prices) < window + 1:
        return None
    segment = prices[-(window + 1):]
    net = abs(segment[-1] - segment[0])
    path = sum(abs(segment[index + 1] - segment[index]) for index in range(window))
    if path == 0:
        return 0.0
    return round(net / path, 4)


def rolling_vol(prices, window):
    if len(prices) < window + 1:
        return None
    returns = [
        math.log(prices[index] / prices[index - 1])
        for index in range(len(prices) - window, len(prices))
    ]
    if len(returns) < 3:
        return None
    return statistics.stdev(returns) * math.sqrt(252) * 100.0


def quantile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def trend_label(er, spec):
    if er is None:
        return None
    if er >= spec.trend_er:
        return TREND
    if er <= spec.range_er:
        return RANGE
    return TRANSITION


def vol_label(vol, history, spec):
    if vol is None or len(history) < MIN_VOL_HISTORY:
        return None
    if vol <= quantile(history, spec.calm_quantile):
        return CALM
    if vol >= quantile(history, spec.stressed_quantile):
        return STRESSED
    return NORMAL


def regime_series(rows, spec):
    """Har bar (window pura hone ke baad) ka online label."""
    prices = [value for _, value in rows]
    series = []
    vol_values = []
    for index in range(max(spec.er_window, spec.vol_window) + 1, len(prices) + 1):
        window_prices = prices[:index]
        er = efficiency_ratio(window_prices, spec.er_window)
        vol = rolling_vol(window_prices, spec.vol_window)
        history = vol_values[-spec.vol_lookback:]
        series.append(
            {
                "date": rows[index - 1][0],
                "efficiency_ratio": er,
                "trend": trend_label(er, spec),
                "vol": round(vol, 2) if vol is not None else None,
                "vol_regime": vol_label(vol, history, spec),
            }
        )
        if vol is not None:
            vol_values.append(vol)
    for row in series:
        if row["trend"] and row["vol_regime"]:
            row["regime"] = f"{row['trend']}_{row['vol_regime']}"
        else:
            row["regime"] = None
    return series


def transitions(series, spec):
    labels = [row["trend"] for row in series if row["trend"]]
    if len(labels) < 2:
        return {"count": 0, "spells": {}, "last_change": None}
    changes = 0
    spells = {}
    current = labels[0]
    length = 1
    last_change_index = None
    for index in range(1, len(labels)):
        if labels[index] == current:
            length += 1
        else:
            spells.setdefault(current, []).append(length)
            changes += 1
            last_change_index = index
            current = labels[index]
            length = 1
    spells.setdefault(current, []).append(length)
    recent_change = (
        len(labels) - last_change_index if last_change_index is not None else None
    )
    return {
        "count": changes,
        "bars": len(labels),
        "flip_rate": round(changes / len(labels), 3),
        "spells": {key: round(statistics.fmean(values), 1) for key, values in spells.items()},
        "last_change_bars_ago": recent_change,
        "transition_alert": recent_change is not None and recent_change <= spec.transition_lookback,
    }


def market_regime_state(pair, bars, as_of, spec=None):
    spec = spec or RegimeSpec()
    rows = closes(bars)
    if len(rows) < spec.min_bars:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(rows)} bars; {spec.min_bars} needed",
        }

    series = regime_series(rows, spec)
    if not series or series[-1]["regime"] is None:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "regime label banane ke liye kaafi history nahi",
        }

    current = series[-1]
    changes = transitions(series, spec)
    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "available": True,
        "regime": current["regime"],
        "trend": current["trend"],
        "vol_regime": current["vol_regime"],
        "features": {
            "efficiency_ratio": current["efficiency_ratio"],
            "vol_ann_pct": current["vol"],
        },
        "history": series[-20:],
        "transitions": changes,
        "transition_uncertainty": (
            "regime badalna process hai; `transition_alert` sirf haal ka signal hai, switch ka elaan nahi"
        ),
        "bands": {
            "trend_er": spec.trend_er,
            "range_er": spec.range_er,
            "calm_quantile": spec.calm_quantile,
            "stressed_quantile": spec.stressed_quantile,
            "note": "vol bands isi series ke quantiles hain — absolute thresholds nahi",
        },
        "spec": spec.to_dict(),
        "limits": {
            "online_only": "har label sirf us waqt tak ke data se; hindsight label nahi",
            "two_axes": "trend aur vol alag naape jate hain, ek score mein mila kar nahi",
            "min_history": f"vol regime ke liye {MIN_VOL_HISTORY} pichhli vol readings chahiye",
        },
    }
