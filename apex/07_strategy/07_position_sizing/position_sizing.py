"""Position sizing from the calibrated forecast distribution — not a confidence number.

Contract: apex/07_strategy/07_position_sizing/CONTEXT.md

Size forecast distribution se aata hai, kisi "confidence" number se nahi:

    edge      forecast quantile points ka mean (gross expected move) minus 07.06
              round-trip cost; net edge > 0 aur gross >= min_edge_bps
    gate      skill_vs_random_walk > 0, 06.10 abstention horizon == trade_allowed,
              07.04 library mein validated strategy, 07.05 routing factor > 0
    kelly     full f* = mu_net / sigma^2; fractional = kelly_fraction × f*  (<= 1/4 Kelly)
    vol       notional_pct = vol_target_horizon_pct / sigma_pct × 100 (vol targeting)
    size      min(fractional Kelly, vol target, per-trade risk cap)
              × routing factor × (1 - uncertainty score) × carry tail haircut
    risk_pct  notional_pct × stop_bps / 100   (stop = 80% band edge of the forecast)
    lots      sirf equity + price ke saath (Layer 08) — warna unavailable

No validated strategy, skill <= 0, or net edge <= 0 → size 0 (`no_position`), never a
small made-up number.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)


@dataclass(frozen=True)
class SizingSpec:
    horizons: dict = field(default_factory=lambda: {"1w": 5, "1m": 21, "3m": 63})
    kelly_fraction: float = 0.25
    kelly_cap: float = 0.25
    vol_target_horizon_pct: float = 1.0
    risk_budget_pct: float = 0.5
    max_risk_per_trade_pct: float = 1.0
    min_risk_pct: float = 0.01
    carry_tail_haircut: float = 0.75
    min_skill_vs_random_walk: float = 0.0
    max_source_age_days: int = 7
    stop_quantiles: dict = field(default_factory=lambda: {"long": "10", "short": "90"})

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "kelly_fraction": min(self.kelly_fraction, self.kelly_cap),
            "kelly_cap": self.kelly_cap,
            "vol_target_horizon_pct": self.vol_target_horizon_pct,
            "risk_budget_pct": self.risk_budget_pct,
            "max_risk_per_trade_pct": self.max_risk_per_trade_pct,
            "min_risk_pct": self.min_risk_pct,
            "carry_tail_haircut": self.carry_tail_haircut,
            "min_skill_vs_random_walk": self.min_skill_vs_random_walk,
            "max_source_age_days": self.max_source_age_days,
            "stop_quantiles": dict(self.stop_quantiles),
            "sizing_rule": "min(fractional_kelly, vol_target, risk_cap) x route x (1 - uncertainty) x carry_tail",
        }


LIMITS = {
    "distribution_basis": "gross expected move = equal-weight mean of the calibrated quantile points (q10..q90) of 06.09's conditional log-return distribution; tails beyond q10/q90 are not captured",
    "not_confidence": "size comes from the calibrated distribution and cost, never from a confidence score",
    "skill_gate": "skill_vs_random_walk <= 0 on a horizon -> size 0 on that horizon",
    "no_validated_strategy": "07.04 library has 0 active strategies (0 validated) -> no position regardless of the distribution",
    "cost_gate": "gross edge must clear 07.06 min_edge_bps (round trip + 25% safety margin); net edge = gross - round_trip",
    "kelly_approximation": "f* = mu_net / sigma^2 is the continuous (small-return) Kelly approximation; fractional cap <= 1/4 Kelly",
    "kelly_fraction_cap": "kelly_fraction <= 0.25 enforced; no full-Kelly sizing",
    "vol_target": "notional_pct = vol_target_horizon_pct / sigma_h; size is the minimum of Kelly, vol target and the per-trade risk cap",
    "stop_is_distribution_edge": "stop_bps = |q10| (long) or q90 (short) of the same forecast — the 80% band edge, not a price stop from fills",
    "uncertainty_shrink": "06.10 per-horizon model uncertainty score shrinks size by (1 - score); never sizes up",
    "carry_tail_haircut": "if the side is the 06.05 carry side and crash_tail_present, size x carry_tail_haircut (negative skew prior)",
    "equity_unavailable": "account equity and execution do not exist yet (Layer 08) -> lots/units and currency notional are unavailable; size is in % of equity",
    "risk_limits_default": "07.09 risk limits not implemented -> spec default risk budget; flagged in risk_budget.risk_limits",
    "routing_factor": "07.05 sizing_factor multiplies size (active 1.0, reduced 0.5, off 0.0); off -> no position",
    "point_in_time": "inputs pinned to <= as_of; stale (> max_source_age_days) or future sources are refused",
    "not_a_trade": "sizing record is a size, not an order — 07.10 decision gate and Layer 08 execution own the trade",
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


def _breach(scope, rule, value=None, threshold=None, detail=None):
    return {"scope": scope, "rule": rule, "value": value, "threshold": threshold, "detail": detail}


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
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    sigma = math.sqrt(variance)
    q10 = points.get("10", points[keys[0]])
    q90 = points.get("90", points[keys[-1]])
    median = points.get("50", values[len(values) // 2])
    return {
        "available": True,
        "mean_pct": round(mean, 4),
        "median_pct": round(median, 4),
        "sigma_pct": round(sigma, 4),
        "q10_pct": round(q10, 4),
        "q90_pct": round(q90, 4),
        "n_points": len(points),
        "basis": "equal-weight mean and population sigma of the calibrated quantile points",
    }


def edge_for_side(stats, side, cost_side, spec):
    """Gross expected move from the distribution, net of 07.06 round-trip cost."""
    if not stats.get("available"):
        return {"available": False, "reason": stats.get("reason") or "distribution unavailable"}
    sign = 1.0 if side == LONG else -1.0
    gross = round(sign * float(stats["mean_pct"]) * 100.0, 4)
    round_trip = (cost_side or {}).get("round_trip_bps")
    min_edge = (cost_side or {}).get("min_edge_bps")
    if round_trip is None or min_edge is None:
        return {"available": False, "reason": "cost model has no round_trip_bps/min_edge_bps for this side"}
    net = round(gross - float(round_trip), 4)
    stop_pct = stats["q10_pct"] if side == LONG else stats["q90_pct"]
    stop_bps = round(abs(float(stop_pct)) * 100.0, 4)
    meets = gross >= float(min_edge)
    return {
        "available": True,
        "side": side,
        "gross_edge_bps": gross,
        "round_trip_bps": round(float(round_trip), 4),
        "min_edge_bps": round(float(min_edge), 4),
        "safety_margin_bps": round(float(min_edge) - float(round_trip), 4),
        "net_edge_bps": net,
        "meets_min_edge": bool(meets),
        "net_positive": bool(net > 0),
        "passes": bool(net > 0 and meets),
        "stop_bps": stop_bps,
        "invalidation_return_pct": round(float(stop_pct), 4),
        "reason": "gross edge = distribution mean for this side; net = gross - round_trip; pass needs net > 0 and gross >= min_edge_bps",
    }


def kelly_size(net_edge_bps, sigma_pct, stop_bps, spec):
    """Fractional Kelly: f* = mu_net / sigma^2, sized at kelly_fraction × f* (cap <= 1/4)."""
    multiplier = min(float(spec.kelly_fraction), float(spec.kelly_cap))
    base = {"fraction_of_full_kelly": multiplier, "kelly_cap": spec.kelly_cap}
    if net_edge_bps is None or sigma_pct is None or float(sigma_pct) <= 0:
        return {
            **base,
            "available": False,
            "full_kelly": 0.0,
            "fractional_kelly": 0.0,
            "notional_pct": 0.0,
            "risk_pct": 0.0,
            "reason": "degenerate distribution (sigma <= 0)",
        }
    mu = float(net_edge_bps) / 10000.0
    sigma = float(sigma_pct) / 100.0
    full = mu / (sigma * sigma)
    if full <= 0:
        return {
            **base,
            "available": True,
            "full_kelly": round(full, 6),
            "fractional_kelly": 0.0,
            "notional_pct": 0.0,
            "risk_pct": 0.0,
            "reason": "net edge <= 0 — Kelly fraction zero",
        }
    fractional = multiplier * full
    notional_pct = 100.0 * fractional
    risk_pct = notional_pct * float(stop_bps) / 100.0
    return {
        **base,
        "available": True,
        "full_kelly": round(full, 6),
        "fractional_kelly": round(fractional, 6),
        "notional_pct": round(notional_pct, 4),
        "risk_pct": round(risk_pct, 4),
        "reason": "f* = mu_net / sigma^2; notional_pct = 100 x kelly_fraction x f*; risk_pct = notional_pct x stop_bps / 100",
    }


def vol_target_size(sigma_pct, stop_bps, spec):
    """Vol targeting: notional so the position's horizon vol equals the target."""
    if sigma_pct is None or float(sigma_pct) <= 0:
        return {
            "available": False,
            "target_horizon_vol_pct": spec.vol_target_horizon_pct,
            "horizon_vol_pct": sigma_pct,
            "notional_pct": 0.0,
            "risk_pct": 0.0,
            "reason": "degenerate distribution (sigma <= 0)",
        }
    notional_pct = 100.0 * float(spec.vol_target_horizon_pct) / float(sigma_pct)
    risk_pct = notional_pct * float(stop_bps) / 100.0
    return {
        "available": True,
        "target_horizon_vol_pct": spec.vol_target_horizon_pct,
        "horizon_vol_pct": round(float(sigma_pct), 4),
        "notional_pct": round(notional_pct, 4),
        "risk_pct": round(risk_pct, 4),
        "reason": "notional_pct = 100 x vol_target_horizon_pct / sigma_pct; risk_pct = notional_pct x stop_bps / 100",
    }


def route_factor(routing, instrument, horizon):
    """07.05 sizing_factor (active 1.0 / reduced 0.5 / off 0.0) for this horizon."""
    if not isinstance(routing, dict) or not routing.get("available", True):
        return {"available": False, "factor": 0.0, "route": "off", "strategies": 0, "reason": "routing unavailable — sizing fails closed"}
    strategies = [
        item
        for item in (routing.get("strategies") or [])
        if isinstance(item, dict) and item.get("horizon") == horizon
    ]
    if not strategies:
        return {"available": True, "factor": 0.0, "route": "off", "strategies": 0, "reason": f"no routed strategy for {horizon} — factor 0"}
    factors = []
    for item in strategies:
        factor = item.get("sizing_factor")
        if factor is None:
            factor = (item.get("current_regime") or {}).get("sizing_factor")
        factors.append(float(factor) if factor is not None else 0.0)
    best = max(factors)
    label = "active" if best >= 1.0 else ("reduced" if best > 0.0 else "off")
    return {
        "available": True,
        "factor": round(best, 4),
        "route": label,
        "strategies": len(strategies),
        "active": sum(1 for value in factors if value >= 1.0),
        "reduced": sum(1 for value in factors if 0.0 < value < 1.0),
        "off": sum(1 for value in factors if value <= 0.0),
        "reason": f"max routing sizing_factor (after validation/change-point/transition gates) across {len(strategies)} {horizon} strategies = {round(best, 4)}",
    }


def abstention_factor(abstention, horizon):
    """06.10 per-horizon gate + uncertainty shrink factor (1 - model uncertainty score)."""
    if not isinstance(abstention, dict) or not abstention.get("available", True):
        return {
            "available": False,
            "decision": "no_trade",
            "score": 1.0,
            "factor": 0.0,
            "pair_decision": None,
            "reason": "abstention unavailable — size 0",
        }
    cell = (abstention.get("horizons") or {}).get(horizon) or {}
    decision = cell.get("decision") or abstention.get("decision") or "no_trade"
    uncertainty = cell.get("model_uncertainty") or {}
    score = uncertainty.get("score")
    score = 1.0 if score is None else max(0.0, min(1.0, float(score)))
    return {
        "available": True,
        "decision": decision,
        "score": round(score, 4),
        "factor": round(1.0 - score, 4),
        "pair_decision": abstention.get("decision"),
        "reason": f"06.10 horizon decision {decision}; model uncertainty {round(score, 4)} shrinks size by (1 - score)",
    }


def carry_context(carry, as_of, spec):
    """06.05 carry premium context — which side earns carry and whether a crash tail exists."""
    if not isinstance(carry, dict) or not carry.get("available"):
        return {
            "available": False,
            "side": None,
            "kind": None,
            "verdict": None,
            "crash_tail": None,
            "long_pct_per_year": None,
            "short_pct_per_year": None,
            "age_days": None,
            "reason": "no carry_premium record",
        }
    age = _fresh(carry.get("as_of"), as_of, spec)
    block = carry.get("carry") or {}
    crash = carry.get("crash_risk") or {}
    if age is None:
        return {
            "available": False,
            "side": None,
            "kind": None,
            "verdict": None,
            "crash_tail": None,
            "long_pct_per_year": None,
            "short_pct_per_year": None,
            "age_days": None,
            "reason": f"carry record dated {carry.get('as_of')} is stale or future as of {as_of}",
        }
    return {
        "available": True,
        "side": block.get("side"),
        "kind": block.get("kind"),
        "verdict": (carry.get("verdict") or {}).get("label"),
        "crash_tail": crash.get("label"),
        "long_pct_per_year": block.get("long_pct_per_year"),
        "short_pct_per_year": block.get("short_pct_per_year"),
        "carry_as_of": block.get("carry_as_of"),
        "age_days": age,
        "uip_warning": block.get("uip_warning"),
        "reason": "carry side and crash-tail label from 06.05; broker swap cost itself is already in 07.06 round_trip_bps",
    }


def carry_tail_factor(side, carry_block, spec):
    if not carry_block.get("available"):
        return {"factor": 1.0, "applied": False, "reason": "carry context unavailable — no tail haircut applied"}
    if carry_block.get("side") == side and carry_block.get("crash_tail") == "crash_tail_present":
        return {
            "factor": float(spec.carry_tail_haircut),
            "applied": True,
            "reason": f"{side} is the 06.05 carry side and a crash tail is recorded — size x {spec.carry_tail_haircut}",
        }
    if carry_block.get("side") == side:
        return {"factor": 1.0, "applied": False, "reason": f"{side} is the carry side but no crash tail is recorded"}
    return {"factor": 1.0, "applied": False, "reason": f"{side} is not the carry side; carry cost is already in round_trip_bps"}


def lots_for(notional_pct, equity, price, broker_symbol, instrument):
    """Lots from equity + price + instrument intel contract size, rounded DOWN to volume_step."""
    if equity is None:
        return {
            "available": False,
            "value": None,
            "reason": "account equity unavailable — execution/account is Layer 08; size is % of equity",
        }
    if price is None:
        return {"available": False, "value": None, "reason": "no entry price — execution is Layer 08"}
    if not isinstance(broker_symbol, dict) or broker_symbol.get("contract_size") is None:
        return {"available": False, "value": None, "reason": f"no instrument-intel contract size for {instrument}"}
    if notional_pct is None or float(notional_pct) <= 0:
        return {"available": True, "value": 0.0, "below_minimum": True, "reason": "size 0"}
    notional_usd = float(equity) * float(notional_pct) / 100.0
    contract = float(broker_symbol["contract_size"])
    step = float(broker_symbol.get("volume_step") or 0.01)
    minimum = float(broker_symbol.get("volume_min") or step)
    maximum = broker_symbol.get("volume_max")
    raw_lots = notional_usd / float(price) / contract
    steps = math.floor(raw_lots / step + 1e-9)
    lots = round(steps * step, 4)
    if maximum is not None:
        lots = min(lots, float(maximum))
    below = lots < minimum
    return {
        "available": True,
        "value": 0.0 if below else lots,
        "raw_lots": round(raw_lots, 6),
        "notional_usd": round(notional_usd, 2),
        "contract_size": contract,
        "volume_min": minimum,
        "volume_step": step,
        "below_minimum": bool(below),
        "rounding": "floor to volume_step (never up)",
        "reason": "floored below minimum volume" if below else "rounded down to volume_step",
    }


def _source_available(record, as_of, spec):
    if not isinstance(record, dict) or not record.get("available", False):
        return {"available": False, "age_days": None, "as_of": None, "reason": "record missing or unavailable"}
    age = _fresh(record.get("as_of"), as_of, spec)
    if age is None:
        return {
            "available": False,
            "age_days": None,
            "as_of": record.get("as_of"),
            "reason": f"record dated {record.get('as_of')} is stale or future as of {as_of}",
        }
    return {"available": True, "age_days": age, "as_of": str(record.get("as_of"))[:10], "reason": "fresh"}


def _library_state(library, instrument):
    if not isinstance(library, dict):
        return {
            "available": False,
            "library_state": None,
            "total": 0,
            "active": [],
            "registered_total": None,
            "validated_ids": [],
            "as_of": None,
            "reason": "strategy library index unavailable",
        }
    strategies = [item for item in (library.get("strategies") or []) if isinstance(item, dict)]
    active = [
        item
        for item in strategies
        if item.get("state", item.get("status")) == "active"
        and str(item.get("instrument", "")).upper() == instrument
    ]
    validation = library.get("validation") or {}
    registered = library.get("registered") or {}
    return {
        "available": True,
        "library_state": library.get("library_state") or ("empty" if not strategies else "populated"),
        "total": int(library.get("total", len(strategies)) or 0),
        "active": active,
        "registered_total": registered.get("by_status") and sum(registered["by_status"].values()) or registered.get("total"),
        "validated_ids": list(validation.get("validated_ids") or []),
        "as_of": str(library.get("as_of"))[:10] if library.get("as_of") else None,
        "reason": library.get("reason"),
    }


def _size_horizon(
    name,
    horizon,
    days,
    forecast,
    cost,
    abstention,
    routing,
    carry_block,
    library_state,
    broker,
    equity,
    price,
    spec,
):
    reasons = []
    fc_cell = ((forecast.get("horizons") or {}).get(horizon) or {})
    fc = fc_cell.get("forecast") or {}
    cal = fc_cell.get("calibration") or {}
    forecast_ok = bool(fc.get("available"))
    calibration_ok = bool(cal.get("available"))
    stats = distribution_stats(fc.get("quantiles_pct")) if forecast_ok else {"available": False, "reason": "forecast unavailable"}

    cost_sides = ((cost.get("horizons") or {}).get(horizon) or {}).get("sides") or {}
    cost_ok = all(side in cost_sides for side in SIDES)

    by_side = {}
    for side in SIDES:
        if stats.get("available") and cost_ok:
            by_side[side] = edge_for_side(stats, side, cost_sides.get(side), spec)
        else:
            by_side[side] = {"available": False, "side": side, "reason": "forecast distribution or cost side unavailable"}

    available_sides = [side for side in SIDES if by_side[side].get("available")]
    if available_sides:
        side = max(available_sides, key=lambda key: (by_side[key]["net_edge_bps"], by_side[key]["gross_edge_bps"]))
    else:
        side = LONG
    edge = by_side[side]

    if not forecast_ok:
        reasons.append(_breach("forecast", "forecast_unavailable", detail="06.09 horizon forecast unavailable"))
    if not stats.get("available"):
        reasons.append(_breach("forecast", "distribution_unavailable", detail=stats.get("reason")))
    if not calibration_ok:
        reasons.append(_breach("calibration", "calibration_unavailable", detail="06.09 calibration block unavailable"))
    else:
        skill = ((cal.get("brier") or {}).get("skill_vs_random_walk"))
        if skill is None:
            reasons.append(_breach("calibration", "skill_missing", detail="calibration has no skill_vs_random_walk"))
        elif float(skill) <= float(spec.min_skill_vs_random_walk):
            reasons.append(
                _breach(
                    "calibration",
                    "skill_non_positive",
                    value=round(float(skill), 4),
                    threshold=spec.min_skill_vs_random_walk,
                    detail="no calibrated skill over random walk — size 0",
                )
            )

    abst = abstention_factor(abstention, horizon)
    if not abst["available"]:
        reasons.append(_breach("abstention", "abstention_unavailable", detail=abst["reason"]))
    elif abst["decision"] != "trade_allowed":
        reasons.append(
            _breach("abstention", "abstention_no_trade", value=abst["decision"], threshold="trade_allowed")
        )

    if not cost_ok:
        reasons.append(_breach("cost", "cost_unavailable", detail=f"07.06 has no {horizon} sides for both long and short"))
    elif edge.get("available"):
        if not edge["net_positive"]:
            reasons.append(
                _breach("edge", "net_edge_not_positive", value=edge["net_edge_bps"], threshold=0.0)
            )
        if not edge["meets_min_edge"]:
            reasons.append(
                _breach(
                    "edge",
                    "gross_edge_below_min_edge",
                    value=edge["gross_edge_bps"],
                    threshold=edge["min_edge_bps"],
                )
            )

    route = route_factor(routing, name, horizon)
    if not route["available"]:
        reasons.append(_breach("routing", "routing_unavailable", detail=route["reason"]))
    elif route["factor"] <= 0.0:
        reasons.append(
            _breach("routing", "route_off", value=route["factor"], threshold=0.0, detail=route["reason"])
        )

    if not library_state.get("available"):
        reasons.append(_breach("strategy", "strategy_library_unavailable", detail=library_state.get("reason")))
    elif not library_state["active"]:
        reasons.append(
            _breach(
                "strategy",
                "no_validated_strategy",
                value=0,
                threshold=1,
                detail=library_state.get("reason") or "07.04 library has no active strategy",
            )
        )
    else:
        matched = [
            item
            for item in library_state["active"]
            if item.get("horizon") == horizon
            and item.get("direction_rule", "two_sided") in ("two_sided", f"{side}_only")
        ]
        if not matched:
            reasons.append(
                _breach(
                    "strategy",
                    "no_strategy_match",
                    value=0,
                    threshold=1,
                    detail=f"no active validated strategy for {horizon}/{side}",
                )
            )

    stop_bps = edge.get("stop_bps") if edge.get("available") else None
    if edge.get("available") and not (stop_bps and stop_bps > 0):
        reasons.append(_breach("sizing", "degenerate_stop", value=stop_bps, threshold=0.0))

    kelly = kelly_size(edge.get("net_edge_bps"), stats.get("sigma_pct"), stop_bps, spec)
    vol = vol_target_size(stats.get("sigma_pct"), stop_bps, spec)
    caps = {
        "risk_budget_pct": float(spec.risk_budget_pct),
        "max_risk_per_trade_pct": float(spec.max_risk_per_trade_pct),
    }
    cap_risk = min(caps["risk_budget_pct"], caps["max_risk_per_trade_pct"])
    candidates = {
        "kelly": float(kelly.get("risk_pct") or 0.0) if kelly.get("available") else 0.0,
        "vol_target": float(vol.get("risk_pct") or 0.0) if vol.get("available") else 0.0,
        "risk_cap": cap_risk,
    }
    raw_risk = min(candidates.values())
    binding = min(candidates, key=candidates.get) if raw_risk > 0 else None

    uncertainty_f = float(abst["factor"]) if abst["available"] else 0.0
    carry_f = carry_tail_factor(side, carry_block, spec)
    route_f = float(route["factor"]) if route["available"] else 0.0

    risk_pct = 0.0
    notional_pct = 0.0
    decision = "no_position"
    if not reasons and stop_bps and raw_risk > 0:
        risk_pct = round(raw_risk * route_f * uncertainty_f * carry_f["factor"], 4)
        if risk_pct < float(spec.min_risk_pct):
            reasons.append(
                _breach(
                    "sizing",
                    "below_minimum_size",
                    value=risk_pct,
                    threshold=spec.min_risk_pct,
                    detail="cost-aware minimum size — below min_risk_pct, no position",
                )
            )
            risk_pct = 0.0
        else:
            notional_pct = round(risk_pct * 100.0 / stop_bps, 4)
            decision = "position"

    if decision == "position":
        lots = lots_for(notional_pct, equity, price, broker, name)
        if lots.get("available") and lots.get("below_minimum"):
            reasons.append(
                _breach(
                    "sizing",
                    "below_minimum_lot",
                    value=lots.get("raw_lots"),
                    threshold=lots.get("volume_min"),
                    detail="floored lots below broker volume_min — no position",
                )
            )
            risk_pct = 0.0
            notional_pct = 0.0
            decision = "no_position"
    else:
        lots = {"available": False, "value": None, "reason": "no_position — size 0"}

    calibration_out = {
        "available": calibration_ok,
        "skill_vs_random_walk": ((cal.get("brier") or {}).get("skill_vs_random_walk")),
        "calibration_error": cal.get("calibration_error"),
        "effective_n": cal.get("effective_n"),
        "n": cal.get("n"),
    }

    return {
        "days": days,
        "decision": decision,
        "side": side,
        "risk_pct": round(risk_pct, 4),
        "notional_pct": round(notional_pct, 4),
        "lots": lots,
        "stop_bps": stop_bps,
        "invalidation_return_pct": edge.get("invalidation_return_pct") if edge.get("available") else None,
        "distribution": {
            **stats,
            "p_up": fc.get("p_up"),
            "vol_daily_pct": fc.get("vol_daily_pct"),
            "scale_pct": fc.get("scale_pct"),
        },
        "calibration": calibration_out,
        "edge": edge,
        "by_side": by_side,
        "kelly": kelly,
        "vol_target": vol,
        "cap": {**caps, "binding": binding, "risk_before_factors_pct": round(raw_risk, 4)},
        "factors": {
            "route": round(route_f, 4),
            "route_label": route.get("route"),
            "uncertainty": round(uncertainty_f, 4),
            "uncertainty_score": abst.get("score"),
            "carry_tail": carry_f["factor"],
            "carry_tail_applied": carry_f["applied"],
            "combined": round(route_f * uncertainty_f * carry_f["factor"], 4),
        },
        "abstention": abst,
        "routing": route,
        "carry": {**carry_block, "tail_factor": carry_f},
        "gate": {"passed": not reasons, "reasons": reasons},
    }


def sizing_state(
    instrument,
    as_of,
    forecast=None,
    cost=None,
    carry=None,
    abstention=None,
    routing=None,
    library=None,
    spec=None,
    equity=None,
    price=None,
    broker=None,
):
    """Ek instrument ka poora sizing record — distribution se edge, cost gate, size."""
    spec = spec or SizingSpec()
    name = str(instrument).upper()
    day = str(as_of)[:10]

    forecast_src = _source_available(forecast, day, spec)
    cost_src = _source_available(cost, day, spec)
    carry_block = carry_context(carry, day, spec)
    library_state = _library_state(library, name)

    inputs = {
        "forecast": {
            **forecast_src,
            "source": "06_forecasting/09_calibration",
            "pair": (forecast or {}).get("pair") if isinstance(forecast, dict) else None,
            "data_through": (forecast or {}).get("data_through") if isinstance(forecast, dict) else None,
            "regime": (forecast or {}).get("regime") if isinstance(forecast, dict) else None,
        },
        "cost": {
            **cost_src,
            "source": "07_strategy/06_cost_model",
            "data_through": (cost or {}).get("data_through") if isinstance(cost, dict) else None,
            "estimated": (cost or {}).get("estimated") if isinstance(cost, dict) else None,
        },
        "carry": carry_block,
        "abstention": {
            "available": bool(isinstance(abstention, dict) and abstention.get("available", False)),
            "decision": (abstention or {}).get("decision") if isinstance(abstention, dict) else None,
            "as_of": str(abstention.get("as_of"))[:10] if isinstance(abstention, dict) and abstention.get("as_of") else None,
            "source": "06_forecasting/10_abstention",
        },
        "routing": {
            "available": bool(isinstance(routing, dict) and routing.get("available", False)),
            "as_of": str(routing.get("as_of"))[:10] if isinstance(routing, dict) and routing.get("as_of") else None,
            "source": "07_strategy/05_regime_routing",
        },
        "strategy_library": {
            "available": library_state.get("available"),
            "library_state": library_state.get("library_state"),
            "total": library_state.get("total"),
            "active": len(library_state.get("active") or []),
            "registered_total": library_state.get("registered_total"),
            "validated_ids": library_state.get("validated_ids"),
            "as_of": library_state.get("as_of"),
            "reason": library_state.get("reason"),
        },
        "equity": {
            "available": equity is not None,
            "value": equity,
            "reason": None if equity is not None else "account equity unavailable — execution/account is Layer 08",
        },
        "instrument_intel": {
            "available": isinstance(broker, dict) and broker.get("contract_size") is not None,
            "contract_size": (broker or {}).get("contract_size") if isinstance(broker, dict) else None,
            "volume_min": (broker or {}).get("volume_min") if isinstance(broker, dict) else None,
            "volume_step": (broker or {}).get("volume_step") if isinstance(broker, dict) else None,
            "source": "01_integrity/07_instrument_intel",
        },
    }

    risk_budget = {
        "risk_per_trade_pct": spec.risk_budget_pct,
        "max_risk_per_trade_pct": spec.max_risk_per_trade_pct,
        "min_risk_pct": spec.min_risk_pct,
        "kelly_fraction_of_full": min(spec.kelly_fraction, spec.kelly_cap),
        "vol_target_horizon_pct": spec.vol_target_horizon_pct,
        "carry_tail_haircut": spec.carry_tail_haircut,
        "source": "spec_default_pending_07_09",
        "risk_limits": {
            "available": False,
            "reason": "07.09 risk limits not implemented — spec default risk budget used; binding limit verdict pending",
        },
    }

    base = {
        "instrument": name,
        "as_of": day,
        "risk_budget": risk_budget,
        "inputs": inputs,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }

    if not (forecast_src["available"] and cost_src["available"]):
        missing = []
        if not forecast_src["available"]:
            missing.append(f"forecast: {forecast_src['reason']}")
        if not cost_src["available"]:
            missing.append(f"cost: {cost_src['reason']}")
        return {
            **base,
            "available": False,
            "result": "unavailable",
            "reason": "core input unavailable — " + "; ".join(missing),
            "reasons": [
                _breach("input", "forecast_unavailable" if not forecast_src["available"] else "cost_unavailable", detail="; ".join(missing))
            ],
            "data_through": day,
            "horizons": {},
        }

    horizons = {}
    for horizon, days in spec.horizons.items():
        horizons[horizon] = _size_horizon(
            name,
            horizon,
            days,
            forecast,
            cost,
            abstention,
            routing,
            carry_block,
            library_state,
            broker,
            equity,
            price,
            spec,
        )

    any_position = any(block["decision"] == "position" for block in horizons.values())
    result = "position" if any_position else "no_position"

    aggregated = {}
    order = []
    for horizon, block in horizons.items():
        for breach in block["gate"]["reasons"]:
            key = (breach["scope"], breach["rule"])
            if key not in aggregated:
                aggregated[key] = dict(breach, horizons=[])
                order.append(key)
            if horizon not in aggregated[key]["horizons"]:
                aggregated[key]["horizons"].append(horizon)
    reasons = [aggregated[key] for key in order]

    if result == "position":
        sized = [horizon for horizon, block in horizons.items() if block["decision"] == "position"]
        reason = "position sized from the calibrated distribution on " + ", ".join(sized)
    elif reasons:
        reason = "no_position — " + "; ".join(
            f"{item['rule']} [{','.join(item['horizons'])}]" for item in reasons
        )
    else:
        reason = "no_position — size 0"

    dates = [
        value
        for value in (
            forecast_src.get("as_of"),
            cost_src.get("as_of"),
            carry_block.get("carry_as_of"),
        )
        if value
    ]

    return {
        **base,
        "available": True,
        "result": result,
        "reason": reason,
        "reasons": reasons,
        "data_through": max(dates) if dates else day,
        "horizons": horizons,
    }
