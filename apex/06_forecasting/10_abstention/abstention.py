"""Forecast uncertainty decomposition aur deterministic abstention policy.

Contract: apex/06_forecasting/10_abstention/CONTEXT.md

Forecast yahan nahi banta — 06.09 ki calibrated distribution par char sawal poochhe jate
hain, aur inke jawab alag alag rakhe jate hain (koi merged confidence score nahi):

    data          -> bars fresh hain? gaps / invalid bars?
    model         -> walk-forward calibration sach mein calibrated hai? skill? effective_n?
    disagreement  -> horizons aur hypotheses ek doosre se ittefaq karte hain?
    missing       -> zaroori evidence maujood hai ya nahi?

Policy deterministic hai: koi bhi threshold toota to `no_trade`. Jahan abstain nahi hua,
wahan history par selective risk (error rate when not abstaining) aur coverage naapi
jati hai. Backtest point-in-time hai: bar i par model snapshot sirf un forecasts se banta
hai jo bar i tak resolve ho chuke (j + h <= i).
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from calibration import (
    LONG,
    SHORT,
    CalibrationSpec,
    _choose_table,
    _ordered_quantiles,
    _share_above_zero,
    daily_sigmas,
    forecast_state,
    momentum_directions,
    regime_by_index,
    standardised_outcomes,
)
from market_regime import RegimeSpec
from multi_timeframe import multi_timeframe_state
from trend_momentum import HYPOTHESES, TrendSpec, rows_from_bars, signal_at

TRADE_ALLOWED = "trade_allowed"
NO_TRADE = "no_trade"

CORE_EVIDENCE = (
    "daily_bars",
    "forecast_calibration",
    "regime",
    "trend_momentum",
    "multi_timeframe",
)

CONTEXT_RECORDS = (
    ("volatility", "04_rates/06_volatility/vol/{pair}"),
    ("change_point", "06_forecasting/03_change_point/changepoint/{pair}"),
    ("carry_premium", "06_forecasting/05_carry_premium/carry/{pair}"),
    ("currency_strength", "06_forecasting/06_currency_strength/strength"),
    ("mechanism", "06_forecasting/07_mechanism/mechanism/{pair}"),
    ("positioning_crowding", "05_positioning/10_crowding/crowding/{pair}"),
    ("narrative_topics", "05_positioning/07_narrative_topics/narrative"),
    ("risk_appetite", "04_rates/09_risk_appetite/risk"),
    ("dollar_funding", "04_rates/08_dollar_funding/funding"),
)

CONTEXT_FIXED = (
    ("intraday", "thin", "M1 capture ~13 din ka hai; daily horizon ka evidence nahi"),
)

CONTEXT_SCAFFOLDED = (
    ("options_surface", "04_rates/04_options_surface", "options source maujood nahi"),
    ("implied_distribution", "04_rates/05_implied_distribution", "implied distribution ka source maujood nahi"),
    ("cross_currency_basis", "04_rates/02_cross_currency_basis", "basis source maujood nahi"),
    ("geopolitical_risk", "05_positioning/08_geopolitical_risk", "geopolitical data source maujood nahi"),
)
CONTEXT_RECORD_NAMES = tuple(name for name, _ in CONTEXT_RECORDS)
CONTEXT_EVIDENCE = (
    CONTEXT_RECORD_NAMES
    + ("macro_state",)
    + tuple(name for name, _status, _detail in CONTEXT_FIXED)
    + tuple(name for name, _path, _detail in CONTEXT_SCAFFOLDED)
)


@dataclass(frozen=True)
class AbstentionSpec:
    horizons: dict = field(default_factory=lambda: {"1w": 5, "1m": 21, "3m": 63})
    min_bars: int = 320
    max_stale_days: int = 5
    max_missing_sessions_60: int = 2
    max_invalid_bars_60: int = 0
    stale_limit_days: int = 5
    missing_session_limit: int = 2
    max_calibration_error: float = 0.10
    min_skill_vs_random_walk: float = -0.10
    min_effective_n: float = 30.0
    min_calibration_n: int = 30
    min_regime_cell_n: int = 30
    max_regime_coverage_error: float = 0.20
    max_p_up_spread: float = 0.15
    max_horizon_conflicts: int = 0
    max_missing_score: float = 0.60
    max_record_age_days: int = 7
    core_weight: float = 1.0
    context_weight: float = 0.5

    def to_dict(self):
        return {
            "policy_id": "abstention.v1",
            "horizons": dict(self.horizons),
            "min_bars": self.min_bars,
            "data": {
                "max_stale_days": self.max_stale_days,
                "max_missing_sessions_60": self.max_missing_sessions_60,
                "max_invalid_bars_60": self.max_invalid_bars_60,
            },
            "model": {
                "max_calibration_error": self.max_calibration_error,
                "min_skill_vs_random_walk": self.min_skill_vs_random_walk,
                "min_effective_n": self.min_effective_n,
                "min_calibration_n": self.min_calibration_n,
                "min_regime_cell_n": self.min_regime_cell_n,
                "max_regime_coverage_error": self.max_regime_coverage_error,
            },
            "disagreement": {
                "max_p_up_spread": self.max_p_up_spread,
                "max_horizon_conflicts": self.max_horizon_conflicts,
            },
            "missing": {
                "max_missing_score": self.max_missing_score,
                "max_record_age_days": self.max_record_age_days,
            },
        }


def _day(value):
    return date.fromisoformat(str(value)[:10])


def _log_return(start_row, end_row):
    start = start_row["close"]
    end = end_row["close"]
    if not start or not end or start <= 0 or end <= 0:
        return None
    return math.log(end / start)


def data_uncertainty(rows, index, as_of, spec):
    """Bars ki freshness aur completeness — sirf `rows[:index+1]` se."""
    sample = rows[: index + 1]
    last = sample[-1]
    stale_days = max(0, (_day(as_of) - _day(last["date"])).days)
    window = sample[-60:]
    missing_sessions = 0
    for earlier, later in zip(window, window[1:]):
        gap = (_day(later["date"]) - _day(earlier["date"])).days
        missing_sessions += max(0, gap - 3)
    invalid = 0
    for row in window:
        for key in ("open", "high", "low", "close"):
            value = row.get(key)
            if not isinstance(value, (int, float)) or value <= 0:
                invalid += 1
                break
    invalid += len(window) - len({row["date"] for row in window})
    stale_score = min(1.0, stale_days / spec.stale_limit_days)
    gap_score = min(1.0, missing_sessions / spec.missing_session_limit)
    invalid_score = min(1.0, invalid / 1.0)
    return {
        "score": round(max(stale_score, gap_score, invalid_score), 3),
        "stale_days": stale_days,
        "missing_sessions_last_60": missing_sessions,
        "invalid_bars_last_60": invalid,
        "as_of_bar": last["date"],
        "observations": len(sample),
    }


def _model_components(cal_error, skill, effective_n, cell, spec):
    components = {
        "calibration_error": {
            "value": round(cal_error, 4),
            "threshold": spec.max_calibration_error,
            "score": round(min(1.0, cal_error / spec.max_calibration_error), 3)
            if spec.max_calibration_error > 0
            else (0.0 if cal_error == 0 else 1.0),
        },
        "skill_vs_random_walk": {
            "value": round(skill, 4),
            "threshold": spec.min_skill_vs_random_walk,
            "score": round(
                min(1.0, max(0.0, -skill) / abs(spec.min_skill_vs_random_walk)), 3
            )
            if spec.min_skill_vs_random_walk != 0
            else (0.0 if skill >= 0 else 1.0),
        },
        "effective_n": {
            "value": effective_n,
            "threshold": spec.min_effective_n,
            "score": round(
                min(1.0, max(0.0, spec.min_effective_n - effective_n) / spec.min_effective_n),
                3,
            )
            if spec.min_effective_n > 0
            else 0.0,
        },
    }
    if cell is None:
        components["regime_cell"] = {
            "available": False,
            "score": 1.0,
            "reason": "current regime ka cell thin ya maujood nahi",
        }
    elif cell["n"] < spec.min_regime_cell_n:
        components["regime_cell"] = {
            "available": False,
            "n": cell["n"],
            "score": 1.0,
            "reason": f"regime cell mein sirf {cell['n']} samples; {spec.min_regime_cell_n} chahiye",
        }
    else:
        error = abs(cell["coverage_80"] - 0.80)
        components["regime_cell"] = {
            "available": True,
            "n": cell["n"],
            "coverage_80": round(cell["coverage_80"], 3),
            "error": round(error, 3),
            "threshold": spec.max_regime_coverage_error,
            "score": round(min(1.0, error / spec.max_regime_coverage_error), 3)
            if spec.max_regime_coverage_error > 0
            else (0.0 if error == 0 else 1.0),
        }
    score = round(max(item["score"] for item in components.values()), 3)
    return {"score": score, "components": components}


def model_uncertainty(calibration, regime, spec):
    """06.09 calibration block se ek horizon ki model uncertainty."""
    if not calibration.get("available"):
        return {
            "available": False,
            "score": 1.0,
            "n": calibration.get("n", 0),
            "reason": calibration.get("reason", "calibration unavailable"),
        }
    cells = calibration.get("by_regime", {}).get("cells", {})
    raw_cell = cells.get(regime) if regime else None
    cell = (
        {"n": raw_cell["n"], "coverage_80": raw_cell["coverage_80"]}
        if raw_cell is not None
        else None
    )
    result = _model_components(
        calibration["calibration_error"],
        calibration["brier"]["skill_vs_random_walk"],
        calibration["effective_n"],
        cell,
        spec,
    )
    result["available"] = True
    result["n"] = calibration["n"]
    return result


def disagreement_state(p_up_by_horizon, conflicts, hypothesis_directions, spec):
    """Horizons, 06.01 conflicts aur 06.04 hypotheses ka ikhtilaf."""
    p_ups = {
        name: round(value, 3)
        for name, value in p_up_by_horizon.items()
        if value is not None
    }
    spread = (
        round(max(p_ups.values()) - min(p_ups.values()), 3) if len(p_ups) >= 2 else None
    )
    spread_score = (
        min(1.0, spread / spec.max_p_up_spread)
        if spread is not None and spec.max_p_up_spread > 0
        else (0.0 if spread is None or spread == 0 else 1.0)
    )
    conflicts = list(conflicts or [])
    conflict_score = min(1.0, len(conflicts) / 1.0)
    directions = {
        name: value
        for name, value in (hypothesis_directions or {}).items()
        if value in (LONG, SHORT)
    }
    opposing = len(set(directions.values())) == 2
    score = round(max(spread_score, conflict_score, 1.0 if opposing else 0.0), 3)
    return {
        "score": score,
        "p_ups": p_ups,
        "p_up_spread": spread,
        "p_up_spread_threshold": spec.max_p_up_spread,
        "horizon_conflicts": conflicts,
        "hypothesis_directions": dict(hypothesis_directions or {}),
        "opposing_hypotheses": opposing,
    }


def _record_status(folder, as_of, max_age_days):
    if not folder.is_dir():
        return {"status": "unavailable", "age_days": None, "detail": "folder maujood nahi"}
    best = None
    for path in sorted(folder.glob("*.json")):
        stem = path.stem
        if len(stem) != 10:
            continue
        if stem > as_of:
            continue
        best = (stem, path)
    if best is None:
        return {
            "status": "unavailable",
            "age_days": None,
            "detail": f"as_of {as_of} se pehle koi record nahi",
        }
    age = (_day(as_of) - _day(best[0])).days
    if age > max_age_days:
        return {
            "status": "stale",
            "age_days": age,
            "detail": f"record {best[0]} ka hai — {age} din purana (limit {max_age_days})",
        }
    return {
        "status": "available",
        "age_days": age,
        "detail": f"record {best[0]} ({best[1].name})",
    }


def _macro_status(apex_root, as_of, pair, max_age_days):
    currencies = ["USD"] if pair == "XAUUSD" else [pair[:3], pair[3:]]
    results = {}
    for currency in currencies:
        folder = apex_root / "03_macro" / "01_macro_state" / "state" / currency
        results[currency] = _record_status(folder, as_of, max_age_days)
    ages = [item["age_days"] for item in results.values() if item["age_days"] is not None]
    if all(item["status"] == "available" for item in results.values()):
        return {
            "status": "available",
            "age_days": max(ages) if ages else None,
            "detail": ", ".join(f"{key}: {val['detail']}" for key, val in results.items()),
        }
    if any(item["status"] in ("available", "stale") for item in results.values()):
        status = "thin" if any(item["status"] == "available" for item in results.values()) else "stale"
        return {
            "status": status,
            "age_days": max(ages) if ages else None,
            "detail": ", ".join(f"{key}: {val['status']}" for key, val in results.items()),
        }
    return {
        "status": "unavailable",
        "age_days": None,
        "detail": ", ".join(f"{key}: {val['detail']}" for key, val in results.items()),
    }


def scan_evidence(pair, as_of, apex_root, spec):
    """Disk par `<= as_of` wale records ka checklist (context evidence)."""
    root = Path(apex_root)
    scanned = {}
    for name, template in CONTEXT_RECORDS:
        folder = root / template.format(pair=pair)
        item = _record_status(folder, as_of, spec.max_record_age_days)
        if name == "currency_strength" and item["status"] == "available":
            latest = sorted(
                path for path in folder.glob("*.json") if path.stem <= as_of
            )[-1]
            try:
                record = json.loads(latest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                record = {}
            coverage = record.get("coverage") or {}
            covered = coverage.get("pairs_available")
            if isinstance(covered, list):
                covered = len(covered)
            total = coverage.get("universe_pairs") or coverage.get("pairs_universe")
            cross_section = coverage.get("cross_section", record.get("cross_section"))
            if cross_section is False:
                item = {
                    "status": "thin",
                    "age_days": item["age_days"],
                    "detail": f"cross_section false — {covered}/{total} pairs available",
                }
            elif covered is not None and total and covered < total:
                item = {
                    "status": "thin",
                    "age_days": item["age_days"],
                    "detail": f"coverage {covered}/{total} pairs",
                }
        scanned[name] = item
    scanned["macro_state"] = _macro_status(root, as_of, pair, spec.max_record_age_days)
    for name, status, detail in CONTEXT_FIXED:
        scanned[name] = {"status": status, "age_days": None, "detail": detail}
    for name, folder, detail in CONTEXT_SCAFFOLDED:
        exists = (root / folder).is_dir()
        scanned[name] = {
            "status": "unavailable",
            "age_days": None,
            "detail": detail if exists else f"{detail} (folder bhi nahi)",
        }
    return scanned


def build_evidence(pair, as_of, spec, derived, scanned=None):
    """Core (derived) + context (scanned/overrides) ka weighted missing checklist."""
    scanned = scanned or {}
    items = []
    total = 0.0
    unmet = 0.0
    for name in CORE_EVIDENCE:
        status = derived.get(name, "unavailable")
        weight = spec.core_weight
        total += weight
        unmet += 0.0 if status == "available" else (0.5 * weight if status == "thin" else weight)
        items.append(
            {
                "name": name,
                "kind": "core",
                "weight": weight,
                "status": status,
                "age_days": 0,
                "detail": "in-process state",
            }
        )
    for name in CONTEXT_EVIDENCE:
        entry = scanned.get(name) or {
            "status": "unavailable",
            "age_days": None,
            "detail": "record scan nahi hua",
        }
        status = entry.get("status", "unavailable")
        weight = spec.context_weight
        total += weight
        unmet += 0.0 if status == "available" else (0.5 * weight if status == "thin" else weight)
        items.append(
            {
                "name": name,
                "kind": "context",
                "weight": weight,
                "status": status,
                "age_days": entry.get("age_days"),
                "detail": entry.get("detail", ""),
            }
        )
    missing_core = [
        item["name"] for item in items if item["kind"] == "core" and item["status"] != "available"
    ]
    return {
        "score": round(unmet / total, 3) if total else 1.0,
        "total_weight": round(total, 2),
        "unmet_weight": round(unmet, 2),
        "missing_core": missing_core,
        "items": items,
    }


def _data_breaches(data, spec):
    breaches = []
    if data["stale_days"] > spec.max_stale_days:
        breaches.append(
            {
                "scope": "data",
                "rule": "max_stale_days",
                "value": data["stale_days"],
                "threshold": spec.max_stale_days,
            }
        )
    if data["missing_sessions_last_60"] > spec.max_missing_sessions_60:
        breaches.append(
            {
                "scope": "data",
                "rule": "max_missing_sessions_60",
                "value": data["missing_sessions_last_60"],
                "threshold": spec.max_missing_sessions_60,
            }
        )
    if data["invalid_bars_last_60"] > spec.max_invalid_bars_60:
        breaches.append(
            {
                "scope": "data",
                "rule": "max_invalid_bars_60",
                "value": data["invalid_bars_last_60"],
                "threshold": spec.max_invalid_bars_60,
            }
        )
    return breaches


def _model_breaches(mu, forecast_available, spec):
    breaches = []
    if not forecast_available:
        breaches.append(
            {
                "scope": "model",
                "rule": "forecast_available",
                "value": "unavailable",
                "threshold": "required",
            }
        )
    if not mu.get("available"):
        breaches.append(
            {
                "scope": "model",
                "rule": "calibration_available",
                "value": mu.get("reason", "unavailable"),
                "threshold": "required",
            }
        )
        return breaches
    components = mu["components"]
    cal = components["calibration_error"]
    if cal["value"] > spec.max_calibration_error:
        breaches.append(
            {
                "scope": "model",
                "rule": "max_calibration_error",
                "value": cal["value"],
                "threshold": spec.max_calibration_error,
            }
        )
    skill = components["skill_vs_random_walk"]
    if skill["value"] < spec.min_skill_vs_random_walk:
        breaches.append(
            {
                "scope": "model",
                "rule": "min_skill_vs_random_walk",
                "value": skill["value"],
                "threshold": spec.min_skill_vs_random_walk,
            }
        )
    eff = components["effective_n"]
    if eff["value"] < spec.min_effective_n:
        breaches.append(
            {
                "scope": "model",
                "rule": "min_effective_n",
                "value": eff["value"],
                "threshold": spec.min_effective_n,
            }
        )
    cell = components["regime_cell"]
    if not cell.get("available"):
        breaches.append(
            {
                "scope": "model",
                "rule": "regime_cell_complete",
                "value": cell.get("n", 0),
                "threshold": spec.min_regime_cell_n,
            }
        )
    elif cell["error"] > spec.max_regime_coverage_error:
        breaches.append(
            {
                "scope": "model",
                "rule": "max_regime_coverage_error",
                "value": cell["error"],
                "threshold": spec.max_regime_coverage_error,
            }
        )
    return breaches


def _disagreement_breaches(disagreement, spec):
    breaches = []
    spread = disagreement.get("p_up_spread")
    if spread is not None and spread > spec.max_p_up_spread:
        breaches.append(
            {
                "scope": "disagreement",
                "rule": "max_p_up_spread",
                "value": spread,
                "threshold": spec.max_p_up_spread,
            }
        )
    conflicts = disagreement.get("horizon_conflicts") or []
    if len(conflicts) > spec.max_horizon_conflicts:
        breaches.append(
            {
                "scope": "disagreement",
                "rule": "max_horizon_conflicts",
                "value": len(conflicts),
                "threshold": spec.max_horizon_conflicts,
            }
        )
    if disagreement.get("opposing_hypotheses"):
        breaches.append(
            {
                "scope": "disagreement",
                "rule": "no_opposing_hypotheses",
                "value": True,
                "threshold": False,
            }
        )
    return breaches


def _evidence_breaches(evidence, spec):
    breaches = []
    if evidence["missing_core"]:
        breaches.append(
            {
                "scope": "missing",
                "rule": "core_evidence_complete",
                "value": evidence["missing_core"],
                "threshold": "0 missing",
            }
        )
    if evidence["score"] > spec.max_missing_score:
        breaches.append(
            {
                "scope": "missing",
                "rule": "max_missing_score",
                "value": evidence["score"],
                "threshold": spec.max_missing_score,
            }
        )
    return breaches


def _normalise_breaches(breaches):
    unique = []
    seen = set()
    for item in breaches:
        key = (item["scope"], item["rule"], str(item.get("value")))
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _backtest_series(rows, horizon, sigmas, directions, cal_spec):
    """Har bar ka forecast (expanding pool, 06.09 ke same helpers se)."""
    n = len(rows)
    eps = standardised_outcomes(rows, horizon, sigmas)
    root = math.sqrt(horizon)
    normal = statistics.NormalDist()
    z = {level: normal.inv_cdf(level) for level in cal_spec.quantiles}
    start = cal_spec.min_samples + horizon + cal_spec.vol_window - 1
    pool_all = []
    pool_dir = {LONG: [], SHORT: []}
    cursor = cal_spec.vol_window
    forecasts = {}
    for index in range(max(start, cal_spec.vol_window), n):
        while cursor <= index - horizon:
            value = eps[cursor]
            if value is not None:
                pool_all.append(value)
                direction = directions[cursor]
                if direction in pool_dir:
                    pool_dir[direction].append(value)
            cursor += 1
        sigma = sigmas[index]
        if not sigma or len(pool_all) < cal_spec.min_samples:
            continue
        table, basis, _why = _choose_table(pool_all, pool_dir, directions[index], cal_spec)
        raw = _ordered_quantiles(table, cal_spec.quantiles)
        scale = sigma * root
        forecasts[index] = {
            "p_up": _share_above_zero(table),
            "p_up_unconditional": _share_above_zero(pool_all),
            "table_n": len(table),
            "basis": basis,
            "q": {level: scale * value for level, value in raw.items()},
            "rw_q": {level: scale * z[level] for level in cal_spec.quantiles},
        }
    return forecasts


def _new_stats():
    return {
        "n": 0,
        "inside50": 0,
        "inside80": 0,
        "brier_model": 0.0,
        "regimes": {},
    }


def _add_score(stats, forecast, realized, regime):
    y = 1.0 if realized > 0 else 0.0
    stats["n"] += 1
    stats["brier_model"] += (forecast["p_up"] - y) ** 2
    q = forecast["q"]
    if q[0.25] <= realized <= q[0.75]:
        stats["inside50"] += 1
    inside80 = q[0.10] <= realized <= q[0.90]
    if inside80:
        stats["inside80"] += 1
    if regime:
        cell = stats["regimes"].setdefault(regime, {"n": 0, "inside80": 0})
        cell["n"] += 1
        if inside80:
            cell["inside80"] += 1


def _stats_model_uncertainty(stats, regime, horizon, spec):
    n = stats["n"]
    if n < spec.min_calibration_n:
        return {
            "available": False,
            "score": 1.0,
            "n": n,
            "reason": f"sirf {n} resolved forecasts; {spec.min_calibration_n} chahiye",
        }
    coverage_50 = stats["inside50"] / n
    coverage_80 = stats["inside80"] / n
    cal_error = max(abs(coverage_50 - 0.50), abs(coverage_80 - 0.80))
    brier_model = stats["brier_model"] / n
    skill = 1.0 - brier_model / 0.25
    effective_n = round(n / horizon, 1)
    raw_cell = stats["regimes"].get(regime) if regime else None
    cell = (
        {"n": raw_cell["n"], "coverage_80": raw_cell["inside80"] / raw_cell["n"]}
        if raw_cell is not None
        else None
    )
    result = _model_components(cal_error, skill, effective_n, cell, spec)
    result["available"] = True
    result["n"] = n
    return result


def _model_snapshots(rows, horizon, forecasts, regimes, spec):
    stats = _new_stats()
    snapshots = {}
    for index in sorted(forecasts):
        resolved = index - horizon
        if resolved in forecasts:
            realized = _log_return(rows[resolved], rows[index])
            if realized is not None:
                _add_score(stats, forecasts[resolved], realized, regimes[resolved])
        snapshots[index] = _stats_model_uncertainty(stats, regimes[index], horizon, spec)
    return snapshots


LIMITS = {
    "policy_not_optional": "koi bhi threshold toota to decision no_trade hai — discretionary override nahi",
    "sources_separate": "data / model / disagreement / missing alag hain; koi merged uncertainty ya confidence score nahi",
    "thresholds_a_priori": "thresholds document kiye hue hain aur data par tune nahi kiye; raw values record mein hain",
    "error_definition": "selective risk mein error = 80% band miss (realized log return [q10, q90] se bahar)",
    "overlapping": "h-bar outcomes overlap karte hain — selective risk ka effective_n = n / h",
    "missing_gate_live_only": "missing evidence gate live snapshot par hai; historical backtest mein evaluable gates data/model/disagreement hain",
    "pair_decision_strict": "top-level decision pair-level strict hai (kisi bhi horizon ka breach no_trade); per-horizon decisions alag",
    "gaps_heuristic": "missing sessions = gap > 3 calendar din ka sum; bina trading calendar ke holiday gap bhi count ho sakta hai",
    "point_in_time": "live state sirf rows[:as_of] aur <= as_of records se; backtest model snapshot sirf j+h <= i resolved forecasts se",
    "not_sizing": "yeh sirf allow/abstain batata hai — position size Layer 07 ka kaam hai",
}


def _unavailable_state(pair, day, reason, rows, spec, policy_thresholds, apex_root=None):
    data = {
        "score": 1.0,
        "stale_days": None,
        "missing_sessions_last_60": None,
        "invalid_bars_last_60": None,
        "as_of_bar": rows[-1]["date"] if rows else None,
        "observations": len(rows),
    }
    model = {"available": False, "score": 1.0, "reason": reason}
    disagreement = {
        "score": 1.0,
        "p_ups": {},
        "p_up_spread": None,
        "p_up_spread_threshold": spec.max_p_up_spread,
        "horizon_conflicts": [],
        "hypothesis_directions": {},
        "opposing_hypotheses": False,
    }
    evidence = build_evidence(
        pair,
        day,
        spec,
        {name: "unavailable" for name in CORE_EVIDENCE},
        scan_evidence(pair, day, apex_root, spec) if apex_root else {},
    )
    breach = {
        "scope": "data",
        "rule": "min_bars",
        "value": len(rows),
        "threshold": spec.min_bars,
    }
    return {
        "pair": pair,
        "as_of": day,
        "available": False,
        "reason": reason,
        "data_through": rows[-1]["date"] if rows else None,
        "observations": len(rows),
        "period": [rows[0]["date"], rows[-1]["date"]] if rows else None,
        "decision": NO_TRADE,
        "decision_reasons": [breach],
        "uncertainty": {
            "data": data,
            "model": model,
            "disagreement": disagreement,
            "missing": {
                "score": evidence["score"],
                "total_weight": evidence["total_weight"],
                "unmet_weight": evidence["unmet_weight"],
                "missing_core": evidence["missing_core"],
            },
        },
        "horizons": {},
        "policy": {
            "policy_id": "abstention.v1",
            "semantics": "any_breach_implies_no_trade",
            "thresholds": policy_thresholds,
            "breaches": [breach],
            "n_rules_checked": 1,
            "decision": NO_TRADE,
        },
        "selective_risk": {
            "available": False,
            "reason": reason,
            "evaluated_gates": [],
            "excluded_gates": ["data", "model", "disagreement", "missing"],
            "error_definition": "80% band miss (realized log return outside [q10, q90])",
            "horizons": {},
        },
        "evidence": evidence,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }


def selective_risk(pair, rows, spec, cal_spec=None, regime_spec=None):
    """Policy ka historical walk-forward evaluation (data/model/disagreement gates)."""
    cal_spec = cal_spec or CalibrationSpec()
    regime_spec = regime_spec or RegimeSpec()
    n = len(rows)
    directions = momentum_directions(rows, cal_spec)
    regimes = regime_by_index(rows, regime_spec)
    series = {}
    for name, days in spec.horizons.items():
        sigmas = daily_sigmas(rows, max(cal_spec.vol_window, days))
        series[name] = _backtest_series(rows, days, sigmas, directions, cal_spec)

    p_up_by_index = {}
    for name, forecasts in series.items():
        for index, forecast in forecasts.items():
            p_up_by_index.setdefault(index, {})[name] = forecast["p_up"]
    spread_by_index = {}
    for index, p_ups in p_up_by_index.items():
        if len(p_ups) >= 2:
            spread_by_index[index] = max(p_ups.values()) - min(p_ups.values())

    data_by_index = {}
    for index in p_up_by_index:
        data_by_index[index] = data_uncertainty(rows, index, rows[index]["date"], spec)

    out = {}
    for name, days in spec.horizons.items():
        forecasts = series[name]
        snapshots = _model_snapshots(rows, days, forecasts, regimes, spec)
        allowed_n = abstained_n = allowed_err = abstained_err = 0
        reason_counts = {}
        first_date = None
        last_date = None
        for index in sorted(forecasts):
            if index + days >= n:
                continue
            realized = _log_return(rows[index], rows[index + days])
            if realized is None:
                continue
            q = forecasts[index]["q"]
            error = 0 if q[0.10] <= realized <= q[0.90] else 1
            breaches = _data_breaches(data_by_index[index], spec)
            breaches += _model_breaches(snapshots[index], True, spec)
            spread = spread_by_index.get(index)
            breaches += _disagreement_breaches(
                {"p_up_spread": spread, "horizon_conflicts": [], "opposing_hypotheses": False},
                spec,
            )
            for item in _normalise_breaches(breaches):
                reason_counts[item["rule"]] = reason_counts.get(item["rule"], 0) + 1
            if breaches:
                abstained_n += 1
                abstained_err += error
            else:
                allowed_n += 1
                allowed_err += error
            date_key = rows[index]["date"]
            if first_date is None:
                first_date = date_key
            last_date = date_key
        evaluated = allowed_n + abstained_n
        if evaluated:
            base = round((allowed_err + abstained_err) / evaluated, 3)
            allowed_rate = (
                round(allowed_err / allowed_n, 3) if allowed_n else None
            )
            result = {
                "n_evaluated": evaluated,
                "effective_n": round(evaluated / days, 1),
                "allowed_n": allowed_n,
                "abstained_n": abstained_n,
                "coverage": round(allowed_n / evaluated, 3),
                "error_rate_when_allowed": allowed_rate,
                "error_rate_when_abstained": round(abstained_err / abstained_n, 3)
                if abstained_n
                else None,
                "base_error_rate": base,
                "risk_gain": round(base - allowed_rate, 3)
                if allowed_rate is not None
                else None,
                "period": [first_date, last_date],
                "abstention_reason_counts": dict(sorted(reason_counts.items())),
            }
        else:
            result = {
                "n_evaluated": 0,
                "effective_n": 0.0,
                "allowed_n": 0,
                "abstained_n": 0,
                "coverage": None,
                "error_rate_when_allowed": None,
                "error_rate_when_abstained": None,
                "base_error_rate": None,
                "risk_gain": None,
                "period": None,
                "abstention_reason_counts": {},
            }
        out[name] = result
    return {
        "available": any(item["n_evaluated"] > 0 for item in out.values()),
        "evaluated_gates": ["data", "model", "disagreement"],
        "excluded_gates": [
            "missing (context records ki history maujood nahi)",
            "live staleness (backtest bar i par stale_days = 0)",
        ],
        "error_definition": "80% band miss (realized log return [q10, q90] se bahar)",
        "horizons": out,
    }


def abstention_state(
    pair,
    bars,
    as_of,
    spec=None,
    cal_spec=None,
    regime_spec=None,
    trend_spec=None,
    apex_root=None,
    evidence_overrides=None,
    with_selective_risk=True,
):
    """Poora uncertainty + abstention record ek pair ke liye."""
    spec = spec or AbstentionSpec()
    cal_spec = cal_spec or CalibrationSpec()
    regime_spec = regime_spec or RegimeSpec()
    trend_spec = trend_spec or TrendSpec()
    day = str(as_of)[:10]
    rows = rows_from_bars(bars, as_of)
    if len(rows) < spec.min_bars:
        reason = f"only {len(rows)} bars; {spec.min_bars} needed"
        return _unavailable_state(
            pair, day, reason, rows, spec, spec.to_dict(), apex_root=apex_root
        )

    index = len(rows) - 1
    cal_state = forecast_state(pair, bars, as_of, cal_spec, regime_spec, trend_spec)
    regime = cal_state.get("regime")
    labels = multi_timeframe_state(pair, bars, as_of)
    trend_signal = signal_at(rows, index, trend_spec)
    hypothesis_directions = {
        name: trend_signal.get(name, {}).get("direction", "none") for name in HYPOTHESES
    }

    data = data_uncertainty(rows, index, day, spec)
    p_ups = {}
    for name in spec.horizons:
        item = cal_state.get("horizons", {}).get(name, {})
        forecast = item.get("forecast", {})
        p_ups[name] = forecast.get("p_up") if forecast.get("available") else None
    disagreement = disagreement_state(
        p_ups, labels.get("conflicts", []) if labels.get("available") else [], hypothesis_directions, spec
    )

    horizons_with_state = cal_state.get("horizons", {})
    available_horizons = sum(
        1
        for item in horizons_with_state.values()
        if item.get("forecast", {}).get("available")
        and item.get("calibration", {}).get("available")
    )
    derived = {
        "daily_bars": "available",
        "forecast_calibration": "available" if available_horizons else "unavailable",
        "regime": "available" if cal_state.get("regime") else "unavailable",
        "trend_momentum": "available",
        "multi_timeframe": "available" if labels.get("available") else "unavailable",
    }
    scanned = scan_evidence(pair, day, apex_root, spec) if apex_root else {}
    if evidence_overrides:
        scanned.update(evidence_overrides)
    evidence = build_evidence(pair, day, spec, derived, scanned)

    data_breaches = _data_breaches(data, spec)
    disagreement_breaches = _disagreement_breaches(disagreement, spec)
    evidence_breaches = _evidence_breaches(evidence, spec)

    horizon_records = {}
    live_model_blocks = {}
    n_rules = 3 + 3 + 2 + 7 * len(spec.horizons)
    all_horizon_breaches = []
    for name, days in spec.horizons.items():
        item = horizons_with_state.get(name, {})
        forecast = item.get("forecast", {})
        calibration = item.get("calibration", {})
        mu = model_uncertainty(calibration, regime, spec)
        live_model_blocks[name] = {
            "score": mu["score"],
            "available": mu.get("available", False),
            "components": mu.get("components", {}),
        }
        if not mu.get("available"):
            live_model_blocks[name]["reason"] = mu.get("reason")
        model_breaches = _model_breaches(
            mu, bool(forecast.get("available")), spec
        )
        n_rules += 6
        combined = _normalise_breaches(
            data_breaches + disagreement_breaches + evidence_breaches + model_breaches
        )
        all_horizon_breaches.extend(combined)
        horizon_records[name] = {
            "days": days,
            "available": bool(forecast.get("available")) and bool(calibration.get("available")),
            "model_uncertainty": mu,
            "decision": NO_TRADE if combined else TRADE_ALLOWED,
            "reasons": combined,
        }

    breaches = _normalise_breaches(all_horizon_breaches)
    decision = NO_TRADE if breaches else TRADE_ALLOWED
    if not horizon_records:
        decision = NO_TRADE
        breaches = [
            {"scope": "model", "rule": "forecast_available", "value": "unavailable", "threshold": "required"}
        ]

    if with_selective_risk:
        sr = selective_risk(pair, rows, spec, cal_spec, regime_spec)
    else:
        sr = {
            "available": False,
            "reason": "selective risk is run mein skip kiya gaya",
            "evaluated_gates": [],
            "excluded_gates": ["data", "model", "disagreement", "missing"],
            "error_definition": "80% band miss (realized log return outside [q10, q90])",
            "horizons": {},
        }

    return {
        "pair": pair,
        "as_of": day,
        "available": any(
            item.get("forecast", {}).get("available") for item in horizons_with_state.values()
        ),
        "data_through": rows[-1]["date"],
        "observations": len(rows),
        "period": [rows[0]["date"], rows[-1]["date"]],
        "decision": decision,
        "decision_reasons": breaches,
        "uncertainty": {
            "data": data,
            "model": {
                "score": round(
                    max((block["score"] for block in live_model_blocks.values()), default=1.0),
                    3,
                ),
                "per_horizon": live_model_blocks,
            },
            "disagreement": disagreement,
            "missing": {
                "score": evidence["score"],
                "total_weight": evidence["total_weight"],
                "unmet_weight": evidence["unmet_weight"],
                "missing_core": evidence["missing_core"],
            },
        },
        "horizons": horizon_records,
        "policy": {
            "policy_id": "abstention.v1",
            "semantics": "any_breach_implies_no_trade",
            "thresholds": spec.to_dict(),
            "breaches": breaches,
            "n_rules_checked": n_rules,
            "decision": decision,
        },
        "selective_risk": sr,
        "evidence": evidence,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }
