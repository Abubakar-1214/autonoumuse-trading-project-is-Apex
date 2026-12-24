"""Trend, momentum aur reversal — teen alag hypotheses, regime-conditioned.

Contract: apex/06_forecasting/04_trend_momentum/CONTEXT.md

Teen sawal alag hain aur inhein mila kar ek "trend score" nahi banaya jata:

    trend_continuation     channel breakout (55-din) — "trend jari rahega"
    momentum_persistence   skip-week 63-din momentum — "intermediate momentum chalega"
    reversal               ATR-stretched price — "short-term move palat jayega"

Har hypothesis apni **alag history** rakhti hai: usi rule ke purane signals, unke baad
ka realized forward return (spread cost ke baad), aur woh table **us waqt ke regime**
par conditioned (component 02 se, point-in-time).

Do cheezein jaan bujh kar aise hain:

    invalidation      har active hypothesis ke saath ek price level — kahan thesis ghalat
    no merge          koi overall score/field nahi; teeno jawab alag published hote hain

Aur ek: jo evidence maujood nahi (regime mein sample kam) woh `unavailable` hai, guess nahi.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from market_regime import RegimeSpec, efficiency_ratio, regime_series

LONG = "long"
SHORT = "short"
NONE = "none"
ACTIVE = "active"
INACTIVE = "inactive"

TREND_CONTINUATION = "trend_continuation"
MOMENTUM_PERSISTENCE = "momentum_persistence"
REVERSAL = "reversal"
HYPOTHESES = (TREND_CONTINUATION, MOMENTUM_PERSISTENCE, REVERSAL)
KINDS = {
    TREND_CONTINUATION: "continuation",
    MOMENTUM_PERSISTENCE: "continuation",
    REVERSAL: "reversal",
}

DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63}

# 01_integrity/07_instrument_intel/instruments/brokers/exness.json
POINT_SIZES = {"EURUSD": 0.00001, "XAUUSD": 0.001}


@dataclass(frozen=True)
class TrendSpec:
    breakout_lookback: int = 55
    atr_window: int = 14
    sma_window: int = 21
    momentum_lookback: int = 63
    momentum_skip: int = 5
    momentum_min_z: float = 0.5
    stretch_atr: float = 2.5
    reversal_buffer_atr: float = 1.0
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    min_samples: int = 30
    min_bars: int = 320

    def to_dict(self):
        return {
            "breakout_lookback": self.breakout_lookback,
            "atr_window": self.atr_window,
            "sma_window": self.sma_window,
            "momentum_lookback": self.momentum_lookback,
            "momentum_skip": self.momentum_skip,
            "momentum_min_z": self.momentum_min_z,
            "stretch_atr": self.stretch_atr,
            "reversal_buffer_atr": self.reversal_buffer_atr,
            "horizons": dict(self.horizons),
            "min_samples": self.min_samples,
            "min_bars": self.min_bars,
        }


def rows_from_bars(bars, as_of=None):
    """Daily bars -> sorted rows, sirf as_of tak (future bars chhod diye jate hain)."""
    cutoff = str(as_of)[:10] if as_of else None
    by_day = {}
    for bar in bars:
        close = bar.get("close")
        day = str(bar.get("time", ""))[:10]
        if not close or not day:
            continue
        if cutoff and day > cutoff:
            continue
        try:
            close = float(close)
        except (TypeError, ValueError):
            continue
        if close <= 0:
            continue
        high = bar.get("high")
        low = bar.get("low")
        spread = bar.get("spread")
        by_day[day] = {
            "date": day,
            "open": float(bar.get("open", close) or close),
            "high": float(high) if high else close,
            "low": float(low) if low else close,
            "close": close,
            "spread_points": float(spread) if spread is not None else None,
        }
    return [by_day[day] for day in sorted(by_day)]


def round_trip_cost_pct(row, point_size):
    """Ek round trip ka spread cost, percent mein — bar ke apne spread se."""
    spread = row.get("spread_points")
    if spread is None or not point_size or row["close"] <= 0:
        return None
    one_way = spread * point_size / row["close"] * 100.0
    return one_way * 2.0


def true_range(previous, row):
    high, low, prev_close = row["high"], row["low"], previous["close"]
    return max(high - low, abs(high - prev_close), abs(low - prev_close))


def atr(rows, window):
    if len(rows) < window + 1:
        return None
    ranges = [
        true_range(rows[index - 1], rows[index])
        for index in range(len(rows) - window, len(rows))
    ]
    value = statistics.fmean(ranges)
    return value if value > 0 else None


def sma(rows, window):
    if len(rows) < window:
        return None
    return statistics.fmean(row["close"] for row in rows[-window:])


def _no_invalidation(reason):
    return {"available": False, "reason": reason}


def _invalidation(price, basis, close, level):
    distance = round(abs(close - price) / level, 2) if level else None
    return {
        "available": True,
        "price": round(price, 5),
        "basis": basis,
        "distance_atr": distance,
    }


def signal_at(rows, index, spec):
    """Us ek bar par teeno hypotheses ka signal — sirf `rows[:index + 1]` se.

    Yeh function online hai: index ke baad ka koi bar ismein nahi aata.
    """
    history = rows[: index + 1]
    close = rows[index]["close"]
    level = atr(history, spec.atr_window)

    out = {}

    if index >= spec.breakout_lookback:
        prior = rows[index - spec.breakout_lookback: index]
        channel_high = max(row["high"] for row in prior)
        channel_low = min(row["low"] for row in prior)
        er = efficiency_ratio([row["close"] for row in history], 21)
        if close > channel_high:
            direction = LONG
        elif close < channel_low:
            direction = SHORT
        else:
            direction = NONE
        if direction == LONG:
            invalidation = _invalidation(
                channel_low,
                f"close wapas {spec.breakout_lookback}-din channel ke andar (prior low)",
                close,
                level,
            )
        elif direction == SHORT:
            invalidation = _invalidation(
                channel_high,
                f"close wapas {spec.breakout_lookback}-din channel ke andar (prior high)",
                close,
                level,
            )
        else:
            invalidation = _no_invalidation("koi breakout nahi — channel ke andar")
        out[TREND_CONTINUATION] = {
            "state": ACTIVE if direction != NONE else INACTIVE,
            "direction": direction,
            "features": {
                "channel_high": round(channel_high, 5),
                "channel_low": round(channel_low, 5),
                "efficiency_ratio": er,
                "atr": round(level, 5) if level else None,
                "close": round(close, 5),
            },
            "invalidation": invalidation,
        }
    else:
        out[TREND_CONTINUATION] = {
            "state": INACTIVE,
            "direction": NONE,
            "features": {
                "channel_high": None,
                "channel_low": None,
                "efficiency_ratio": None,
                "atr": round(level, 5) if level else None,
                "close": round(close, 5),
            },
            "invalidation": _no_invalidation(
                f"{spec.breakout_lookback} bars se kam history"
            ),
        }

    momentum_need = spec.momentum_lookback + spec.momentum_skip + 1
    if index >= momentum_need:
        start_index = index - spec.momentum_skip - spec.momentum_lookback
        end_index = index - spec.momentum_skip
        start_price = rows[start_index]["close"]
        end_price = rows[end_index]["close"]
        roc = end_price / start_price - 1.0
        window_returns = [
            math.log(rows[spot]["close"] / rows[spot - 1]["close"])
            for spot in range(start_index + 1, end_index + 1)
        ]
        sigma = statistics.stdev(window_returns) if len(window_returns) > 2 else None
        z = None
        if sigma and sigma > 0:
            z = roc / (sigma * math.sqrt(len(window_returns)))
        if z is None:
            direction = NONE
        elif z >= spec.momentum_min_z:
            direction = LONG
        elif z <= -spec.momentum_min_z:
            direction = SHORT
        else:
            direction = NONE
        if direction == LONG:
            invalidation = _invalidation(
                start_price,
                "momentum window ka start price; is se neeche momentum ka sign palat jata hai",
                close,
                level,
            )
        elif direction == SHORT:
            invalidation = _invalidation(
                start_price,
                "momentum window ka start price; is se ooper momentum ka sign palat jata hai",
                close,
                level,
            )
        else:
            invalidation = _no_invalidation("momentum window chhota ya z band ke andar")
        out[MOMENTUM_PERSISTENCE] = {
            "state": ACTIVE if direction != NONE else INACTIVE,
            "direction": direction,
            "features": {
                "roc_pct": round(roc * 100.0, 2),
                "z": round(z, 2) if z is not None else None,
                "window_start": rows[start_index]["date"],
                "window_end": rows[end_index]["date"],
                "start_price": round(start_price, 5),
                "skipped_days": spec.momentum_skip,
                "atr": round(level, 5) if level else None,
            },
            "invalidation": invalidation,
        }
    else:
        out[MOMENTUM_PERSISTENCE] = {
            "state": INACTIVE,
            "direction": NONE,
            "features": {
                "roc_pct": None,
                "z": None,
                "window_start": None,
                "window_end": None,
                "start_price": None,
                "skipped_days": spec.momentum_skip,
                "atr": round(level, 5) if level else None,
            },
            "invalidation": _no_invalidation(
                f"{momentum_need} bars se kam history"
            ),
        }

    middle = sma(history, spec.sma_window)
    stretch = None
    if middle is not None and level:
        stretch = (close - middle) / level
    if stretch is None:
        direction = NONE
    elif stretch >= spec.stretch_atr:
        direction = SHORT
    elif stretch <= -spec.stretch_atr:
        direction = LONG
    else:
        direction = NONE
    if direction == LONG:
        stop = rows[index]["low"] - spec.reversal_buffer_atr * level
        invalidation = _invalidation(
            stop,
            "signal bar ka low minus buffer ATR; us se neeche close = reversal ke khilaf continuation",
            close,
            level,
        )
    elif direction == SHORT:
        stop = rows[index]["high"] + spec.reversal_buffer_atr * level
        invalidation = _invalidation(
            stop,
            "signal bar ka high plus buffer ATR; us se ooper close = reversal ke khilaf continuation",
            close,
            level,
        )
    else:
        invalidation = _no_invalidation(
            f"stretch {spec.stretch_atr} ATR ke andar hai"
        )
    out[REVERSAL] = {
        "state": ACTIVE if direction != NONE else INACTIVE,
        "direction": direction,
        "features": {
            "sma": round(middle, 5) if middle else None,
            "stretch_atr": round(stretch, 2) if stretch is not None else None,
            "atr": round(level, 5) if level else None,
            "close": round(close, 5),
        },
        "invalidation": invalidation,
    }
    return out


def _baseline(rows, horizon, regime_by_date):
    """Har bar ka forward direction aur us waqt ka regime (unconditional baseline)."""
    out = []
    for index in range(len(rows) - horizon):
        raw = rows[index + horizon]["close"] / rows[index]["close"] - 1.0
        out.append((regime_by_date.get(rows[index]["date"]), raw > 0))
    return out


def _rate(value):
    return round(value, 3) if value is not None else None


def summarize(outcomes, baseline_up_rate, spec):
    """Outcomes ki list -> hit rates (gross aur cost ke baad) + baseline ke muqable edge."""
    n = len(outcomes)
    if n < spec.min_samples:
        return {
            "available": False,
            "n": n,
            "min_samples": spec.min_samples,
            "reason": f"sirf {n} samples; {spec.min_samples} chahiye",
        }
    nets = [row["net"] for row in outcomes]
    gross = [row["gross"] for row in outcomes]
    hit_gross = sum(1 for value in gross if value > 0) / n
    hit_net = sum(1 for value in nets if value > 0) / n
    return {
        "available": True,
        "n": n,
        "hit_rate_gross": _rate(hit_gross),
        "hit_rate_net": _rate(hit_net),
        "mean_net_pct": round(statistics.fmean(nets), 4),
        "median_net_pct": round(statistics.median(nets), 4),
        "baseline_up_rate": _rate(baseline_up_rate),
        "edge_net": round(hit_net - baseline_up_rate, 3),
    }


def _split_stability(outcomes, baseline_up_rate, spec):
    if len(outcomes) < 2 * spec.min_samples:
        return {
            "available": False,
            "reason": f"stability ke liye {2 * spec.min_samples} samples chahiye; {len(outcomes)} hain",
        }
    ordered = sorted(outcomes, key=lambda row: row["index"])
    middle = len(ordered) // 2
    first = summarize(ordered[:middle], baseline_up_rate, spec)
    second = summarize(ordered[middle:], baseline_up_rate, spec)
    if not first.get("available") or not second.get("available"):
        return {
            "available": False,
            "reason": "ek half mein sample min_samples se kam hai",
        }
    return {
        "available": True,
        "first_half": {"n": first["n"], "hit_rate_net": first["hit_rate_net"], "edge_net": first["edge_net"]},
        "second_half": {"n": second["n"], "hit_rate_net": second["hit_rate_net"], "edge_net": second["edge_net"]},
        "same_side": (first["edge_net"] > 0) == (second["edge_net"] > 0),
    }


def hypothesis_outcomes(rows, key, horizon, signals, regime_by_date, point_size):
    """Ek hypothesis ke realized signals: [(index, regime, gross, net)] — future data ko chhoo kar."""
    out = []
    for index in range(len(rows) - horizon):
        signal = signals[index][key]
        if signal["state"] != ACTIVE:
            continue
        cost = round_trip_cost_pct(rows[index], point_size)
        if cost is None:
            continue
        raw = (rows[index + horizon]["close"] / rows[index]["close"] - 1.0) * 100.0
        sign = 1.0 if signal["direction"] == LONG else -1.0
        gross = sign * raw
        out.append(
            {
                "index": index,
                "regime": regime_by_date.get(rows[index]["date"]),
                "direction": signal["direction"],
                "gross": gross,
                "net": gross - cost,
            }
        )
    return out


def horizon_evidence(rows, key, horizon, signals, regime_by_date, spec, point_size):
    outcomes = hypothesis_outcomes(rows, key, horizon, signals, regime_by_date, point_size)
    base_rows = _baseline(rows, horizon, regime_by_date)
    overall_base = sum(1 for _, up in base_rows if up) / len(base_rows) if base_rows else 0.0

    regimes = sorted({regime for regime, _ in base_rows if regime})
    by_regime = {}
    for regime in regimes:
        subset = [row for row in outcomes if row["regime"] == regime]
        base = [up for r, up in base_rows if r == regime]
        rate = sum(1 for up in base if up) / len(base) if base else 0.0
        by_regime[regime] = summarize(subset, rate, spec)

    current_regime = regime_by_date.get(rows[-1]["date"])
    if current_regime is None:
        this_regime = {"available": False, "reason": "current bar ka regime label nahi"}
    elif current_regime not in by_regime:
        this_regime = {
            "available": False,
            "regime": current_regime,
            "reason": "is regime mein history nahi",
        }
    else:
        this_regime = dict(by_regime[current_regime])
        this_regime["regime"] = current_regime

    return {
        "days": horizon,
        "expires_days": horizon,
        "overall": summarize(outcomes, overall_base, spec),
        "by_regime": by_regime,
        "this_regime": this_regime,
        "stability": _split_stability(outcomes, overall_base, spec),
    }


def crowding_context(record, as_of):
    if not record:
        return {"available": False, "reason": "crowding state nahi diya gaya"}
    if not record.get("available"):
        return {"available": False, "reason": record.get("reason", "crowding state unavailable")}
    if str(record.get("as_of", ""))[:10] > as_of:
        return {"available": False, "reason": "crowding state as_of ke baad ka hai"}
    return {
        "available": True,
        "as_of": record.get("as_of"),
        "label": record.get("label"),
        "score": record.get("score"),
        "squeeze_side": (record.get("scenarios") or {}).get("squeeze_side"),
        "note": "crowding trigger nahi, context hai — timing yahan se nahi aati",
    }


def trend_momentum_state(pair, bars, as_of, spec=None, point_size=None, crowding=None):
    spec = spec or TrendSpec()
    as_of_text = str(as_of)[:10]
    rows = rows_from_bars(bars, as_of_text)
    if len(rows) < spec.min_bars:
        return {
            "pair": pair,
            "as_of": as_of_text,
            "available": False,
            "reason": f"only {len(rows)} daily bars; {spec.min_bars} needed",
            "hypotheses": {},
            "limits": {"reason": f"only {len(rows)} daily bars; {spec.min_bars} needed"},
        }

    point_size = POINT_SIZES.get(pair) if point_size is None else point_size
    regime_rows = [(row["date"], row["close"]) for row in rows]
    regime_by_date = {
        entry["date"]: entry["regime"]
        for entry in regime_series(regime_rows, RegimeSpec())
        if entry.get("regime")
    }
    current_regime = regime_by_date.get(rows[-1]["date"])

    signals = [signal_at(rows, index, spec) for index in range(len(rows))]

    hypotheses = {}
    for key in HYPOTHESES:
        horizons = {
            name: horizon_evidence(
                rows, key, days, signals, regime_by_date, spec, point_size
            )
            for name, days in spec.horizons.items()
        }
        latest = signals[-1][key]
        hypotheses[key] = {
            "kind": KINDS[key],
            "state": latest["state"],
            "direction": latest["direction"],
            "features": latest["features"],
            "invalidation": latest["invalidation"],
            "horizons": horizons,
        }

    costs = [
        value
        for value in (round_trip_cost_pct(row, point_size) for row in rows)
        if value is not None
    ]
    return {
        "pair": pair,
        "as_of": as_of_text,
        "available": True,
        "data_through": rows[-1]["date"],
        "observations": len(rows),
        "period": [rows[0]["date"], rows[-1]["date"]],
        "regime": current_regime,
        "hypotheses": hypotheses,
        "cost_bps_round_trip": round(statistics.median(costs) * 100.0, 2) if costs else None,
        "context": crowding_context(crowding, as_of_text),
        "spec": spec.to_dict(),
        "limits": {
            "not_a_forecast": "yeh empirical frequencies hain (is pair ki history mein signal ke baad kya hua) — calibrated probability 09_calibration ka kaam hai",
            "regime_conditioned": "har evidence table us waqt ke regime par conditioned hai; ek regime ka pattern doosre par apply nahi hota",
            "costs": "net = signed forward return − round-trip spread (bar ke spread points × point size)",
            "separate_hypotheses": "teen hypotheses alag rules aur alag history rakhti hain; koi merged score nahi",
            "in_sample": "yeh usi daily-bar window ka in-sample evidence hai, forward test nahi",
            "online": "har signal aur regime label sirf us waqt tak ke data se banta hai",
        },
    }
