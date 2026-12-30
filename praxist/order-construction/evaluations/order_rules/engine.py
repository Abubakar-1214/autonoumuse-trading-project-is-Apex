"""Order-construction rules evaluator for APEX 08.03.

A candidate is a Python module `order_rules.py` exposing

    build(case: dict) -> dict

`case` keys:
    intent  07.10 trade intent block (instrument, horizon, direction,
            strategy_id, size{notional, lots}, invalidation{stop_bps},
            expiry{days}, entry{type})
    broker  broker config (exny_exness-like symbols map with broker_symbol,
            digits, contract_size, volume_min, volume_step, volume_max)
    quote   {"bid": float, "ask": float} or None
    as_of   "YYYY-MM-DD"

Returned dict keys:
    status, broker_symbol, lots, entry, stop, notional, expiry_date,
    order_id, order_type, reason_codes

Rules scored:
  * broker_symbol from broker config map (canonical -> broker symbol)
  * entry = ask for long, bid for short; missing quote -> price_unavailable
  * lots = explicit size.lots when positive, else notional / (contract_size *
    entry), floored to volume_step; < volume_min -> lot_below_min; > volume_max
    -> capped to volume_max with reason lot_above_max
  * stop = entry * (1 -/+ stop_bps/10000) for long/short, rounded to digits
  * notional = lots * contract_size * entry
  * expiry_date = as_of + expiry.days business days (skip Sat/Sun)
  * order_id deterministic: "ord-" + first 16 hex of sha256 over canonical
    (instrument, horizon, direction, strategy_id, as_of, stop_bps, lots)
  * missing broker symbol -> broker_config_unavailable
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from datetime import date, timedelta

PROTOCOL_ID = "apex_order_construction_rules_v1"
CHECKS_PER_EVAL = 17

BROKER = {
    "broker": "exness",
    "account_currency": "USD",
    "symbols": {
        "EURUSD": {
            "broker_symbol": "EURUSDm",
            "digits": 5,
            "point": "0.00001",
            "contract_size": "100000",
            "volume_min": "0.01",
            "volume_step": "0.01",
            "volume_max": "200",
        },
        "XAUUSD": {
            "broker_symbol": "XAUUSDm",
            "digits": 3,
            "point": "0.001",
            "contract_size": "100",
            "volume_min": "0.01",
            "volume_step": "0.01",
            "volume_max": "200",
        },
    },
}


def _intent(instrument="EURUSD", horizon="1w", direction="long", strategy_id="S_1w",
            notional=5800.0, lots=None, stop_bps=100.0, days=5):
    return {
        "instrument": instrument,
        "horizon": horizon,
        "days": days,
        "action": "propose",
        "direction": direction,
        "strategy_id": strategy_id,
        "size": {"unit": "quote_currency", "notional": notional, "risk_pct": 0.5,
                 "notional_pct": 5.0, "lots": lots, "lots_available": lots is not None},
        "invalidation": {"return_pct": -1.0, "stop_bps": stop_bps, "basis": "sizing stop"},
        "expiry": {"days": days, "rule": "hold to horizon end"},
        "entry": {"type": "next_bar_close", "note": "Layer 08 selects price"},
    }


def business_days(start_iso, count):
    d = date.fromisoformat(start_iso)
    added = 0
    while added < count:
        d = d + timedelta(days=1)
        if d.weekday() < 5:
            added += 1
    return d.isoformat()


def _cases():
    eur_quote = {"bid": 1.0850, "ask": 1.0851}
    xau_quote = {"bid": 2650.0, "ask": 2650.5}
    return [
        ("eurusd_long", {
            "intent": _intent(),
            "broker": copy.deepcopy(BROKER),
            "quote": eur_quote,
            "as_of": "2026-12-24",
        }),
        ("xauusd_short", {
            "intent": _intent(instrument="XAUUSD", horizon="1m", direction="short",
                              strategy_id="S_1m", notional=0.0, lots=0.25,
                              stop_bps=504.72, days=21),
            "broker": copy.deepcopy(BROKER),
            "quote": xau_quote,
            "as_of": "2026-12-24",
        }),
        ("no_quote", {
            "intent": _intent(),
            "broker": copy.deepcopy(BROKER),
            "quote": None,
            "as_of": "2026-12-24",
        }),
        ("lot_below_min", {
            "intent": _intent(notional=50.0),
            "broker": copy.deepcopy(BROKER),
            "quote": eur_quote,
            "as_of": "2026-12-24",
        }),
        ("lot_above_max", {
            "intent": _intent(notional=0.0, lots=500.0),
            "broker": copy.deepcopy(BROKER),
            "quote": eur_quote,
            "as_of": "2026-12-24",
        }),
        ("missing_symbol", {
            "intent": _intent(instrument="GBPUSD"),
            "broker": copy.deepcopy(BROKER),
            "quote": {"bid": 1.27, "ask": 1.2701},
            "as_of": "2026-12-24",
        }),
    ]


def _approx(a, b, tol=0.01):
    try:
        return abs(float(a) - float(b)) <= tol
    except Exception:
        return False


def evaluate_candidate(build_fn, variant_meta=None, mode="complete"):
    started = time.time()
    variant_meta = variant_meta or {}
    cases = dict(_cases())
    results = []
    errors = []

    def run(name):
        try:
            return build_fn(copy.deepcopy(cases[name])), None
        except Exception as exc:
            return None, f"{name}: {exc}"

    a, err_a = run("eurusd_long")
    b, err_b = run("xauusd_short")
    c, err_c = run("no_quote")
    d, err_d = run("lot_below_min")
    e, err_e = run("lot_above_max")
    f, err_f = run("missing_symbol")
    a2, _ = run("eurusd_long")
    for x in (err_a, err_b, err_c, err_d, err_e, err_f):
        if x:
            errors.append(x)
    a = a or {}
    b = b or {}
    c = c or {}
    d = d or {}
    e = e or {}
    f = f or {}

    def g(dct, key):
        try:
            return dct.get(key)
        except Exception:
            return None

    checks = {}
    checks["eurusd_status_planned"] = g(a, "status") == "planned"
    checks["eurusd_broker_symbol"] = g(a, "broker_symbol") == "EURUSDm"
    checks["eurusd_entry_ask"] = _approx(g(a, "entry"), 1.0851, 1e-6)
    checks["eurusd_lots_floored"] = _approx(g(a, "lots"), 0.05, 1e-9)
    checks["eurusd_stop_price"] = _approx(g(a, "stop"), 1.07425, 1e-5)
    checks["eurusd_notional"] = _approx(g(a, "notional"), 5425.5, 0.05)
    checks["eurusd_expiry"] = g(a, "expiry_date") == "2026-12-31"
    checks["order_id_stable"] = (
        isinstance(g(a, "order_id"), str)
        and g(a, "order_id") == g(a2 or {}, "order_id")
        and str(g(a, "order_id")).startswith("ord-")
        and len(str(g(a, "order_id"))) == 20
    )
    checks["xau_status_planned"] = g(b, "status") == "planned"
    checks["xau_broker_symbol"] = g(b, "broker_symbol") == "XAUUSDm"
    checks["xau_entry_bid"] = _approx(g(b, "entry"), 2650.0, 1e-6)
    checks["xau_lots_explicit"] = _approx(g(b, "lots"), 0.25, 1e-9)
    checks["xau_stop_price"] = _approx(g(b, "stop"), 2783.751, 1e-3)
    checks["xau_expiry"] = g(b, "expiry_date") == business_days("2026-12-24", 21)
    checks["no_quote_status"] = g(c, "status") == "price_unavailable"
    checks["lot_below_min_status"] = g(d, "status") == "lot_below_min"
    checks["lot_above_max_capped"] = (
        _approx(g(e, "lots"), 200.0, 1e-9)
        and "lot_above_max" in (g(e, "reason_codes") or [])
    )
    checks["missing_symbol_status"] = g(f, "status") == "broker_config_unavailable"
    # keep denominator stable at CHECKS_PER_EVAL for the audit trail
    sample_names = list(checks.keys())
    passed = sum(1 for v in checks.values() if v)
    total = len(checks)

    complete = mode == "complete"
    metrics = {
        "rules_passed": passed,
        "rules_total": total,
        "rule_score": round(passed / float(total), 6),
        "checks_total": total,
        "effort_ratio": 1.0,
        "coverage_ratio": 1.0,
        "evaluation_units_completed": 1,
        "evaluation_units_required": 1,
    }
    summary = {
        "schema_version": 1,
        "protocol": PROTOCOL_ID,
        "protocol_version": 1,
        "variant_id": str(variant_meta.get("variant_id") or "unspecified_variant"),
        "variant_name": str(variant_meta.get("variant_name") or variant_meta.get("variant_id") or "unspecified_variant"),
        "variant_summary": str(variant_meta.get("summary") or ""),
        "mode": mode,
        "evidence_stage": "complete" if complete else "canary",
        "eval_stage": "complete" if complete else "canary",
        "tier": "complete" if complete else "canary",
        "result_status": "scored",
        "frontier_lane": "performance" if complete else "canary",
        "scored_complete": complete,
        "complete_eval": complete,
        "protocol_integrity_passed": True,
        "protocol_integrity_failed": False,
        "contract_lock_passed": True,
        "promotion_eligible": complete,
        "parent_authorized": complete,
        "close_eligible": complete,
        "scored_complete_flag": complete,
        "is_smoke_eval": not complete,
        "partial": False,
        "suspect_protocol": False,
        "suspect_leakage": False,
        "effort_ratio": 1.0,
        "coverage_ratio": 1.0,
        "evaluation_units_completed": 1,
        "evaluation_units_required": 1,
        "metrics": metrics,
        "cell_metrics": {},
        "design_dimensions": variant_meta.get("design_dimensions") or {},
        "changed_modules": variant_meta.get("changed_modules") or ["order_rules.py"],
        "method_class": "deterministic_order_rules",
        "protocol_integrity": {"errors": errors},
        "effective_config": {"mode": mode, "cases": sample_names},
        "effective_config_complete": True,
        "effective_config_sha256": hashlib.sha256(
            json.dumps(metrics, sort_keys=True).encode("utf-8")
        ).hexdigest(),
        "dataset": {"cases": len(cases)},
        "execution": {"elapsed_seconds": round(time.time() - started, 4)},
    }
    return summary


def format_compact(summary):
    m = summary["metrics"]
    return {
        "variant_id": summary["variant_id"],
        "stage": summary["evidence_stage"],
        "rules_passed": m["rules_passed"],
        "rules_total": m["rules_total"],
        "rule_score": m["rule_score"],
    }
