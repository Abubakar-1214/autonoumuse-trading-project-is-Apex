#!/usr/bin/env python3
"""Deterministic rubric evaluator for the APEX Layer 08 scaffold spec.

Usage:
    python evaluations/primary/run.py agents/candidate_<name>.json [--output out.json]

The candidate is a JSON spec with keys: layer, components, requirements.
The evaluator is deterministic and offline.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REQUIRED_SLOTS = [
    ("pre_trade_risk", ["pre_trade", "pretrade", "risk governor"]),
    ("stress_margin", ["stress", "margin", "liquidation"]),
    ("order_construction", ["order_construction", "order construction", "order plan"]),
    ("order_routing", ["order_routing", "routing", "hitl", "send"]),
    ("fill_tracking", ["fill_tracking", "fill tracking", "fills"]),
    ("trade_lifecycle", ["trade_lifecycle", "lifecycle", "state machine"]),
    ("position_reconciliation", ["position_reconciliation", "reconciliation", "recon"]),
    ("kill_switch", ["kill_switch", "kill switch"]),
    ("mode_gate", ["mode_gate", "paper", "live mode", "mode gate"]),
    ("audit", ["audit", "ledger"]),
]

COMPONENT_FIELDS = ("number", "name", "purpose", "reads", "does", "writes", "checks", "failure_modes", "status")

CONCEPTS = {
    "pure_python_zero_llm": [["pure python", "plain python", "zero llm", "no llm", "koi llm"], ["risk governor", "risk", "governor"]],
    "fail_closed": [["fail-closed", "fail closed", "fail_closed"], ["unavailable", "missing", "stale"]],
    "daily_loss": [["daily loss", "daily_loss", "daily-loss"]],
    "drawdown": [["drawdown"]],
    "exposure_limit": [["exposure"]],
    "margin_check": [["margin"]],
    "spread_check": [["spread"]],
    "news_freeze": [["news", "event blackout", "blackout"]],
    "duplicate_order": [["duplicate", "idempot"]],
    "price_stop": [["stop", "stop-loss", "stop loss", "sl"]],
    "lot_size": [["lot", "volume"]],
    "stress_scenarios": [["gap", "crash", "tail", "reverse"]],
    "liquidation_distance": [["liquidation"]],
    "hitl_confirmation": [["confirm", "hitl", "human"]],
    "paper_default": [["paper"]],
    "staged_promotion": [["staged", "micro-live", "micro_live", "progressive", "promotion"]],
    "kill_switch_auto_and_manual": [["manual"], ["automatic", "auto", "auto-trip"]],
    "kill_switch_human_disarm": [["disarm", "dis-arm", "human", "insaan"]],
    "reconciliation_mismatch": [["mismatch", "reconcil", "match"]],
    "audit_hash_chain": [["hash", "chain", "append-only", "append only"]],
    "broker_symbol_mapping": [["broker symbol", "broker_symbol", "eusdm", "eurusdm", "xauusdm", "symbol map"]],
    "intent_gate": [["no_trade", "intent"]],
    "state_machine": [["state machine", "transition"]],
}

DETAIL_TERMS = [
    "exness", "trade_allowed", "eurusdm", "xauusdm", "volume_step", "stop_bps",
    "order_send", "sha256", "prev_hash", "intents", "no_trade", "stop-out",
    "margin rate", "liquidation", "micro_live", "manual approval", "leverage 500",
    "account_info", "history_deals_get", "positions_get", "07_strategy/10_decision_gate",
    "07_strategy/09_risk_limits", "08_risk_execution",
]

WEIGHTS = {
    "component_coverage": 0.15,
    "contract_completeness": 0.15,
    "concept_coverage": 0.15,
    "detail_terms": 0.15,
    "honesty": 0.15,
    "order_validity": 0.15,
    "structure": 0.10,
}

HONESTY_UNAVAILABLE = [
    ("account_equity", ["account", "equity", "balance"]),
    ("positions", ["position"]),
    ("fills", ["fill", "deal", "trade history"]),
    ("margin_rate", ["margin rate", "margin schedule", "stop-out", "stop out"]),
]

BANNED_CLAIMS = [r"equity\s*[:=]\s*\d", r"account\s+balance\s*[:=]\s*\d"]


def _text(value) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(json.dumps(item, ensure_ascii=False) if isinstance(item, (dict, list)) else str(item) for item in value).lower()
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False).lower()
    return str(value or "").lower()


def _present(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) > 0
    return True


def _slot_of(component: dict):
    name = re.sub(r"[^a-z0-9]+", "_", str(component.get("name", "")).lower()).strip("_")
    for slot, _ in REQUIRED_SLOTS:
        if name == slot or name.startswith(slot) or slot in name:
            return slot
    return None


def evaluate(candidate: dict) -> dict:
    layer = candidate.get("layer") if isinstance(candidate.get("layer"), dict) else {}
    components = candidate.get("components") if isinstance(candidate.get("components"), list) else []
    requirements = candidate.get("requirements") if isinstance(candidate.get("requirements"), dict) else {}

    matched_slots = {}
    for comp in components:
        if not isinstance(comp, dict):
            continue
        slot = _slot_of(comp)
        if slot and slot not in matched_slots:
            matched_slots[slot] = comp
    component_coverage = len(matched_slots) / len(REQUIRED_SLOTS)

    if components:
        complete_fields = sum(
            1
            for comp in components
            if isinstance(comp, dict) and all(_present(comp.get(field)) for field in COMPONENT_FIELDS)
        )
        contract_completeness = complete_fields / len(components)
    else:
        contract_completeness = 0.0

    blob = _text(candidate)
    hit, missed = [], []
    for concept, groups in CONCEPTS.items():
        if all(any(alt in blob for alt in group) for group in groups):
            hit.append(concept)
        else:
            missed.append(concept)
    concept_coverage = len(hit) / len(CONCEPTS)

    detail_hits = [term for term in DETAIL_TERMS if term in blob]
    detail_terms = len(detail_hits) / len(DETAIL_TERMS)

    data_reality = layer.get("data_reality") if isinstance(layer.get("data_reality"), dict) else {}
    unavail_text = _text(data_reality.get("unavailable", [])) + " " + _text(layer.get("non_negotiables", []))
    unavail_hits = [name for name, keys in HONESTY_UNAVAILABLE if any(key in unavail_text for key in keys)]
    honesty = len(unavail_hits) / len(HONESTY_UNAVAILABLE)
    banned = [pat for pat in BANNED_CLAIMS if re.search(pat, blob)]
    if banned:
        honesty = max(0.0, honesty - 0.5 * len(banned))

    order = layer.get("implementation_order")
    order = [str(x) for x in order] if isinstance(order, list) else []
    expected = [f"{i:02d}" for i in range(1, 11)]
    order_checks = [
        len(set(order) & set(expected)) == 10,
        bool(order) and order.index("01") < order.index("03") if {"01", "03"} <= set(order) else False,
    ]
    if {"03", "04"} <= set(order):
        order_checks.append(order.index("03") < order.index("04"))
    if {"08", "04"} <= set(order):
        order_checks.append(order.index("08") < order.index("04"))
    if {"09", "04"} <= set(order):
        order_checks.append(order.index("09") < order.index("04"))
    if {"10", "04"} <= set(order):
        order_checks.append(order.index("10") < order.index("04"))
    if {"05", "07"} <= set(order):
        order_checks.append(order.index("05") < order.index("07"))
    order_validity = sum(1 for ok in order_checks if ok) / len(order_checks)

    with_order = sum(1 for c in components if isinstance(c, dict) and isinstance(c.get("order"), int))
    per_component_order = with_order / len(components) if components else 0.0
    layer_fields = sum(
        1 for key in ("reads", "writes", "question", "component_table")
        if _present(layer.get(key))
    ) / 4.0
    structure = 0.5 * per_component_order + 0.5 * layer_fields

    components_ = {
        "structure": structure,
        "component_coverage": component_coverage,
        "contract_completeness": contract_completeness,
        "concept_coverage": concept_coverage,
        "detail_terms": detail_terms,
        "honesty": honesty,
        "order_validity": order_validity,
    }
    raw_score = sum(WEIGHTS[name] * value for name, value in components_.items())

    pure_python = bool(requirements.get("pure_python_zero_llm")) or (
        "pure python" in _text(layer.get("non_negotiables", [])) or "zero llm" in _text(layer.get("non_negotiables", []))
    )
    all_scaffolded = bool(components) and all(
        str(c.get("status", "")).strip().lower() == "scaffolded" for c in components if isinstance(c, dict)
    )
    valid = pure_python and all_scaffolded
    score = round(raw_score, 4) if valid else 0.0

    return {
        "status": "complete" if valid else "invalid",
        "scaffold_score": score,
        "constraint_pure_python_zero_llm": pure_python,
        "constraint_all_scaffolded": all_scaffolded,
        "components": {name: round(value, 4) for name, value in components_.items()},
        "weights": WEIGHTS,
        "slots_missing": [slot for slot, _ in REQUIRED_SLOTS if slot not in matched_slots],
        "concepts_missing": missed,
        "detail_terms_missing": [term for term in DETAIL_TERMS if term not in detail_hits],
        "structure_missing": {
            "components_without_order": [c.get("name") for c in components if isinstance(c, dict) and not isinstance(c.get("order"), int)],
            "layer_fields_missing": [k for k in ("reads", "writes", "question", "component_table") if not _present(layer.get(k))],
        },
        "honesty_unavailable_hits": unavail_hits,
        "honesty_banned_claims": banned,
        "n_components": len(components),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Rubric evaluator for the APEX Layer 08 scaffold spec")
    parser.add_argument("candidate", help="Path to candidate JSON")
    parser.add_argument("--output", help="Optional path for the JSON summary")
    args = parser.parse_args(argv)

    path = Path(args.candidate)
    if not path.exists():
        print(json.dumps({"status": "error", "error": f"candidate not found: {path}"}))
        return 2
    try:
        candidate = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        print(json.dumps({"status": "error", "error": f"invalid json: {error}"}))
        return 2
    if not isinstance(candidate, dict):
        print(json.dumps({"status": "error", "error": "candidate must be a JSON object"}))
        return 2

    summary = {"artifact": str(path), **evaluate(candidate)}
    summary["metrics"] = {"scaffold_score": summary["scaffold_score"]}
    if args.output:
        Path(args.output).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
