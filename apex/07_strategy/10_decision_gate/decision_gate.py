"""Decision gate — final Layer 07 gate: trade intent ya no_trade.

Contract: apex/07_strategy/10_decision_gate/CONTEXT.md

Layer 06 ke calibrated forecast aur abstention ko routing, cost, sizing, portfolio aur
risk-limit verdict ke saath jodta hai:

    per horizon   abstention (06.10) -> calibration skill > 0 (06.09)
                  -> validated active strategy (07.04) -> routing factor > 0 (07.05)
                  -> net edge cost ke baad (07.06 + 07.07) -> portfolio target (07.08)
                  -> binding limit verdict (07.09)
    breach        koi bhi rule toota -> us horizon par no_trade (pehla reason jeeta)
    propose       sirf jab saare rules pass hon; size 07.07/07.08/07.09 ka adjusted size
    horizons      alag — 1w / 1m / 3m ka apna intent; koi merged decision nahi

Yeh record ek proposal hai, order nahi: execution, pre-trade risk aur fills Layer 08 ka
kaam hain. Aaj koi validated edge nahi, library khali, routing off, portfolio empty —
is liye dono instruments par har horizon `no_trade` hai.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)

REASON_PRIORITY = (
    "abstention",
    "no_validated_strategy",
    "route_off",
    "no_edge",
    "net_edge_below_cost",
    "limit_blocked",
    "missing_data",
    "calibration_unavailable",
)

LIMITS = {
    "forecast_is_not_a_trade": "06.09 ka calibrated forecast ek probability hai; gate ke saare hard rules pass hone par hi propose banta hai",
    "abstention_binding": "06.10 per-horizon decision != trade_allowed -> no_trade; pair-level strict decision evidence mein record hota hai",
    "skill_gate": "skill_vs_random_walk <= 0 -> no_edge; calibration block missing -> calibration_unavailable",
    "no_validated_strategy": "07.04 library mein is instrument x horizon ka active validated spec na ho -> no_trade",
    "routing_gate": "07.05 routing ka max sizing_factor <= 0 -> route_off",
    "cost_gate": "gross >= min_edge_bps aur net = gross - round_trip > 0 -> warna net_edge_below_cost",
    "portfolio_and_limits": "07.08 portfolio consistent nahi / empty -> limit_blocked; 07.09 verdict blocked -> limit_blocked; verdict missing -> fail-closed missing_data",
    "no_merged_horizons": "1w / 1m / 3m ka apna intent hai; ek horizon ka breach doosre ko nahi block karta",
    "size_is_adjusted": "propose ka size 07.07/07.08/07.09 ka adjusted target hai — gate size up nahi karta",
    "not_an_order": "trade intent proposal hai; Layer 08 pre-trade risk, venue/price aur execution ka malik hai",
    "point_in_time": "inputs <= as_of pinned; stale (> max_source_age_days) ya future sources refuse",
    "limits_source_pending": "07.09 limits record jab tak na ho, kisi bhi portfolio target par verdict missing -> fail-closed",
}


@dataclass(frozen=True)
class DecisionSpec:
    horizons: dict = field(default_factory=lambda: {"1w": 5, "1m": 21, "3m": 63})
    max_source_age_days: int = 7
    min_skill_vs_random_walk: float = 0.0
    entry_type: str = "next_bar_close"
    reason_priority: tuple = REASON_PRIORITY

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "max_source_age_days": self.max_source_age_days,
            "min_skill_vs_random_walk": self.min_skill_vs_random_walk,
            "entry_type": self.entry_type,
            "reason_priority": list(self.reason_priority),
            "decision_values": ["propose", "no_trade"],
            "width": ">= 1 fresh source record per input; max_source_age_days enforced",
            "gate_order": list(REASON_PRIORITY),
            "execution_owner": "Layer 08 (Risk, Execution & Trade Lifecycle)",
        }


def _day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _age_days(source_date, as_of):
    left, right = _day(source_date), _day(as_of)
    if left is None or right is None:
        return None
    return (right - left).days


def _fresh(source_date, as_of, spec):
    age = _age_days(source_date, as_of)
    if age is None:
        return None
    if age < 0 or age > spec.max_source_age_days:
        return None
    return age


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _breach(code, scope, rule, value=None, threshold=None, detail=None):
    return {
        "code": code,
        "scope": scope,
        "rule": rule,
        "value": value,
        "threshold": threshold,
        "detail": detail,
    }


def distribution_stats(quantiles_pct):
    """Mean, sigma and 80% band from the calibrated quantile points (percent)."""
    if not isinstance(quantiles_pct, dict):
        return {"available": False, "reason": "no forecast quantiles"}
    points = {}
    for key, value in quantiles_pct.items():
        if value is None:
            continue
        try:
            float(key)
            points[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    if len(points) < 3:
        return {"available": False, "reason": "forecast quantiles incomplete (need at least 3 points)"}
    keys = sorted(points, key=float)
    values = [points[key] for key in keys]
    mean = sum(values) / len(values)
    sigma = math.sqrt(sum((value - mean) ** 2 for value in values) / len(values))
    q10 = points.get("10", points[keys[0]])
    q90 = points.get("90", points[keys[-1]])
    return {
        "available": True,
        "mean_pct": round(mean, 4),
        "sigma_pct": round(sigma, 4),
        "q10_pct": round(q10, 4),
        "q90_pct": round(q90, 4),
        "n_points": len(points),
    }


def _usable(record, as_of, spec, label):
    """(record, age, None) ya (None, None, reason)."""
    if not isinstance(record, dict):
        return None, None, f"no {label} record"
    if record.get("available") is False:
        return None, None, record.get("reason") or f"{label} unavailable"
    source_date = record.get("as_of") or record.get("date")
    if source_date is None:
        return None, None, f"{label} record has no as_of"
    age = _fresh(source_date, as_of, spec)
    if age is None:
        return None, None, f"{label} record dated {source_date} is stale or future as of {as_of}"
    return record, age, None


def forecast_context(record, instrument, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "forecast")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "06_forecasting/09_calibration",
        "pair": None,
        "data_through": None,
        "regime": None,
        "horizons": {},
    }
    if usable is None:
        return base
    base["pair"] = usable.get("pair") or instrument
    base["data_through"] = usable.get("data_through")
    base["regime"] = usable.get("regime")
    horizons = {}
    for name in spec.horizons:
        cell = (usable.get("horizons") or {}).get(name) or {}
        forecast = cell.get("forecast") or {}
        calibration = cell.get("calibration") or {}
        brier = calibration.get("brier") or {}
        quantiles = forecast.get("quantiles_pct") or {}
        stats = distribution_stats(quantiles)
        skill = _num(brier.get("skill_vs_random_walk"))
        calib_ok = bool(cell.get("forecast")) and calibration.get("available") is not False and skill is not None
        horizons[name] = {
            "available": bool(cell.get("forecast")),
            "forecast_available": bool(cell.get("forecast")),
            "calibration_available": calib_ok,
            "skill_vs_random_walk": skill,
            "skill_vs_unconditional": _num(brier.get("skill_vs_unconditional")),
            "calibration_error": _num(calibration.get("calibration_error")),
            "calibration_n": _num(calibration.get("n")),
            "effective_n": _num(calibration.get("effective_n")),
            "p_up": _num(forecast.get("p_up")),
            "quantiles_pct": {str(k): _num(v) for k, v in quantiles.items()} if quantiles else None,
            "mean_pct": stats.get("mean_pct") if stats.get("available") else None,
            "sigma_pct": stats.get("sigma_pct") if stats.get("available") else None,
            "q10_pct": stats.get("q10_pct") if stats.get("available") else None,
            "q90_pct": stats.get("q90_pct") if stats.get("available") else None,
        }
    base["horizons"] = horizons
    return base


def abstention_context(record, instrument, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "abstention")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "06_forecasting/10_abstention",
        "pair": None,
        "decision": None,
        "pair_strict_no_trade": False,
        "decision_reasons": [],
        "horizons": {},
    }
    if usable is None:
        return base
    pair_decision = usable.get("decision") or "no_trade"
    base["pair"] = usable.get("pair") or instrument
    base["decision"] = pair_decision
    base["pair_strict_no_trade"] = pair_decision != "trade_allowed"
    base["decision_reasons"] = list(usable.get("decision_reasons") or [])
    horizons = {}
    for name in spec.horizons:
        cell = (usable.get("horizons") or {}).get(name)
        if isinstance(cell, dict):
            decision = cell.get("decision") or pair_decision
            source = "horizon"
        else:
            decision = pair_decision
            source = "pair_fallback"
        uncertainty = (cell or {}).get("model_uncertainty") or {}
        horizons[name] = {
            "available": bool(cell),
            "decision": decision,
            "source": source,
            "score": _num(uncertainty.get("score")),
        }
    base["horizons"] = horizons
    return base


def routing_context(record, instrument, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "routing")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "07_strategy/05_regime_routing",
        "strategies_total": 0,
        "horizons": {},
    }
    if usable is None:
        for name in spec.horizons:
            base["horizons"][name] = {"available": False, "factor": 0.0, "route": "off", "strategies": 0}
        return base
    strategies = [item for item in (usable.get("strategies") or []) if isinstance(item, dict)]
    base["strategies_total"] = len(strategies)
    for name in spec.horizons:
        matching = [item for item in strategies if item.get("horizon") == name]
        factors = []
        for item in matching:
            factor = item.get("sizing_factor")
            if factor is None:
                factor = (item.get("current_regime") or {}).get("sizing_factor")
            factors.append(float(factor) if factor is not None else 0.0)
        best = max(factors) if factors else 0.0
        label = "active" if best >= 1.0 else ("reduced" if best > 0.0 else "off")
        base["horizons"][name] = {
            "available": True,
            "factor": round(best, 4),
            "route": label,
            "strategies": len(matching),
            "active": sum(1 for value in factors if value >= 1.0),
            "reduced": sum(1 for value in factors if 0.0 < value < 1.0),
            "off": sum(1 for value in factors if value <= 0.0),
        }
    return base


def cost_context(record, instrument, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "cost")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "07_strategy/06_cost_model",
        "estimated": bool((usable or {}).get("estimated")) if isinstance(usable, dict) else None,
        "data_through": (usable or {}).get("data_through") if isinstance(usable, dict) else None,
        "horizons": {},
    }
    if usable is None:
        return base
    for name in spec.horizons:
        cell = (usable.get("horizons") or {}).get(name) or {}
        sides = cell.get("sides") or {}
        block = {}
        for side in SIDES:
            raw = sides.get(side) or {}
            block[side] = {
                "round_trip_bps": _num(raw.get("round_trip_bps")),
                "min_edge_bps": _num(raw.get("min_edge_bps")),
                "spread_bps": _num(raw.get("spread_bps")),
                "carry_bps": _num(raw.get("carry_bps")),
            }
        base["horizons"][name] = block
    return base


def sizing_context(record, instrument, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "sizing")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "07_strategy/07_position_sizing",
        "result": (usable or {}).get("result") if isinstance(usable, dict) else None,
        "data_through": (usable or {}).get("data_through") if isinstance(usable, dict) else None,
        "horizons": {},
    }
    if usable is None:
        return base
    for name in spec.horizons:
        cell = (usable.get("horizons") or {}).get(name)
        if not isinstance(cell, dict):
            base["horizons"][name] = {"available": False, "reason": f"no sizing block for {name}"}
            continue
        edge = cell.get("edge") or {}
        lots = cell.get("lots") or {}
        gate = cell.get("gate") or {}
        base["horizons"][name] = {
            "available": True,
            "decision": cell.get("decision"),
            "side": cell.get("side"),
            "risk_pct": _num(cell.get("risk_pct")),
            "notional_pct": _num(cell.get("notional_pct")),
            "stop_bps": _num(cell.get("stop_bps")),
            "invalidation_return_pct": _num(cell.get("invalidation_return_pct")),
            "lots_available": bool(lots.get("available")) and _num(lots.get("value")) is not None,
            "lots_value": _num(lots.get("value")),
            "edge": {
                "gross_edge_bps": _num(edge.get("gross_edge_bps")),
                "net_edge_bps": _num(edge.get("net_edge_bps")),
                "min_edge_bps": _num(edge.get("min_edge_bps")),
                "passes": edge.get("passes"),
            }
            if edge
            else None,
            "gate_passed": gate.get("passed"),
            "gate_rules": [item.get("rule") for item in (gate.get("reasons") or []) if isinstance(item, dict)],
        }
    return base


def portfolio_context(record, instrument, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "portfolio")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "07_strategy/08_portfolio_construction",
        "status": (usable or {}).get("status") if isinstance(usable, dict) else None,
        "empty": bool((usable or {}).get("empty")) if isinstance(usable, dict) else None,
        "exposure_unit": (usable or {}).get("exposure_unit") if isinstance(usable, dict) else None,
        "targets": [],
        "excluded": [],
    }
    if usable is None:
        return base
    base["targets"] = [t for t in (usable.get("targets") or []) if isinstance(t, dict)]
    base["excluded"] = [e for e in (usable.get("excluded") or []) if isinstance(e, dict)]
    return base


def limits_context(record, as_of, spec):
    usable, age, why = _usable(record, as_of, spec, "risk_limits")
    base = {
        "available": usable is not None,
        "as_of": (record or {}).get("as_of") if isinstance(record, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "07_strategy/09_risk_limits",
        "verdicts": [],
    }
    if usable is None:
        return base
    raw = []
    for key in ("verdicts", "candidates", "proposals"):
        if isinstance(usable.get(key), list):
            raw = [item for item in usable[key] if isinstance(item, dict)]
            break
    if not raw and usable.get("verdict"):
        raw = [usable]
    verdicts = []
    for item in raw:
        verdict = item.get("verdict") or item.get("decision") or item.get("status")
        verdicts.append(
            {
                "candidate_id": item.get("candidate_id") or item.get("id"),
                "target_id": item.get("target_id"),
                "instrument": item.get("instrument"),
                "horizon": item.get("horizon"),
                "strategy_id": item.get("strategy_id"),
                "verdict": str(verdict).lower() if verdict is not None else None,
                "reasons": item.get("reasons") or item.get("reason"),
            }
        )
    base["verdicts"] = verdicts
    return base


def library_context(index, as_of, spec):
    usable, age, why = _usable(index, as_of, spec, "strategy_library index")
    base = {
        "available": usable is not None,
        "as_of": (index or {}).get("as_of") if isinstance(index, dict) else None,
        "age_days": age,
        "reason": why,
        "source": "07_strategy/04_strategy_library",
        "library_state": (usable or {}).get("library_state") if isinstance(usable, dict) else None,
        "total": int((usable or {}).get("total") or 0) if isinstance(usable, dict) else 0,
        "active": [],
        "registered_total": None,
        "validated_ids": [],
        "index_reason": None,
    }
    if usable is None:
        return base
    base["index_reason"] = usable.get("reason")
    base["registered_total"] = ((usable.get("registered") or {}).get("total"))
    base["validated_ids"] = list(((usable.get("validation") or {}).get("validated_ids")) or [])
    active = []
    for item in usable.get("strategies") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("state") or "").lower() != "active":
            continue
        active.append(
            {
                "id": item.get("id") or item.get("strategy_id"),
                "instrument": item.get("instrument"),
                "horizon": item.get("horizon"),
                "version": item.get("version"),
            }
        )
    base["active"] = active
    return base


def active_strategy(library, instrument, horizon):
    matches = [
        item
        for item in (library.get("active") or [])
        if item.get("instrument") == instrument and item.get("horizon") == horizon
    ]
    return matches[0] if matches else None


def _match_verdict(limits, instrument, horizon, target):
    want_ids = {target.get("target_id"), target.get("candidate_id")}
    want_ids.discard(None)
    for item in limits.get("verdicts") or []:
        if item.get("target_id") in want_ids or item.get("candidate_id") in want_ids:
            return item
    for item in limits.get("verdicts") or []:
        if item.get("instrument") != instrument or item.get("horizon") != horizon:
            continue
        strategy_id = target.get("strategy_id")
        if item.get("strategy_id") in (None, strategy_id):
            return item
    return None


def _edge_block(forecast_h, cost_h, side, sizing_h):
    """Sizing's edge first; warna 06.09 distribution + 07.06 cost se recompute."""
    edge = (sizing_h or {}).get("edge") if isinstance(sizing_h, dict) else None
    if isinstance(edge, dict) and any(edge.get(k) is not None for k in ("gross_edge_bps", "net_edge_bps", "passes")):
        return {
            "gross_edge_bps": edge.get("gross_edge_bps"),
            "net_edge_bps": edge.get("net_edge_bps"),
            "min_edge_bps": edge.get("min_edge_bps"),
            "passes": edge.get("passes"),
            "source": "07.07 sizing edge",
        }
    if side not in SIDES or not isinstance(forecast_h, dict) or not forecast_h.get("available"):
        return {"gross_edge_bps": None, "net_edge_bps": None, "min_edge_bps": None, "passes": None, "source": None}
    mean = forecast_h.get("mean_pct")
    if mean is None:
        return {"gross_edge_bps": None, "net_edge_bps": None, "min_edge_bps": None, "passes": None, "source": None}
    sign = 1.0 if side == LONG else -1.0
    gross = round(sign * float(mean) * 100.0, 4)
    side_cost = (cost_h or {}).get(side) if isinstance(cost_h, dict) else None
    if not isinstance(side_cost, dict) or side_cost.get("round_trip_bps") is None or side_cost.get("min_edge_bps") is None:
        return {"gross_edge_bps": gross, "net_edge_bps": None, "min_edge_bps": None, "passes": None, "source": "06.09 distribution only"}
    net = round(gross - float(side_cost["round_trip_bps"]), 4)
    passes = bool(net > 0 and gross >= float(side_cost["min_edge_bps"]))
    return {
        "gross_edge_bps": gross,
        "net_edge_bps": net,
        "min_edge_bps": round(float(side_cost["min_edge_bps"]), 4),
        "passes": passes,
        "source": "recomputed from 06.09 distribution + 07.06 cost",
    }


def _unique_codes(breaches):
    seen = []
    for item in breaches:
        code = item.get("code")
        if code not in seen:
            seen.append(code)
    return seen


def _pick_reason(breaches, priority):
    codes = _unique_codes(breaches)
    for code in priority:
        if code in codes:
            return code
    return codes[0] if codes else None


def horizon_intent(
    instrument,
    horizon,
    days,
    contexts,
    spec,
    portfolio_target=None,
    excluded=None,
):
    forecast = contexts["forecast"]["horizons"].get(horizon) if contexts["forecast"]["available"] else None
    abstention = contexts["abstention"]["horizons"].get(horizon) if contexts["abstention"]["available"] else None
    routing = contexts["routing"]["horizons"].get(horizon) if contexts["routing"]["available"] else None
    cost = contexts["cost"]["horizons"].get(horizon) if contexts["cost"]["available"] else None
    sizing = contexts["sizing"]["horizons"].get(horizon) if contexts["sizing"]["available"] else None
    library = contexts["library"]
    portfolio = contexts["portfolio"]
    limits = contexts["limits"]

    breaches = []

    if not contexts["forecast"]["available"]:
        breaches.append(_breach("missing_data", "input", "forecast_missing", detail=contexts["forecast"]["reason"]))
    elif not isinstance(forecast, dict) or not forecast.get("available"):
        breaches.append(_breach("missing_data", "input", "forecast_horizon_missing", value=horizon, detail="06.09 forecast block missing for this horizon"))
    if not contexts["abstention"]["available"]:
        breaches.append(_breach("missing_data", "input", "abstention_missing", detail=contexts["abstention"]["reason"]))
    if not contexts["routing"]["available"]:
        breaches.append(_breach("missing_data", "input", "routing_missing", detail=contexts["routing"]["reason"]))
    if not contexts["cost"]["available"]:
        breaches.append(_breach("missing_data", "input", "cost_missing", detail=contexts["cost"]["reason"]))
    if not contexts["sizing"]["available"]:
        breaches.append(_breach("missing_data", "input", "sizing_missing", detail=contexts["sizing"]["reason"]))
    elif not isinstance(sizing, dict) or not sizing.get("available"):
        breaches.append(_breach("missing_data", "input", "sizing_horizon_missing", value=horizon, detail="07.07 sizing block missing for this horizon"))
    if not library["available"]:
        breaches.append(_breach("missing_data", "input", "strategy_library_missing", detail=library["reason"]))
    if not portfolio["available"]:
        breaches.append(_breach("missing_data", "input", "portfolio_missing", detail=portfolio["reason"]))

    if isinstance(forecast, dict) and forecast.get("available"):
        if not forecast.get("calibration_available"):
            breaches.append(
                _breach(
                    "calibration_unavailable",
                    "calibration",
                    "calibration_available",
                    value=forecast.get("skill_vs_random_walk"),
                    detail="06.09 calibration block missing, unavailable or skill null",
                )
            )
        else:
            skill = forecast.get("skill_vs_random_walk")
            if skill is None or float(skill) <= spec.min_skill_vs_random_walk:
                breaches.append(
                    _breach(
                        "no_edge",
                        "calibration",
                        "skill_non_positive",
                        value=skill,
                        threshold=spec.min_skill_vs_random_walk,
                        detail="skill_vs_random_walk <= 0 — no calibrated directional edge",
                    )
                )

    if isinstance(abstention, dict):
        decision = abstention.get("decision")
        if decision != "trade_allowed":
            breaches.append(
                _breach(
                    "abstention",
                    "abstention",
                    "abstention_no_trade",
                    value=decision,
                    threshold="trade_allowed",
                    detail=f"06.10 {horizon} decision {decision} (pair-level {contexts['abstention']['decision']})",
                )
            )

    if library["available"]:
        chosen = active_strategy(library, instrument, horizon)
        if chosen is None:
            breaches.append(
                _breach(
                    "no_validated_strategy",
                    "strategy",
                    "no_validated_strategy",
                    value=len([s for s in library["active"] if s.get("instrument") == instrument and s.get("horizon") == horizon]),
                    threshold=1,
                    detail=(
                        f"library_state {library.get('library_state')}; "
                        f"{library.get('registered_total')} registered, {len(library.get('validated_ids') or [])} validated; "
                        "no active validated spec for this instrument x horizon"
                    ),
                )
            )

    if isinstance(routing, dict) and routing.get("available"):
        if float(routing.get("factor") or 0.0) <= 0.0:
            breaches.append(
                _breach(
                    "route_off",
                    "routing",
                    "route_off",
                    value=routing.get("factor"),
                    threshold=0.0,
                    detail=f"max routing sizing_factor across {routing.get('strategies')} {horizon} strategies = {routing.get('factor')}",
                )
            )

    side = (sizing or {}).get("side") if isinstance(sizing, dict) else None
    if side not in SIDES and isinstance(portfolio_target, dict):
        candidate_side = portfolio_target.get("direction")
        if candidate_side in SIDES:
            side = candidate_side
    edge = _edge_block(forecast, cost, side, sizing)
    if forecast is not None and context_available(forecast):
        if edge.get("passes") is False or (
            edge.get("net_edge_bps") is not None and float(edge["net_edge_bps"]) <= 0
        ) or (
            edge.get("gross_edge_bps") is not None
            and edge.get("min_edge_bps") is not None
            and float(edge["gross_edge_bps"]) < float(edge["min_edge_bps"])
        ):
            breaches.append(
                _breach(
                    "net_edge_below_cost",
                    "edge",
                    "net_edge_below_cost",
                    value=edge.get("net_edge_bps"),
                    threshold=edge.get("min_edge_bps"),
                    detail=(
                        f"gross {edge.get('gross_edge_bps')} bps, net {edge.get('net_edge_bps')} bps, "
                        f"min_edge {edge.get('min_edge_bps')} bps ({edge.get('source')})"
                    ),
                )
            )
    if isinstance(sizing, dict) and sizing.get("available"):
        if sizing.get("decision") != "position":
            if not breaches:
                breaches.append(
                    _breach(
                        "no_edge",
                        "sizing",
                        "sizing_no_position",
                        value=sizing.get("decision"),
                        threshold="position",
                        detail=f"07.07 sizing gate rules: {sizing.get('gate_rules')}",
                    )
                )
        elif portfolio_target is not None and side in SIDES:
            target_side = portfolio_target.get("direction")
            if target_side in SIDES and target_side != side:
                breaches.append(
                    _breach(
                        "no_edge",
                        "sizing",
                        "direction_mismatch",
                        value={"sizing": side, "portfolio": target_side},
                        detail="07.07 side and 07.08 target direction disagree — fail closed",
                    )
                )

    target = portfolio_target
    limits_verdict = None
    if portfolio["available"]:
        if target is None:
            detail = None
            rule = "portfolio_empty" if portfolio.get("empty") else "no_portfolio_target"
            if isinstance(excluded, dict):
                detail = f"portfolio excluded this candidate: {excluded.get('stage')} / {excluded.get('reason')}"
                rule = f"portfolio_excluded:{excluded.get('reason')}"
            else:
                detail = f"portfolio status {portfolio.get('status')}; no target for {instrument} {horizon}"
            breaches.append(
                _breach(
                    "limit_blocked",
                    "portfolio",
                    rule,
                    value=portfolio.get("status"),
                    detail=detail,
                )
            )
        else:
            if not limits["available"]:
                breaches.append(
                    _breach(
                        "missing_data",
                        "limits",
                        "limit_verdict_missing",
                        detail=(
                            "07.09 limits record missing/stale; a portfolio target needs a "
                            "binding allow/capped verdict — fail closed"
                        ),
                    )
                )
            else:
                limits_verdict = _match_verdict(limits, instrument, horizon, target)
                if limits_verdict is None:
                    breaches.append(
                        _breach(
                            "missing_data",
                            "limits",
                            "limit_verdict_missing",
                            detail="no 07.09 verdict matched this portfolio target — fail closed",
                        )
                    )
                elif limits_verdict.get("verdict") == "blocked":
                    breaches.append(
                        _breach(
                            "limit_blocked",
                            "limits",
                            "limit_blocked",
                            value=limits_verdict.get("verdict"),
                            detail=str(limits_verdict.get("reasons")),
                        )
                    )
                elif limits_verdict.get("verdict") not in ("allowed", "capped"):
                    breaches.append(
                        _breach(
                            "missing_data",
                            "limits",
                            "limit_verdict_unknown",
                            value=limits_verdict.get("verdict"),
                            detail="07.09 verdict not allowed/capped/blocked",
                        )
                    )

    reason = _pick_reason(breaches, spec.reason_priority)
    action = "propose" if not breaches else "no_trade"

    if action == "propose":
        strategy = active_strategy(library, instrument, horizon) or {}
        size = {
            "unit": portfolio.get("exposure_unit") or "pct_equity",
            "notional": _num(target.get("notional")),
            "risk_pct": _num(target.get("risk_pct")) if target.get("risk_pct") is not None else (sizing or {}).get("risk_pct"),
            "notional_pct": (sizing or {}).get("notional_pct"),
            "lots": _num(target.get("lots")) if target.get("lots") is not None else (sizing or {}).get("lots_value"),
            "lots_available": (target.get("lots") is not None) or bool((sizing or {}).get("lots_available")),
        }
        direction = target.get("direction")
        strategy_id = target.get("strategy_id") or strategy.get("id")
        notional = size.get("notional")
        risk_pct = size.get("risk_pct")
        if not notional or notional <= 0 or not risk_pct or risk_pct <= 0 or direction not in SIDES or not strategy_id:
            reason = "no_edge"
            action = "no_trade"
            breaches.append(
                _breach(
                    "no_edge",
                    "sizing",
                    "non_positive_size",
                    value={"notional": notional, "risk_pct": risk_pct, "direction": direction, "strategy_id": strategy_id},
                    detail="portfolio target carried non-positive size or no validated strategy id — fail closed",
                )
            )
    if action == "no_trade":
        direction = None
        strategy_id = None
        size = {
            "unit": portfolio.get("exposure_unit") or "pct_equity",
            "notional": 0.0,
            "risk_pct": 0.0,
            "notional_pct": 0.0,
            "lots": None,
            "lots_available": False,
        }

    invalidation = {
        "return_pct": (sizing or {}).get("invalidation_return_pct") if isinstance(sizing, dict) else None,
        "stop_bps": (sizing or {}).get("stop_bps") if isinstance(sizing, dict) else None,
        "basis": "06.09 forecast distribution 80% band edge via 07.07 sizing; price stop is Layer 08",
    }
    if invalidation["return_pct"] is None and edge.get("gross_edge_bps") is not None and forecast:
        q10, q90 = forecast.get("q10_pct"), forecast.get("q90_pct")
        if side == LONG and q10 is not None:
            invalidation["return_pct"] = round(float(q10), 4)
            invalidation["stop_bps"] = round(abs(float(q10)) * 100.0, 4)
        elif side == SHORT and q90 is not None:
            invalidation["return_pct"] = round(float(q90), 4)
            invalidation["stop_bps"] = round(abs(float(q90)) * 100.0, 4)

    evidence = {
        "forecast": forecast if isinstance(forecast, dict) else {"available": False, "reason": contexts["forecast"]["reason"]},
        "calibration": {
            "available": bool((forecast or {}).get("calibration_available")),
            "skill_vs_random_walk": (forecast or {}).get("skill_vs_random_walk"),
            "skill_vs_unconditional": (forecast or {}).get("skill_vs_unconditional"),
            "calibration_error": (forecast or {}).get("calibration_error"),
            "effective_n": (forecast or {}).get("effective_n"),
        },
        "cost": {
            "available": bool(contexts["cost"]["available"]),
            "as_of": contexts["cost"].get("as_of"),
            "estimated": contexts["cost"].get("estimated"),
            "side": side,
            "round_trip_bps": ((cost or {}).get(side) or {}).get("round_trip_bps") if isinstance(cost, dict) and side in SIDES else None,
            "min_edge_bps": ((cost or {}).get(side) or {}).get("min_edge_bps") if isinstance(cost, dict) and side in SIDES else None,
        },
        "edge": edge,
        "sizing": {
            "available": bool(contexts["sizing"]["available"]),
            "as_of": contexts["sizing"].get("as_of"),
            "result": contexts["sizing"].get("result"),
            "decision": (sizing or {}).get("decision"),
            "side": (sizing or {}).get("side"),
            "risk_pct": (sizing or {}).get("risk_pct"),
            "notional_pct": (sizing or {}).get("notional_pct"),
            "stop_bps": (sizing or {}).get("stop_bps"),
            "lots_available": (sizing or {}).get("lots_available"),
            "gate_rules": (sizing or {}).get("gate_rules"),
        },
        "routing": {
            "available": bool(contexts["routing"]["available"]),
            "as_of": contexts["routing"].get("as_of"),
            "route": (routing or {}).get("route"),
            "factor": (routing or {}).get("factor"),
            "strategies": (routing or {}).get("strategies"),
        },
        "abstention": {
            "available": bool(contexts["abstention"]["available"]),
            "as_of": contexts["abstention"].get("as_of"),
            "pair_decision": contexts["abstention"].get("decision"),
            "pair_strict_no_trade": contexts["abstention"].get("pair_strict_no_trade"),
            "pair_decision_reasons": contexts["abstention"].get("decision_reasons"),
            "decision": (abstention or {}).get("decision"),
            "score": (abstention or {}).get("score"),
            "source": (abstention or {}).get("source"),
        },
        "portfolio": {
            "available": bool(portfolio["available"]),
            "as_of": portfolio.get("as_of"),
            "status": portfolio.get("status"),
            "empty": portfolio.get("empty"),
            "target": target if isinstance(target, dict) else None,
        },
        "limits": {
            "available": bool(limits["available"]),
            "as_of": limits.get("as_of"),
            "verdict": limits_verdict.get("verdict") if isinstance(limits_verdict, dict) else None,
            "reason": limits.get("reason"),
        },
    }

    order = {code: index for index, code in enumerate(spec.reason_priority)}
    breaches.sort(key=lambda item: (order.get(item["code"], len(order)), item["code"]))

    rationale = (
        f"propose — all hard rules passed; size from 07.07/07.08/07.09 target"
        if action == "propose"
        else "no_trade — " + "; ".join(_unique_codes(breaches))
    )

    return {
        "horizon": horizon,
        "days": days,
        "action": action,
        "reason": reason,
        "reasons": breaches,
        "direction": direction,
        "size": size,
        "entry": {
            "type": spec.entry_type,
            "note": "intent only — Layer 08 selects venue/price and runs pre-trade risk",
        },
        "invalidation": invalidation,
        "expiry": {
            "days": days,
            "rule": f"hold to horizon end ({days} trading days); trading-day calendar is Layer 08",
        },
        "strategy_id": strategy_id,
        "evidence": evidence,
        "rationale": rationale,
    }


def context_available(forecast_h):
    return isinstance(forecast_h, dict) and bool(forecast_h.get("available"))


def _aggregate_reasons(intents, priority):
    by_code = {}
    for name, intent in intents.items():
        for item in intent.get("reasons") or []:
            code = item.get("code")
            entry = by_code.setdefault(
                code,
                {
                    "code": code,
                    "horizons": [],
                    "scope": item.get("scope"),
                    "rule": item.get("rule"),
                    "value": item.get("value"),
                    "threshold": item.get("threshold"),
                    "detail": item.get("detail"),
                },
            )
            if name not in entry["horizons"]:
                entry["horizons"].append(name)
    order = {code: index for index, code in enumerate(priority)}
    return sorted(by_code.values(), key=lambda entry: (order.get(entry["code"], len(order)), entry["code"]))


def decision_state(
    instrument,
    as_of,
    forecast=None,
    abstention=None,
    routing=None,
    cost=None,
    sizing=None,
    portfolio=None,
    limits=None,
    library=None,
    spec=None,
):
    spec = spec or DecisionSpec()
    contexts = {
        "forecast": forecast_context(forecast, instrument, as_of, spec),
        "abstention": abstention_context(abstention, instrument, as_of, spec),
        "routing": routing_context(routing, instrument, as_of, spec),
        "cost": cost_context(cost, instrument, as_of, spec),
        "sizing": sizing_context(sizing, instrument, as_of, spec),
        "portfolio": portfolio_context(portfolio, instrument, as_of, spec),
        "limits": limits_context(limits, as_of, spec),
        "library": library_context(library, as_of, spec),
    }

    targets_by_key = {}
    for target in contexts["portfolio"]["targets"]:
        key = (target.get("instrument"), target.get("horizon"))
        targets_by_key.setdefault(key, target)
    excluded_by_key = {}
    for entry in contexts["portfolio"]["excluded"]:
        key = (entry.get("instrument"), entry.get("horizon"))
        if key not in excluded_by_key:
            excluded_by_key[key] = entry

    horizons = {}
    for name, days in spec.horizons.items():
        horizons[name] = horizon_intent(
            instrument,
            name,
            days,
            contexts,
            spec,
            portfolio_target=targets_by_key.get((instrument, name)),
            excluded=excluded_by_key.get((instrument, name)),
        )

    intents = [block for block in horizons.values() if block["action"] == "propose"]
    decision = "propose" if intents else "no_trade"
    reasons = _aggregate_reasons(horizons, spec.reason_priority)
    if decision == "propose":
        reason = "all_hard_rules_passed"
    else:
        reason = "no_trade"
        for name in spec.horizons:
            if horizons[name].get("reason"):
                reason = horizons[name]["reason"]
                break

    available = bool(contexts["forecast"]["available"] or contexts["abstention"]["available"])
    dates = []
    for block in (
        contexts["forecast"],
        contexts["cost"],
        contexts["sizing"],
        contexts["abstention"],
        contexts["routing"],
        contexts["portfolio"],
        contexts["limits"],
    ):
        value = block.get("data_through") or block.get("as_of")
        if isinstance(value, str) and len(value) >= 10 and value[:4].isdigit():
            dates.append(value[:10])
    data_through = max(dates) if dates else as_of

    gates = {
        "hard_rules": [
            "abstention per-horizon decision == trade_allowed",
            "calibration available and skill_vs_random_walk > 0",
            "active validated strategy for instrument x horizon (07.04)",
            "routing sizing_factor > 0 (07.05)",
            "gross_edge_bps >= min_edge_bps and net_edge_bps > 0 (07.06/07.07)",
            "portfolio constructed with target (07.08) and not excluded",
            "binding 07.09 limit verdict allowed or capped",
            "all required inputs fresh (<= max_source_age_days, not future)",
        ],
        "reason_priority": list(spec.reason_priority),
        "per_horizon": {
            name: {
                "action": block["action"],
                "reason": block["reason"],
                "breaches": len(block["reasons"]),
            }
            for name, block in horizons.items()
        },
        "outcome": "proposed" if intents else "no_trade",
    }

    inputs = {
        "forecast": {
            "available": contexts["forecast"]["available"],
            "as_of": contexts["forecast"]["as_of"],
            "age_days": contexts["forecast"]["age_days"],
            "reason": contexts["forecast"]["reason"],
            "pair": contexts["forecast"]["pair"],
            "regime": contexts["forecast"]["regime"],
            "data_through": contexts["forecast"]["data_through"],
        },
        "abstention": {
            "available": contexts["abstention"]["available"],
            "as_of": contexts["abstention"]["as_of"],
            "age_days": contexts["abstention"]["age_days"],
            "reason": contexts["abstention"]["reason"],
            "decision": contexts["abstention"]["decision"],
            "pair_strict_no_trade": contexts["abstention"]["pair_strict_no_trade"],
        },
        "routing": {
            "available": contexts["routing"]["available"],
            "as_of": contexts["routing"]["as_of"],
            "age_days": contexts["routing"]["age_days"],
            "reason": contexts["routing"]["reason"],
            "strategies_total": contexts["routing"]["strategies_total"],
        },
        "cost": {
            "available": contexts["cost"]["available"],
            "as_of": contexts["cost"]["as_of"],
            "age_days": contexts["cost"]["age_days"],
            "reason": contexts["cost"]["reason"],
            "estimated": contexts["cost"]["estimated"],
        },
        "sizing": {
            "available": contexts["sizing"]["available"],
            "as_of": contexts["sizing"]["as_of"],
            "age_days": contexts["sizing"]["age_days"],
            "reason": contexts["sizing"]["reason"],
            "result": contexts["sizing"]["result"],
        },
        "portfolio": {
            "available": contexts["portfolio"]["available"],
            "as_of": contexts["portfolio"]["as_of"],
            "age_days": contexts["portfolio"]["age_days"],
            "reason": contexts["portfolio"]["reason"],
            "status": contexts["portfolio"]["status"],
            "empty": contexts["portfolio"]["empty"],
            "targets": len(contexts["portfolio"]["targets"]),
            "excluded": len(contexts["portfolio"]["excluded"]),
        },
        "risk_limits": {
            "available": contexts["limits"]["available"],
            "as_of": contexts["limits"]["as_of"],
            "age_days": contexts["limits"]["age_days"],
            "reason": contexts["limits"]["reason"],
            "verdicts": len(contexts["limits"]["verdicts"]),
            "binding": True,
        },
        "strategy_library": {
            "available": contexts["library"]["available"],
            "as_of": contexts["library"]["as_of"],
            "age_days": contexts["library"]["age_days"],
            "reason": contexts["library"]["reason"],
            "library_state": contexts["library"]["library_state"],
            "active": len(contexts["library"]["active"]),
            "registered_total": contexts["library"]["registered_total"],
            "validated_ids": contexts["library"]["validated_ids"],
            "index_reason": contexts["library"]["index_reason"],
        },
    }

    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": available,
        "decision": decision,
        "reason": reason,
        "reasons": reasons,
        "data_through": data_through,
        "inputs": inputs,
        "horizons": horizons,
        "intents": intents,
        "gates": gates,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
