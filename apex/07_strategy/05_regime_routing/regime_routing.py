"""Regime, horizon aur change-point routing — kaunsi strategy kis haalat mein chalegi.

Contract: apex/07_strategy/05_regime_routing/CONTEXT.md

Routing fusion se alag record hai: fusion batata hai kaunse signals ek hi baat hain,
routing batata hai kis regime aur horizon mein strategy ka edge tika hai. Strategy
"hamesha on" nahi hoti:

    regime_applicability[label]  = active | reduced | off   (OOS by_regime evidence se)
    cell thin / missing          -> unknown -> off           (guess nahi)
    active change-point          -> affected model family off, warna reduced
    regime transition_alert      -> reduced                  (06.02)
    validation verdict           -> active sirf `validated` par

Evidence source: strategy-level `by_regime` cell agar maujood ho (07.02 validation
record ya strategy spec), warna 06.09 calibration ka `by_regime` cell (forecast model
ka Brier skill — proxy evidence, strategy-specific PnL nahi). Aaj koi strategy-level
by_regime cell maujood nahi, is liye record `evidence_sources` mein yeh saaf likhta hai.

Sizing factor: active = 1.0, reduced = 0.5 (floor; do baar shrink nahi hota), off = 0.0.
`off` ka matlab trade nahi — gate ke liye `no_trade`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

ROUTE_ACTIVE = "active"
ROUTE_REDUCED = "reduced"
ROUTE_OFF = "off"

TREND_AXIS = ("trend", "range", "transition")
VOL_AXIS = ("calm", "normal", "stressed")
REGIME_LABELS = tuple(f"{trend}_{vol}" for trend in TREND_AXIS for vol in VOL_AXIS)

RULE_FAMILY = {
    "momentum_persistence": "trend_momentum",
    "trend_continuation": "trend_momentum",
    "reversal": "trend_momentum",
}


@dataclass(frozen=True)
class RoutingSpec:
    min_samples: int = 30
    active_min_score: float = 0.0
    reduced_sizing_factor: float = 0.5
    max_source_age_days: int = 7
    regimes: tuple = REGIME_LABELS
    rule_family: dict = field(default_factory=lambda: dict(RULE_FAMILY))

    def to_dict(self):
        return {
            "min_samples": self.min_samples,
            "active_min_score": self.active_min_score,
            "reduced_sizing_factor": self.reduced_sizing_factor,
            "max_source_age_days": self.max_source_age_days,
            "regimes": list(self.regimes),
            "rule_family": dict(self.rule_family),
            "sizing_policy": "active=1.0, reduced=reduced_sizing_factor (floor once), off=0.0",
            "score_rule": "cell score > active_min_score -> active; score <= 0 -> off",
        }


LIMITS = {
    "not_a_trade_signal": "routing batata hai kaunsi strategy kis regime mein allowed hai; direction/entry yahan nahi",
    "separate_from_fusion": "routing 03_signal_fusion se alag record hai — signals ka redundancy yahan nahi",
    "strategy_level_evidence_absent": "07.02 validation reports aaj by_regime breakdown nahi rakhte; cells 06.09 calibration by_regime se aate hain",
    "calibration_is_forecast_model": "06.09 by_regime skill forecast model ka Brier skill hai — strategy-specific PnL nahi",
    "thin_cell_off": "n < min_samples ya thin cell -> unknown -> off; guess nahi",
    "regime_is_context": "06.02 flip_rate 0.24-0.28 hai; routing ek gated switch hai, roz ka reaction nahi",
    "changepoint_delay": "06.03 detection months late ho sakti hai; sirf active persistent break gate karta hai",
    "changepoint_unavailable": "change-point record na ho to active strategies conservative reduce hote hain",
    "two_sided_direction": "two_sided strategy horizon direction se conflict nahi karti",
    "horizon_not_merged": "har strategy ek horizon par; horizon states alag, conflict sirf flag hota hai",
    "point_in_time": "sirf as_of ya usse pehle ke records; stale/future source refuse",
}


def _day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _fresh(source_date, day, spec):
    left, right = _day(source_date), _day(day)
    if left is None or right is None:
        return None
    age = (right - left).days
    if age < 0 or age > spec.max_source_age_days:
        return None
    return age


def _usable(record, day, spec, label):
    if not isinstance(record, dict):
        return None, f"no {label} record"
    if record.get("available") is False:
        return None, record.get("reason") or f"{label} unavailable"
    source_date = record.get("as_of") or record.get("date")
    if source_date and _fresh(source_date, day, spec) is None:
        return None, f"{label} record dated {source_date} is stale or future as of {day}"
    return record, None


def _regime_view(regime, day, spec):
    record, why = _usable(regime, day, spec, "regime")
    if record is None:
        return {
            "available": False,
            "label": None,
            "trend": None,
            "vol_regime": None,
            "transition_alert": False,
            "last_change_bars_ago": None,
            "features": {},
            "as_of": None,
            "source": "06_forecasting/02_market_regime",
            "reason": why,
        }
    label = record.get("regime")
    if not label:
        return {
            "available": False,
            "label": None,
            "trend": None,
            "vol_regime": None,
            "transition_alert": False,
            "last_change_bars_ago": None,
            "features": {},
            "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
            "source": "06_forecasting/02_market_regime",
            "reason": "regime label missing",
        }
    transitions = record.get("transitions") or {}
    return {
        "available": True,
        "label": label,
        "trend": record.get("trend"),
        "vol_regime": record.get("vol_regime"),
        "transition_alert": bool(transitions.get("transition_alert")),
        "last_change_bars_ago": transitions.get("last_change_bars_ago"),
        "features": record.get("features") or {},
        "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
        "source": "06_forecasting/02_market_regime",
    }


def _regime_context(regime, regime_view):
    if not isinstance(regime, dict) or not regime_view.get("available"):
        return {
            "available": False,
            "flip_rate": None,
            "spells": {},
            "note": regime_view.get("reason") or "regime state unavailable",
        }
    transitions = regime.get("transitions") or {}
    return {
        "available": True,
        "flip_rate": transitions.get("flip_rate"),
        "spells": transitions.get("spells") or {},
        "transitions": transitions.get("count"),
        "bars": transitions.get("bars"),
        "transition_alert": bool(transitions.get("transition_alert")),
        "uncertainty": regime.get("transition_uncertainty"),
        "bands": regime.get("bands") or {},
    }


def _changepoint_view(changepoint, day, spec):
    record, why = _usable(changepoint, day, spec, "change_point")
    if record is None:
        return {
            "available": False,
            "break_state": "unavailable",
            "active": False,
            "active_breaks": [],
            "affected_models": [],
            "as_of": None,
            "source": "06_forecasting/03_change_point",
            "reason": why,
        }
    breaks = record.get("breaks") or []
    active = record.get("active_breaks")
    if active is None:
        active = [item for item in breaks if item.get("active")]
    models = set(record.get("affected_models") or [])
    for item in active:
        models.update(item.get("affected_models") or [])
    if not active:
        models = set(record.get("affected_models") or [])
    return {
        "available": True,
        "break_state": record.get("break_state") or ("persistent_break" if active else "no_break"),
        "active": bool(active),
        "active_breaks": active,
        "affected_models": sorted(models),
        "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
        "source": "06_forecasting/03_change_point",
    }


def _horizons_view(horizons, day, spec):
    record, why = _usable(horizons, day, spec, "horizon_state")
    if record is None:
        return {
            "available": False,
            "states": {},
            "conflicts": [],
            "as_of": None,
            "source": "06_forecasting/01_multi_timeframe",
            "reason": why,
        }
    states = {}
    for name, item in (record.get("horizons") or {}).items():
        if not isinstance(item, dict) or item.get("available") is False:
            continue
        states[name] = {
            "label": item.get("label"),
            "z": item.get("z"),
            "return_pct": item.get("return_pct"),
            "vol_ann_pct": item.get("vol_ann_pct"),
            "days": item.get("days"),
        }
    return {
        "available": True,
        "states": states,
        "conflicts": list(record.get("conflicts") or []),
        "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
        "source": "06_forecasting/01_multi_timeframe",
    }


def _calibration_cells(calibration, day, spec):
    """Per horizon: {cells: {regime: cell}, min_samples} — 06.09 by_regime."""
    record, why = _usable(calibration, day, spec, "calibration")
    if record is None:
        return {}, None, why
    out = {}
    for name, item in (record.get("horizons") or {}).items():
        if not isinstance(item, dict):
            continue
        cal = item.get("calibration") or {}
        by_regime = cal.get("by_regime") or {}
        cells = by_regime.get("cells") or {}
        if cells:
            out[name] = {
                "cells": cells,
                "min_samples": by_regime.get("min_samples"),
            }
    return out, str(record.get("as_of"))[:10] if record.get("as_of") else None, None


def _strategy_cells(by_regime):
    if not isinstance(by_regime, dict):
        return {}, None
    if isinstance(by_regime.get("cells"), dict):
        return by_regime["cells"], by_regime.get("min_samples")
    known = set(REGIME_LABELS)
    cells = {
        key: value
        for key, value in by_regime.items()
        if key in known and isinstance(value, dict)
    }
    return cells, by_regime.get("min_samples")


def _score_and_metric(cell, source):
    if source == "strategy_by_regime":
        if cell.get("mean_net_pct") is not None:
            return float(cell["mean_net_pct"]), "mean_net_pct"
        if cell.get("skill_vs_random_walk") is not None:
            return float(cell["skill_vs_random_walk"]), "skill_vs_random_walk"
    else:
        if cell.get("skill_vs_random_walk") is not None:
            return float(cell["skill_vs_random_walk"]), "skill_vs_random_walk"
        if cell.get("mean_net_pct") is not None:
            return float(cell["mean_net_pct"]), "mean_net_pct"
    return None, None


def _cell_entry(cell, source, min_samples, spec):
    if not isinstance(cell, dict):
        return {
            "route": ROUTE_OFF,
            "evidence": "missing",
            "n": None,
            "metric": None,
            "score": None,
            "sizing_factor": 0.0,
            "source": "none",
            "thin": True,
            "reason": "no strategy by_regime cell and no calibration cell for this horizon/regime",
        }

    n = cell.get("n")
    score, metric = _score_and_metric(cell, source)
    thin = (
        cell.get("thin") is True
        or n is None
        or (min_samples is not None and n < min_samples)
    )
    entry = {
        "n": n,
        "metric": metric,
        "score": round(score, 4) if score is not None else None,
        "source": source,
        "thin": bool(thin),
    }

    explicit = cell.get("route")
    if explicit in (ROUTE_ACTIVE, ROUTE_REDUCED, ROUTE_OFF):
        factor = 1.0 if explicit == ROUTE_ACTIVE else (
            spec.reduced_sizing_factor if explicit == ROUTE_REDUCED else 0.0
        )
        return {
            **entry,
            "route": explicit,
            "evidence": "explicit",
            "sizing_factor": factor,
            "reason": f"cell route explicitly {explicit}",
        }

    if thin:
        return {
            **entry,
            "route": ROUTE_OFF,
            "evidence": "thin",
            "sizing_factor": 0.0,
            "reason": f"thin cell: n={n} (min {min_samples}) — unknown, off",
        }
    if score is None:
        return {
            **entry,
            "route": ROUTE_OFF,
            "evidence": "missing",
            "sizing_factor": 0.0,
            "reason": "cell has no score — unknown, off",
        }
    if score > spec.active_min_score:
        return {
            **entry,
            "route": ROUTE_ACTIVE,
            "evidence": "positive",
            "sizing_factor": 1.0,
            "reason": f"{metric} {round(score, 4)} > {spec.active_min_score} on n={n}",
        }
    return {
        **entry,
        "route": ROUTE_OFF,
        "evidence": "non_positive",
        "sizing_factor": 0.0,
        "reason": f"{metric} {round(score, 4)} <= {spec.active_min_score} — no regime skill",
    }


def normalise_strategy(record, spec):
    hypothesis = record.get("hypothesis") or {}
    rule = record.get("rule") or hypothesis.get("rule")
    direction = str(record.get("direction") or hypothesis.get("direction") or "").lower() or None
    by_regime = record.get("by_regime")
    if by_regime is None:
        by_regime = (record.get("strategy_spec") or {}).get("by_regime")
    if by_regime is None:
        by_regime = record.get("regime_applicability")
    family = record.get("model_family") or spec.rule_family.get(rule) or rule or "unknown"
    return {
        "strategy_id": record.get("strategy_id") or record.get("hypothesis_id") or record.get("id"),
        "instrument": record.get("instrument") or record.get("pair"),
        "horizon": record.get("horizon"),
        "direction": direction,
        "rule": rule,
        "model_family": family,
        "validation_verdict": record.get("verdict") or record.get("validation_verdict"),
        "validation_reason": record.get("reason"),
        "validation_available": bool(record.get("available", True)),
        "validation_as_of": record.get("as_of"),
        "by_regime": by_regime,
    }


def regime_applicability_map(strategy, calibration_cells, spec):
    by_cells, strategy_min = _strategy_cells(strategy.get("by_regime"))
    cal = calibration_cells.get(strategy.get("horizon")) or {}
    cal_cells = cal.get("cells") or {}
    cal_min = cal.get("min_samples")
    out = {}
    for label in spec.regimes:
        if label in by_cells:
            entry = _cell_entry(
                by_cells[label],
                "strategy_by_regime",
                strategy_min if strategy_min is not None else spec.min_samples,
                spec,
            )
        elif label in cal_cells:
            entry = _cell_entry(
                cal_cells[label],
                "calibration_by_regime",
                cal_min if cal_min is not None else spec.min_samples,
                spec,
            )
        else:
            entry = _cell_entry(None, "none", spec.min_samples, spec)
        out[label] = entry
    return out


def horizon_match(strategy, horizons_view):
    horizon = strategy.get("horizon")
    direction = strategy.get("direction")
    if not horizons_view.get("available"):
        return {
            "available": False,
            "state_label": None,
            "aligned": None,
            "conflict": False,
            "note": horizons_view.get("reason") or "horizon state record unavailable",
        }
    state = (horizons_view.get("states") or {}).get(horizon)
    if state is None:
        return {
            "available": False,
            "state_label": None,
            "aligned": None,
            "conflict": False,
            "note": f"horizon {horizon} state not present in 06.01 record",
        }
    label = state.get("label")
    if direction in ("up", "down") and label in ("up", "down"):
        conflict = direction != label
        return {
            "available": True,
            "state_label": label,
            "aligned": not conflict,
            "conflict": conflict,
            "note": (
                "direction conflicts with horizon state — flag only, horizons not merged"
                if conflict
                else "strategy direction matches horizon state"
            ),
        }
    if direction in ("up", "down") and label == "flat":
        return {
            "available": True,
            "state_label": label,
            "aligned": None,
            "conflict": False,
            "note": "horizon state flat — no confirmation, no conflict",
        }
    if direction in ("two_sided", "both"):
        return {
            "available": True,
            "state_label": label,
            "aligned": True,
            "conflict": False,
            "note": "two-sided strategy — horizon direction not binding",
        }
    return {
        "available": True,
        "state_label": label,
        "aligned": None,
        "conflict": False,
        "note": "strategy direction unknown — horizon alignment not assessed",
    }


def _changepoint_gate(strategy, changepoint_view):
    if not changepoint_view.get("available"):
        return {
            "applied": True,
            "action": "reduced",
            "affected": False,
            "code": "changepoint_unavailable",
            "reason": "change_point record unavailable — otherwise-active strategies are reduced (conservative)",
        }
    if not changepoint_view.get("active"):
        return {
            "applied": False,
            "action": "none",
            "affected": False,
            "code": None,
            "reason": f"no active break (break_state={changepoint_view.get('break_state')})",
        }
    family = strategy.get("model_family")
    if family in (changepoint_view.get("affected_models") or []):
        return {
            "applied": True,
            "action": "off",
            "affected": True,
            "code": "changepoint_affected",
            "reason": f"active break affects model family {family}",
        }
    return {
        "applied": True,
        "action": "reduced",
        "affected": False,
        "code": "changepoint_active",
        "reason": "active break in market; model family not listed as affected",
    }


def _transition_gate(regime_view):
    if regime_view.get("available") and regime_view.get("transition_alert"):
        return {
            "applied": True,
            "action": "reduced",
            "code": "regime_transition_alert",
            "last_change_bars_ago": regime_view.get("last_change_bars_ago"),
            "reason": "06.02 transition_alert — regime just changed",
        }
    return {
        "applied": False,
        "action": "none",
        "code": None,
        "last_change_bars_ago": regime_view.get("last_change_bars_ago"),
        "reason": "no regime transition alert",
    }


def route_strategy(strategy, regime_view, changepoint_view, horizons_view, calibration_cells, day, spec):
    applicability = regime_applicability_map(strategy, calibration_cells, spec)
    label = regime_view.get("label") if regime_view.get("available") else None

    if label is not None and label in applicability:
        current = dict(applicability[label])
    else:
        current = {
            "route": ROUTE_OFF,
            "evidence": "unavailable",
            "n": None,
            "metric": None,
            "score": None,
            "sizing_factor": 0.0,
            "source": "none",
            "thin": True,
            "reason": regime_view.get("reason") or "regime state unavailable",
        }
    current["label"] = label

    verdict = strategy.get("validation_verdict")
    validation_as_of = strategy.get("validation_as_of")
    if validation_as_of and _fresh(validation_as_of, day, spec) is None:
        validation_gate = {
            "passed": False,
            "verdict": verdict,
            "reason": f"validation record dated {validation_as_of} is stale or future as of {day}",
        }
    elif verdict is None:
        validation_gate = {"passed": False, "verdict": None, "reason": "no validation verdict"}
    elif verdict == "validated":
        validation_gate = {"passed": True, "verdict": verdict, "reason": "strategy validated OOS"}
    else:
        validation_gate = {
            "passed": False,
            "verdict": verdict,
            "reason": f"strategy validation verdict is {verdict} — not validated",
        }

    if not regime_view.get("available"):
        regime_gate = {
            "passed": False,
            "route": ROUTE_OFF,
            "evidence": "unavailable",
            "label": None,
            "reason": regime_view.get("reason") or "regime state unavailable",
        }
    else:
        regime_gate = {
            "passed": current["route"] != ROUTE_OFF,
            "route": current["route"],
            "evidence": current["evidence"],
            "label": label,
            "reason": current["reason"],
        }

    cp_gate = _changepoint_gate(strategy, changepoint_view)
    trans_gate = _transition_gate(regime_view)
    h_match = horizon_match(strategy, horizons_view)

    reasons = []
    route = ROUTE_OFF
    factor = 0.0

    if not regime_view.get("available"):
        reasons.append("regime_unavailable")
    elif not validation_gate["passed"]:
        if verdict == "unavailable":
            reasons.append("strategy_unavailable")
        elif verdict is None:
            reasons.append("validation_missing")
        elif validation_as_of and _fresh(validation_as_of, day, spec) is None:
            reasons.append("validation_stale")
        else:
            reasons.append(f"strategy_not_validated:{verdict}")
    elif current["route"] == ROUTE_OFF:
        reasons.append(f"regime_{current['evidence']}")
    else:
        route = current["route"]
        factor = current["sizing_factor"]
        if route == ROUTE_REDUCED:
            reasons.append("regime_evidence_reduced")
        if cp_gate["action"] == "off":
            route = ROUTE_OFF
            factor = 0.0
            reasons.append(cp_gate["code"])
        elif cp_gate["action"] == "reduced" and route == ROUTE_ACTIVE:
            route = ROUTE_REDUCED
            factor = spec.reduced_sizing_factor
            reasons.append(cp_gate["code"])
        if trans_gate["action"] == "reduced" and route == ROUTE_ACTIVE:
            route = ROUTE_REDUCED
            factor = spec.reduced_sizing_factor
            reasons.append(trans_gate["code"])
        if route == ROUTE_ACTIVE:
            reasons.append("ok")

    return {
        "strategy_id": strategy.get("strategy_id"),
        "instrument": strategy.get("instrument"),
        "horizon": strategy.get("horizon"),
        "direction": strategy.get("direction"),
        "rule": strategy.get("rule"),
        "model_family": strategy.get("model_family"),
        "validation": {
            "verdict": verdict,
            "available": strategy.get("validation_available"),
            "as_of": validation_as_of,
            "reason": strategy.get("validation_reason"),
        },
        "current_regime": current,
        "regime_applicability": applicability,
        "gates": {
            "validation": validation_gate,
            "regime": regime_gate,
            "changepoint": cp_gate,
            "regime_transition": trans_gate,
            "horizon": h_match,
        },
        "route": route,
        "sizing_factor": factor,
        "reasons": reasons,
    }


def _summary(entries, regime_view, changepoint_view):
    by_reason = {}
    by_horizon = {}
    map_cells = {ROUTE_ACTIVE: 0, ROUTE_REDUCED: 0, ROUTE_OFF: 0}
    sources = {"strategy_by_regime": 0, "calibration_by_regime": 0, "none": 0}
    conflicts = 0
    for entry in entries:
        route = entry["route"]
        key = entry["reasons"][0] if entry["reasons"] else route
        by_reason[key] = by_reason.get(key, 0) + 1
        horizon = entry.get("horizon") or "unknown"
        bucket = by_horizon.setdefault(
            horizon, {ROUTE_ACTIVE: 0, ROUTE_REDUCED: 0, ROUTE_OFF: 0}
        )
        bucket[route] += 1
        for cell in entry["regime_applicability"].values():
            map_cells[cell["route"]] = map_cells.get(cell["route"], 0) + 1
        source = entry["current_regime"].get("source") or "none"
        sources[source] = sources.get(source, 0) + 1
        if entry["gates"]["horizon"].get("conflict"):
            conflicts += 1

    return {
        "total": len(entries),
        "active": sum(1 for entry in entries if entry["route"] == ROUTE_ACTIVE),
        "reduced": sum(1 for entry in entries if entry["route"] == ROUTE_REDUCED),
        "off": sum(1 for entry in entries if entry["route"] == ROUTE_OFF),
        "by_reason": by_reason,
        "by_horizon": by_horizon,
        "regime_map_cells": map_cells,
        "current_evidence_sources": sources,
        "horizon_conflicts": conflicts,
        "change_point_active": bool(changepoint_view.get("active")),
        "regime_transition_alert": bool(regime_view.get("transition_alert")),
    }


def routing_state(
    instrument,
    as_of,
    regime=None,
    changepoint=None,
    horizons=None,
    calibration=None,
    strategies=None,
    spec=None,
):
    """Ek instrument ka routing record — regime, gates, per-strategy route."""
    spec = spec or RoutingSpec()
    name = str(instrument).upper()
    day = str(as_of)[:10]

    regime_view = _regime_view(regime, day, spec)
    context = _regime_context(regime, regime_view)
    cp_view = _changepoint_view(changepoint, day, spec)
    horizons_view = _horizons_view(horizons, day, spec)
    cal_cells, cal_as_of, _ = _calibration_cells(calibration, day, spec)

    entries = []
    for record in strategies or []:
        strategy = normalise_strategy(record, spec)
        record_instrument = strategy.get("instrument")
        if record_instrument and str(record_instrument).upper() != name:
            continue
        entries.append(
            route_strategy(
                strategy, regime_view, cp_view, horizons_view, cal_cells, day, spec
            )
        )
    entries.sort(
        key=lambda item: (
            str(item.get("horizon") or ""),
            str(item.get("strategy_id") or ""),
        )
    )

    summary = _summary(entries, regime_view, cp_view)

    dates = [
        regime_view.get("as_of"),
        cp_view.get("as_of"),
        horizons_view.get("as_of"),
        cal_as_of,
    ]
    dates.extend(entry["validation"].get("as_of") for entry in entries)
    dates = [value for value in dates if value and _fresh(value, day, spec) is not None]
    data_through = max(dates) if dates else day

    record = {
        "instrument": name,
        "as_of": day,
        "available": bool(regime_view.get("available")),
        "data_through": data_through,
        "regime": regime_view,
        "regime_context": context,
        "changepoint": cp_view,
        "horizons": horizons_view,
        "strategies": entries,
        "summary": summary,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }
    if not regime_view.get("available"):
        record["reason"] = regime_view.get("reason") or "regime state unavailable"
    return record
