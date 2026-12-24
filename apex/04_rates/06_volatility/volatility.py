"""Realized volatility, vol regime aur jump risk — humare apne bars se.

Contract: apex/04_rates/06_volatility/CONTEXT.md

Yeh component jaan bujh kar **sirf realized** hai. FX implied vol (ATM, risk reversal,
butterfly) ka koi approved source nahi, is liye jab koi "implied vol" poochhe to record
`implied.available = false` kehta hai aur wajah likhta hai. VIX maujood hai, magar woh
equity vol hai — usay FX implied vol kehna wohi ghalti hai jisse yeh layer bachna
chahti hai, is liye woh sirf `implied.reference` ke tor par aata hai.

Jumps: Lee-Mykland ka saada version. Har return ko uske **local** (ex-ante) sigma se
taqseem karte hain, poore sample ki sigma se nahi — warna ek hi bara move poore sample ka
sigma bara kar deta hai aur agla jump chhup jata hai. Threshold `jump_z` (default 4).

Aur ek number jo aksar chhorte hain: jumps ka **total variance mein hissa**. Do market
ek hi vol dikha sakte hain, magar ek mein 30% variance 5 din se aa raha ho aur doosre
mein har din thora thora — risk ka matlab dono mein mukhtalif hai.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

CALM = "calm"
NORMAL = "normal"
ELEVATED = "elevated"
STRESSED = "stressed"

EXPANDING = "expanding"
CONTRACTING = "contracting"
STEADY = "steady"

TRADING_DAYS = 252


@dataclass(frozen=True)
class VolSpec:
    short_window: int = 21
    long_window: int = 63
    local_window: int = 21
    jump_z: float = 4.0
    expansion_floor: float = 1.25
    contraction_ceiling: float = 0.8

    def to_dict(self):
        return {
            "short_window": self.short_window,
            "long_window": self.long_window,
            "local_window": self.local_window,
            "jump_z": self.jump_z,
            "expansion_floor": self.expansion_floor,
            "contraction_ceiling": self.contraction_ceiling,
        }


def closes(bars):
    return [(str(bar.get("time", ""))[:10], float(bar["close"])) for bar in bars if bar.get("close")]


def log_returns(rows):
    out = []
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous > 0 and rows[index][1] > 0:
            out.append((rows[index][0], math.log(rows[index][1] / previous)))
    return out


def annualised(values, window=None):
    """Sample stdev of log returns, annualised to percent. Window = last N returns."""
    sample = values[-window:] if window else values
    if len(sample) < 3:
        return None
    return round(statistics.stdev(sample) * math.sqrt(TRADING_DAYS) * 100.0, 3)


def rolling_vol(returns, window):
    values = [value for _, value in returns]
    series = []
    for end in range(window, len(values) + 1):
        vol = annualised(values[:end], window)
        if vol is not None:
            series.append(vol)
    return series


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


def regime(current, history):
    """Relative to this capture's own rolling history — absolute bands nahi."""
    if current is None or not history:
        return None
    if current >= quantile(history, 0.90):
        return STRESSED
    if current >= quantile(history, 0.66):
        return ELEVATED
    if current <= quantile(history, 0.33):
        return CALM
    return NORMAL


def expansion(short, long, spec=None):
    spec = spec or VolSpec()
    if not short or not long:
        return {"label": None, "ratio": None}
    ratio = round(short / long, 3)
    if ratio >= spec.expansion_floor:
        label = EXPANDING
    elif ratio <= spec.contraction_ceiling:
        label = CONTRACTING
    else:
        label = STEADY
    return {"label": label, "ratio": ratio}


def detect_jumps(returns, spec=None):
    """Local-sigma jump test, plus how much of total variance they carry."""
    spec = spec or VolSpec()
    values = [value for _, value in returns]
    dates = [day for day, _ in returns]
    jumps = []
    for index in range(spec.local_window, len(values)):
        window = values[index - spec.local_window:index]
        sigma = statistics.stdev(window) if len(window) > 2 else 0.0
        if sigma <= 0:
            continue
        z = values[index] / sigma
        if abs(z) > spec.jump_z:
            jumps.append(
                {
                    "date": dates[index],
                    "return_pct": round((math.exp(values[index]) - 1.0) * 100.0, 3),
                    "z": round(z, 2),
                }
            )

    total = sum(value * value for value in values)
    jump_set = {jump["date"] for jump in jumps}
    jump_variance = sum(
        value * value for day, value in zip(dates, values) if day in jump_set
    )
    biggest = sorted(jumps, key=lambda jump: abs(jump["z"]), reverse=True)[:5]
    return {
        "count": len(jumps),
        "threshold_z": spec.jump_z,
        "per_year": round(len(jumps) / max(len(values) / TRADING_DAYS, 1e-9), 2),
        "share_of_variance": round(jump_variance / total, 3) if total else None,
        "biggest": biggest,
        "recent": jumps[-3:],
    }


def vol_state(instrument, bars, as_of, implied_reference=None, spec=None):
    spec = spec or VolSpec()
    rows = closes(bars)
    returns = log_returns(rows)
    values = [value for _, value in returns]
    if len(values) < spec.long_window + 5:
        return {
            "instrument": instrument,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(values)} returns; {spec.long_window + 5} needed",
        }

    short_vol = annualised(values, spec.short_window)
    long_vol = annualised(values, spec.long_window)
    history = rolling_vol(returns, spec.short_window)
    current_regime = regime(short_vol, history)
    percentile = (
        round(sum(1 for vol in history if vol <= short_vol) / len(history), 3) if history else None
    )

    return {
        "instrument": instrument,
        "as_of": str(as_of)[:10],
        "available": True,
        "observations": len(values),
        "period": [rows[0][0], rows[-1][0]],
        "realized": {
            "short": short_vol,
            "long": long_vol,
            "short_window": spec.short_window,
            "long_window": spec.long_window,
            "history_percentile": percentile,
            "history_points": len(history),
        },
        "regime": current_regime,
        "expansion": expansion(short_vol, long_vol, spec),
        "jumps": detect_jumps(returns, spec),
        "implied": {
            "available": False,
            "reason": "FX implied vol (ATM / RR / BF) ka koi approved source nahi",
            "reference": implied_reference,
            "reference_note": "VIX equity vol hai — FX implied vol nahi",
            "variance_risk_premium": "FX ke liye compute nahi ho sakta; reference par bhi nahi",
        },
        "spec": spec.to_dict(),
        "limits": {
            "daily": "vol daily bars se hai; intraday path (open/close order) nahi dikhta",
            "forecast": "yeh realized vol hai, forecast nahi — regime label bhi hindsight distribution se",
            "single_venue": "bars ek broker ki feed se hain",
        },
    }
