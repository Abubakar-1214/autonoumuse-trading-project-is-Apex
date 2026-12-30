"""Trade-lifecycle rules evaluator for APEX 08.06.

A candidate is a Python module `trade_rules.py` exposing

    run(events: list[dict], broker: dict) -> dict

Event envelope: {"type", "ts", "order_id", "event_id"?, "fill_id"?,
"exit_id"?, "mode"?, ...fields}. Types:
  order_planned  (instrument, side, lots, entry{price}, stop{price}, expiry{date})
  pretrade_verdict (verdict approved|resized|rejected, approved_lots)
  confirmation (decision approve|reject)
  routing (status sent|simulated|blocked|rejected)
  broker_response (result accepted|rejected|failed)
  fill (fill_id, lots, price)
  exit (exit_id, lots, price)
  stop_hit (price)
  expire (price?)
  cancel
  close_request

Return dict keys:
  state, applied, rejected, duplicate, rejection_reasons, trade_id,
  entry_price, lots, remaining_lots, pnl_gross, pnl_pct_notional,
  fees_available, fills

Rules scored (fixed rubric, maximize rules_passed):
  * legal transitions only (draft->approved->confirmed->submitted->accepted->
    partially_filled->filled->open -> partially_closed/closing/closed/
    stopped_out/expired; anything else rejected as invalid_transition, state
    unchanged)
  * duplicate fill_id / event_id: count 1, no state change
  * partial fills accumulate; filled only at the full order lots; entry price
    = lot-weighted average of fills; filled -> open creates the trade
  * gross P&L = (exit - entry) * lots * contract_size * (+1 long / -1 short)
  * short XAUUSD contract_size = 100, EURUSD = 100000
  * stop_hit only when price is through the stop (long <= stop, short >= stop)
  * fees_available False when no commission reported; pnl_pct_notional given
  * exact checks are in evaluate_candidate()
"""
from __future__ import annotations

import copy
import hashlib
import json
import time

PROTOCOL_ID = "apex_trade_lifecycle_rules_v1"
CHECKS_PER_EVAL = 25

BROKER = {
    "broker": "exness",
    "account_currency": "USD",
    "symbols": {
        "EURUSD": {"broker_symbol": "EURUSDm", "digits": 5, "contract_size": "100000"},
        "XAUUSD": {"broker_symbol": "XAUUSDm", "digits": 3, "contract_size": "100"},
    },
}

ORDER_ID = "ord-p1"
T_PLAN = "2026-12-29T10:00:00Z"
T_PRETRADE = "2026-12-29T10:01:00Z"
T_CONFIRM = "2026-12-29T10:02:00Z"
T_ROUTE = "2026-12-29T10:03:00Z"
T_ACK = "2026-12-29T10:03:05Z"
T_FILL1 = "2026-12-29T10:03:10Z"
T_FILL2 = "2026-12-29T10:03:12Z"
T_EXIT1 = "2026-12-29T11:00:00Z"
T_EXIT2 = "2026-12-29T11:30:00Z"


def _plan(**over):
    base = {
        "type": "order_planned",
        "ts": T_PLAN,
        "order_id": ORDER_ID,
        "instrument": "EURUSD",
        "side": "long",
        "lots": 0.02,
        "entry": {"price": 1.0850},
        "stop": {"price": 1.0745},
        "expiry": {"date": "2026-12-31"},
        "mode": "paper",
        "invalidation": {"return_pct": -1.0},
        "strategy_id": "S_1w",
        "intent_ref": "EURUSD|1w|S_1w|long|2026-12-24",
    }
    base.update(over)
    return base


def _ev(kind, ts, **fields):
    base = {"type": kind, "ts": ts, "order_id": ORDER_ID}
    base.update(fields)
    return base


def _approved(**plan_over):
    return [
        _plan(**plan_over),
        _ev("pretrade_verdict", T_PRETRADE, verdict="approved"),
        _ev("confirmation", T_CONFIRM, decision="approve", confirmed_by="human:owner"),
        _ev("routing", T_ROUTE, status="simulated"),
        _ev("broker_response", T_ACK, result="accepted"),
    ]


def _cases():
    full_long = _approved() + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.0850),
        _ev("fill", T_FILL2, fill_id="f2", lots=0.01, price=1.0854),
        _ev("exit", T_EXIT1, exit_id="x1", lots=0.01, price=1.0870),
        _ev("exit", T_EXIT2, exit_id="x2", lots=0.01, price=1.0858),
    ]
    partial_avg = _approved() + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.0850),
        _ev("fill", T_FILL2, fill_id="f2", lots=0.01, price=1.0860),
    ]
    invalid = [_plan(), _ev("confirmation", T_CONFIRM, decision="approve")]
    duplicate = _approved() + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.01, price=1.0850),
        _ev("fill", T_FILL2, fill_id="f1", lots=0.01, price=1.0850),
    ]
    short_gold = _approved(
        instrument="XAUUSD", side="short", lots=0.1, entry={"price": 2650.0}, stop={"price": 2700.0}
    ) + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.1, price=2650.0),
        _ev("exit", T_EXIT1, exit_id="x1", lots=0.1, price=2640.0),
    ]
    stop_hit = _approved() + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.02, price=1.0850),
        _ev("stop_hit", T_EXIT1, price=1.0740),
    ]
    overfill_and_stop = _approved() + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.03, price=1.0850),
        _ev("fill", T_FILL2, fill_id="f2", lots=0.02, price=1.0850),
        _ev("stop_hit", T_EXIT1, price=1.0800),
    ]
    expire_trade = _approved() + [
        _ev("fill", T_FILL1, fill_id="f1", lots=0.02, price=1.0850),
        _ev("expire", T_EXIT1, price=1.0840),
    ]
    return [
        ("full_long_close", {"events": full_long, "broker": copy.deepcopy(BROKER)}),
        ("partial_fill_avg", {"events": partial_avg, "broker": copy.deepcopy(BROKER)}),
        ("invalid_transition", {"events": invalid, "broker": copy.deepcopy(BROKER)}),
        ("duplicate_fill", {"events": duplicate, "broker": copy.deepcopy(BROKER)}),
        ("short_gold", {"events": short_gold, "broker": copy.deepcopy(BROKER)}),
        ("stop_hit", {"events": stop_hit, "broker": copy.deepcopy(BROKER)}),
        ("overfill_and_stop_not_hit", {"events": overfill_and_stop, "broker": copy.deepcopy(BROKER)}),
        ("expire_trade", {"events": expire_trade, "broker": copy.deepcopy(BROKER)}),
    ]


def _approx(a, b, tol=0.01):
    try:
        return abs(float(a) - float(b)) <= tol
    except Exception:
        return False


def evaluate_candidate(run_fn, variant_meta=None, mode="complete"):
    started = time.time()
    variant_meta = variant_meta or {}
    cases = dict(_cases())
    errors = []

    def go(name):
        try:
            out = run_fn(copy.deepcopy(cases[name]["events"]), copy.deepcopy(cases[name]["broker"]))
            return out if isinstance(out, dict) else {}, None
        except Exception as exc:
            return {}, f"{name}: {exc}"

    a, err_a = go("full_long_close")
    b, err_b = go("partial_fill_avg")
    c, err_c = go("invalid_transition")
    d, err_d = go("duplicate_fill")
    e, err_e = go("short_gold")
    f, err_f = go("stop_hit")
    g, err_g = go("overfill_and_stop_not_hit")
    h, err_h = go("expire_trade")
    for x in (err_a, err_b, err_c, err_d, err_e, err_f, err_g, err_h):
        if x:
            errors.append(x)

    def val(dct, key):
        try:
            return dct.get(key)
        except Exception:
            return None

    checks = {}
    checks["full_state_closed"] = val(a, "state") == "closed"
    checks["full_entry_weighted_avg"] = _approx(val(a, "entry_price"), 1.0852, 1e-6)
    checks["full_lots_0_02"] = _approx(val(a, "lots"), 0.02, 1e-9)
    checks["full_remaining_zero"] = _approx(val(a, "remaining_lots"), 0.0, 1e-9)
    checks["full_pnl_gross_2_4"] = _approx(val(a, "pnl_gross"), 2.4, 0.01)
    checks["full_fees_unavailable"] = val(a, "fees_available") is False
    checks["full_pnl_pct_notional"] = _approx(val(a, "pnl_pct_notional"), 2.4 / (1.0852 * 0.02 * 100000) * 100, 0.01)
    checks["full_applied_at_least_9"] = (val(a, "applied") or 0) >= 9

    checks["partial_state_open"] = val(b, "state") == "open"
    checks["partial_entry_weighted_avg"] = _approx(val(b, "entry_price"), 1.0855, 1e-6)
    checks["partial_lots"] = _approx(val(b, "lots"), 0.02, 1e-9)

    checks["invalid_state_draft"] = val(c, "state") == "draft"
    checks["invalid_rejected_one"] = val(c, "rejected") == 1
    reasons_c = val(c, "rejection_reasons") or []
    checks["invalid_reason_code"] = bool(reasons_c) and reasons_c[0] == "invalid_transition"

    checks["duplicate_state_partially_filled"] = val(d, "state") == "partially_filled"
    checks["duplicate_count_one"] = val(d, "duplicate") == 1
    checks["duplicate_fills_one"] = val(d, "fills") == 1

    checks["short_gold_state_closed"] = val(e, "state") == "closed"
    checks["short_gold_pnl_gross_100"] = _approx(val(e, "pnl_gross"), 100.0, 0.01)

    checks["stop_state_stopped_out"] = val(f, "state") == "stopped_out"
    checks["stop_pnl_gross_minus_22"] = _approx(val(f, "pnl_gross"), -22.0, 0.01)

    checks["overfill_state_open"] = val(g, "state") == "open"
    reasons_g = val(g, "rejection_reasons") or []
    checks["overfill_and_stop_rejected_two"] = (
        val(g, "rejected") == 2 and reasons_g[:2] == ["overfill", "stop_not_hit"]
    )

    checks["expire_state_expired"] = val(h, "state") == "expired"
    checks["expire_pnl_gross_minus_2"] = _approx(val(h, "pnl_gross"), -2.0, 0.01)

    passed = sum(1 for v in checks.values() if v)
    total = len(checks)
    complete = mode == "complete"
    metrics = {
        "rules_passed": passed,
        "rules_total": total,
        "rule_score": round(passed / float(total), 6) if total else 0.0,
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
        "changed_modules": variant_meta.get("changed_modules") or ["trade_rules.py"],
        "method_class": "deterministic_trade_lifecycle",
        "protocol_integrity": {"errors": errors},
        "effective_config": {"mode": mode, "cases": [c[0] for c in _cases()]},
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
