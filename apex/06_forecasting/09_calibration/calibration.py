"""Probabilistic forecast: quantile bands aur unki walk-forward calibration.

Contract: apex/06_forecasting/09_calibration/CONTEXT.md

Do sawal, do jawab:

    1. agle h bars mein return kahan ho sakta hai?   -> 10/25/50/75/90 quantile band + P(up)
    2. jo band hum dikha rahe hain woh sach mein 80% / 50% dafa hit hua?  -> walk-forward coverage

Band ka shape random-walk vol scaling par khara hai:

    r_{j, j+h} = sigma_j * sqrt(h) * eps_j

`sigma_j` us waqt ki realized vol hai (max(21, h) bars, point-in-time), aur `eps` ka table sirf un
outcomes se banta hai jo bar i par **pehle se maloom** the (j + h <= i). Isi liye
in-sample calibration mumkin hi nahi: har forecast apne se pehle ke outcomes se banta
hai, aur calibration usi forecast ko agle outcome par tolta hai.

Conditioning: agar 04_trend_momentum ka momentum signal active hai (long/short) aur us
cell mein kaafi resolved outcomes hain, to quantiles us cell se aate hain (`conditional`);
warna poore pool se (`unconditional`) — aur record mein likha hota hai kaun sa table laga.
Regime (02) ke andar calibration alag report hoti hai: ek hi model ek regime mein
calibrated ho sakta hai aur doosre mein toota hua.

Baseline random walk: P(up) = 0.5 aur normal quantiles sigma*sqrt(h). Brier skill uske
muqable hai. Bina baseline ke "skill" ka koi dawa nahi.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from market_regime import RegimeSpec, market_regime_state, regime_series
from multi_timeframe import multi_timeframe_state
from trend_momentum import (
    MOMENTUM_PERSISTENCE,
    TrendSpec,
    rows_from_bars,
    signal_at,
)

LONG = "long"
SHORT = "short"
NONE = "none"

DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63}
QUANTILE_LEVELS = (0.10, 0.25, 0.50, 0.75, 0.90)
# (record key, nominal coverage, lower quantile level, upper quantile level)
BANDS = (
    ("50", 0.50, 0.25, 0.75),
    ("80", 0.80, 0.10, 0.90),
)


@dataclass(frozen=True)
class CalibrationSpec:
    vol_window: int = 21
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    quantiles: tuple = QUANTILE_LEVELS
    min_samples: int = 250
    conditional_min_samples: int = 60
    min_calibration_n: int = 30
    regime_min_samples: int = 30
    min_bars: int = 320
    signal: str = MOMENTUM_PERSISTENCE

    def to_dict(self):
        return {
            "vol_window": self.vol_window,
            "vol_window_rule": "max(vol_window, horizon)",
            "horizons": dict(self.horizons),
            "quantiles": list(self.quantiles),
            "min_samples": self.min_samples,
            "conditional_min_samples": self.conditional_min_samples,
            "min_calibration_n": self.min_calibration_n,
            "regime_min_samples": self.regime_min_samples,
            "min_bars": self.min_bars,
            "signal": self.signal,
        }


def _level_key(level):
    return str(int(round(level * 100)))


def daily_sigmas(rows, window):
    """sigma[i] = board i par khatam hone wali `window` log returns ka stdev; warna None."""
    out = [None] * len(rows)
    returns = []
    for index in range(1, len(rows)):
        previous = rows[index - 1]["close"]
        current = rows[index]["close"]
        if previous <= 0 or current <= 0:
            returns.append(None)
            continue
        returns.append(math.log(current / previous))
        chunk = [value for value in returns[-window:] if value is not None]
        if len(returns) >= window and len(chunk) == window:
            sigma = statistics.stdev(chunk)
            out[index] = sigma if sigma > 0 else None
    return out


def standardised_outcomes(rows, horizon, sigmas):
    """eps[j] = forward log return / (sigma[j] * sqrt(h)); sirf jahan outcome maujood ho."""
    out = [None] * len(rows)
    root = math.sqrt(horizon)
    for index in range(len(rows) - horizon):
        sigma = sigmas[index]
        if not sigma:
            continue
        start = rows[index]["close"]
        end = rows[index + horizon]["close"]
        if start <= 0 or end <= 0:
            continue
        out[index] = math.log(end / start) / (sigma * root)
    return out


def momentum_directions(rows, spec, trend_spec=None):
    """04 ke momentum signal ka direction har bar par — sirf us bar tak ka data dekh kar."""
    trend_spec = trend_spec or TrendSpec()
    out = [NONE] * len(rows)
    for index in range(len(rows)):
        out[index] = signal_at(rows, index, trend_spec)[spec.signal]["direction"]
    return out


def regime_by_index(rows, regime_spec=None):
    """02 ka online regime label har bar par (jahan pura ho)."""
    regime_spec = regime_spec or RegimeSpec()
    pairs = [(row["date"], row["close"]) for row in rows]
    label = {
        entry["date"]: entry["regime"]
        for entry in regime_series(pairs, regime_spec)
        if entry.get("regime")
    }
    return [label.get(row["date"]) for row in rows]


def _ordered_quantiles(values, levels):
    """Sorted values par linear-interpolation quantiles (wohi tareeqa jo 02 use karta hai)."""
    ordered = sorted(values)
    count = len(ordered)
    out = {}
    for level in levels:
        if count == 1:
            out[level] = ordered[0]
            continue
        position = level * (count - 1)
        low = int(position)
        high = min(low + 1, count - 1)
        weight = position - low
        out[level] = ordered[low] * (1.0 - weight) + ordered[high] * weight
    return out


def _share_above_zero(values):
    if not values:
        return None
    return sum(1 for value in values if value > 0) / len(values)


def _pools(eps, directions, upto, spec):
    """Pool = eps[j] un tamam j ka jinka outcome bar `upto` tak resolve ho chuka (j + h <= upto)."""
    pool_all = []
    pool_dir = {LONG: [], SHORT: []}
    for index in range(spec.vol_window, upto + 1):
        if index >= len(eps):
            break
        value = eps[index]
        if value is None:
            continue
        pool_all.append(value)
        direction = directions[index]
        if direction in pool_dir:
            pool_dir[direction].append(value)
    return pool_all, pool_dir


def _choose_table(pool_all, pool_dir, direction, spec):
    """Conditional cell agar kaafi outcome hain; warna poora pool + wajah."""
    if direction in (LONG, SHORT):
        cell = pool_dir.get(direction, [])
        if len(cell) >= spec.conditional_min_samples:
            return cell, "conditional", None
        return pool_all, "unconditional", (
            f"cell '{direction}' mein {len(cell)} outcomes; {spec.conditional_min_samples} chahiye"
        )
    return pool_all, "unconditional", "momentum signal inactive (none)"


def forecast_at_index(rows, index, horizon, sigmas, directions, spec):
    """Bar `index` par agle `horizon` bars ka forecast — sirf resolved outcomes se."""
    eps = standardised_outcomes(rows, horizon, sigmas)
    pool_all, pool_dir = _pools(eps, directions, index - horizon, spec)
    sigma = sigmas[index]
    if not sigma:
        return {"available": False, "reason": "is bar par vol compute nahi hui"}
    if len(pool_all) < spec.min_samples:
        return {
            "available": False,
            "reason": f"pool mein {len(pool_all)} outcomes; {spec.min_samples} chahiye",
        }

    table, basis, why = _choose_table(pool_all, pool_dir, directions[index], spec)
    scale = sigma * math.sqrt(horizon)
    raw = _ordered_quantiles(table, spec.quantiles)
    quantiles_pct = {
        _level_key(level): round(scale * value * 100.0, 4) for level, value in raw.items()
    }
    bands_pct = {
        key: [quantiles_pct[_level_key(low)], quantiles_pct[_level_key(high)]]
        for key, _nominal, low, high in BANDS
    }
    return {
        "available": True,
        "as_of_bar": rows[index]["date"],
        "days": horizon,
        "vol_daily_pct": round(sigma * 100.0, 3),
        "scale_pct": round(scale * 100.0, 3),
        "conditioning": {
            "signal": spec.signal,
            "direction": directions[index],
            "basis": basis,
            "table_n": len(table),
            "fallback_reason": why,
        },
        "quantiles_pct": quantiles_pct,
        "bands_pct": bands_pct,
        "p_up": round(_share_above_zero(table), 3),
        "pool": {
            "n": len(pool_all),
            "outcomes_through": rows[index]["date"],
        },
    }


def _new_acc():
    return {
        "n": 0,
        "conditional_used": 0,
        "inside": {"50": 0, "80": 0},
        "below": {"50": 0, "80": 0},
        "above": {"50": 0, "80": 0},
        "rw_inside": {"50": 0, "80": 0},
        "brier_model": 0.0,
        "brier_unconditional": 0.0,
        "brier_random_walk": 0.0,
        "pinball_model": 0.0,
        "pinball_random_walk": 0.0,
        "first_date": None,
        "last_date": None,
    }


def _pinball(forecast, realized, level):
    if realized >= forecast:
        return level * (realized - forecast)
    return (1.0 - level) * (forecast - realized)


def _score(acc, realized, model_q, rw_q, p_model, p_unconditional, spec, conditional, date):
    y = 1.0 if realized > 0 else 0.0
    acc["n"] += 1
    if conditional:
        acc["conditional_used"] += 1
    acc["brier_model"] += (p_model - y) ** 2
    acc["brier_unconditional"] += (p_unconditional - y) ** 2
    acc["brier_random_walk"] += (0.5 - y) ** 2
    for level in spec.quantiles:
        acc["pinball_model"] += _pinball(model_q[level], realized, level)
        acc["pinball_random_walk"] += _pinball(rw_q[level], realized, level)
    for key, _nominal, low_level, high_level in BANDS:
        low, high = model_q[low_level], model_q[high_level]
        if low <= realized <= high:
            acc["inside"][key] += 1
        elif realized < low:
            acc["below"][key] += 1
        else:
            acc["above"][key] += 1
        if rw_q[low_level] <= realized <= rw_q[high_level]:
            acc["rw_inside"][key] += 1
    if acc["first_date"] is None:
        acc["first_date"] = date
    acc["last_date"] = date


def _summarise(acc, spec, horizon):
    n = acc["n"]
    if n < spec.min_calibration_n:
        return {
            "available": False,
            "n": n,
            "reason": f"sirf {n} walk-forward forecasts; {spec.min_calibration_n} chahiye",
        }
    coverage = {}
    for key, nominal, _low, _high in BANDS:
        coverage[key] = {
            "nominal": nominal,
            "realized": round(acc["inside"][key] / n, 3),
            "below": round(acc["below"][key] / n, 3),
            "above": round(acc["above"][key] / n, 3),
        }
    rw_coverage = {key: round(acc["rw_inside"][key] / n, 3) for key, _nominal, _lo, _hi in BANDS}
    brier_model = acc["brier_model"] / n
    brier_unconditional = acc["brier_unconditional"] / n
    brier_random_walk = acc["brier_random_walk"] / n
    levels = len(spec.quantiles)
    calibration_error = max(
        abs(coverage[key]["realized"] - nominal) for key, nominal, _lo, _hi in BANDS
    )
    return {
        "available": True,
        "n": n,
        "effective_n": round(n / horizon, 1),
        "period": [acc["first_date"], acc["last_date"]],
        "coverage": coverage,
        "random_walk_coverage": rw_coverage,
        "brier": {
            "model": round(brier_model, 4),
            "unconditional": round(brier_unconditional, 4),
            "random_walk": round(brier_random_walk, 4),
            "skill_vs_random_walk": round(1.0 - brier_model / brier_random_walk, 4)
            if brier_random_walk
            else None,
            "skill_vs_unconditional": round(1.0 - brier_model / brier_unconditional, 4)
            if brier_unconditional
            else None,
        },
        "pinball": {
            "model": round(acc["pinball_model"] / (n * levels), 5),
            "random_walk": round(acc["pinball_random_walk"] / (n * levels), 5),
        },
        "calibration_error": round(calibration_error, 3),
        "conditional_share": round(acc["conditional_used"] / n, 3),
    }


def _regime_cells(by_regime, spec):
    cells = {}
    thin = {}
    for name, acc in sorted(by_regime.items()):
        n = acc["n"]
        if n < spec.regime_min_samples:
            thin[name] = n
            continue
        brier_model = acc["brier_model"] / n
        brier_random_walk = acc["brier_random_walk"] / n
        cells[name] = {
            "n": n,
            "coverage_80": round(acc["inside"]["80"] / n, 3),
            "brier_model": round(brier_model, 4),
            "brier_random_walk": round(brier_random_walk, 4),
            "skill_vs_random_walk": round(1.0 - brier_model / brier_random_walk, 4)
            if brier_random_walk
            else None,
        }
    return {"min_samples": spec.regime_min_samples, "cells": cells, "thin": thin}


def horizon_state(rows, horizon, sigmas, directions, regimes, spec):
    """Ek horizon: live forecast + walk-forward calibration + regime split."""
    n = len(rows)
    eps = standardised_outcomes(rows, horizon, sigmas)
    root = math.sqrt(horizon)
    normal = statistics.NormalDist()
    z = {level: normal.inv_cdf(level) for level in spec.quantiles}

    pool_all = []
    pool_dir = {LONG: [], SHORT: []}
    cursor = spec.vol_window
    accum = _new_acc()
    by_regime = {}

    start = spec.min_samples + horizon + spec.vol_window - 1
    for index in range(max(start, spec.vol_window), n - horizon):
        while cursor <= index - horizon:
            value = eps[cursor]
            if value is not None:
                pool_all.append(value)
                direction = directions[cursor]
                if direction in pool_dir:
                    pool_dir[direction].append(value)
            cursor += 1
        sigma = sigmas[index]
        if not sigma or len(pool_all) < spec.min_samples:
            continue
        scale = sigma * root
        start_price = rows[index]["close"]
        end_price = rows[index + horizon]["close"]
        if start_price <= 0 or end_price <= 0:
            continue
        realized = math.log(end_price / start_price)
        table, basis, _why = _choose_table(pool_all, pool_dir, directions[index], spec)
        raw = _ordered_quantiles(table, spec.quantiles)
        model_q = {level: scale * value for level, value in raw.items()}
        rw_q = {level: scale * z[level] for level in spec.quantiles}
        p_model = _share_above_zero(table)
        p_unconditional = _share_above_zero(pool_all)
        conditional = basis == "conditional"
        date = rows[index]["date"]
        _score(accum, realized, model_q, rw_q, p_model, p_unconditional, spec, conditional, date)
        regime = regimes[index]
        if regime:
            if regime not in by_regime:
                by_regime[regime] = _new_acc()
            _score(
                by_regime[regime], realized, model_q, rw_q, p_model, p_unconditional,
                spec, conditional, date,
            )

    while cursor <= n - 1 - horizon:
        value = eps[cursor]
        if value is not None:
            pool_all.append(value)
            direction = directions[cursor]
            if direction in pool_dir:
                pool_dir[direction].append(value)
        cursor += 1

    forecast = _live_forecast(rows, n - 1, horizon, sigmas[n - 1], pool_all, pool_dir, directions, spec)
    calibration = _summarise(accum, spec, horizon)
    calibration["by_regime"] = _regime_cells(by_regime, spec)
    return {"days": horizon, "forecast": forecast, "calibration": calibration}


def _live_forecast(rows, index, horizon, sigma, pool_all, pool_dir, directions, spec):
    if not sigma:
        return {"available": False, "reason": "latest bar par vol compute nahi hui"}
    if len(pool_all) < spec.min_samples:
        return {
            "available": False,
            "reason": f"pool mein {len(pool_all)} outcomes; {spec.min_samples} chahiye",
        }
    table, basis, why = _choose_table(pool_all, pool_dir, directions[index], spec)
    scale = sigma * math.sqrt(horizon)
    raw = _ordered_quantiles(table, spec.quantiles)
    quantiles_pct = {
        _level_key(level): round(scale * value * 100.0, 4) for level, value in raw.items()
    }
    return {
        "available": True,
        "as_of_bar": rows[index]["date"],
        "days": horizon,
        "vol_daily_pct": round(sigma * 100.0, 3),
        "scale_pct": round(scale * 100.0, 3),
        "conditioning": {
            "signal": spec.signal,
            "direction": directions[index],
            "basis": basis,
            "table_n": len(table),
            "fallback_reason": why,
        },
        "quantiles_pct": quantiles_pct,
        "bands_pct": {
            key: [quantiles_pct[_level_key(low)], quantiles_pct[_level_key(high)]]
            for key, _nominal, low, high in BANDS
        },
        "p_up": round(_share_above_zero(table), 3),
        "pool": {"n": len(pool_all), "outcomes_through": rows[index]["date"]},
    }


LIMITS = {
    "gross_of_costs": "quantiles gross log-returns ke hain (percent); spread cost alag lagti hai",
    "bars_not_calendar": "horizon h = h trading bars, calendar din nahi",
    "overlapping": "h-bar forward outcomes overlap karte hain — coverage ka effective_n = n / h",
    "point_in_time": "har forecast sirf un outcomes se banta hai jo us bar par pehle se maloom the (j + h <= i)",
    "not_a_signal": "yeh distribution hai, direction call nahi — skill Brier/coverage table se padha jaye",
    "baseline": "random walk: P(up) = 0.5 aur normal sigma*sqrt(h) quantiles",
    "vol_scale": "sigma = realized daily vol (log returns) over max(21, h) bars, point-in-time; band = sigma * sqrt(h) * empirical eps",
    "conditional": "quantiles 04 ke momentum direction ke cell se; cell thin ho to unconditional pool",
}


def forecast_state(pair, bars, as_of, spec=None, regime_spec=None, trend_spec=None):
    """Poora forecast + calibration record ek pair ke liye."""
    spec = spec or CalibrationSpec()
    regime_spec = regime_spec or RegimeSpec()
    trend_spec = trend_spec or TrendSpec()
    day = str(as_of)[:10]
    rows = rows_from_bars(bars, as_of)
    if len(rows) < spec.min_bars:
        return {
            "pair": pair,
            "as_of": day,
            "available": False,
            "reason": f"only {len(rows)} bars; {spec.min_bars} needed",
            "horizons": {},
            "spec": spec.to_dict(),
            "limits": LIMITS,
        }

    directions = momentum_directions(rows, spec, trend_spec)
    regimes = regime_by_index(rows, regime_spec)
    horizons = {
        name: horizon_state(
            rows, days, daily_sigmas(rows, max(spec.vol_window, days)), directions,
            regimes, spec,
        )
        for name, days in spec.horizons.items()
    }

    regime_state = market_regime_state(pair, bars, as_of, regime_spec)
    labels = multi_timeframe_state(pair, bars, as_of)
    return {
        "pair": pair,
        "as_of": day,
        "available": any(item["forecast"]["available"] for item in horizons.values()),
        "data_through": rows[-1]["date"],
        "observations": len(rows),
        "period": [rows[0]["date"], rows[-1]["date"]],
        "regime": regime_state["regime"] if regime_state.get("available") else None,
        "state_labels": {
            name: item["label"] for name, item in labels.get("horizons", {}).items()
        } if labels.get("available") else {},
        "horizons": horizons,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }
