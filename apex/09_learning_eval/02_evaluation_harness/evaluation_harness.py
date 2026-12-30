"""Evaluation harness — EvalSuite: deterministic scoring over real APEX records.

Contract: apex/09_learning_eval/02_evaluation_harness/CONTEXT.md

Pure Python, deterministic. Layer 09 has no gate authority: this harness
measures and reports, it never changes live behaviour. Three rules never bend:

    deterministic scoring   every authoritative eval is plain arithmetic over
                            records on disk; same inputs -> same run record
    advisory judge only     an LLM judge record carries advisory: true and can
                            never flip a pass/fail or the overall verdict
    honest unavailable      missing ground truth / data yields status
                            "unavailable" (overall "incomplete"), never an
                            invented score or a silent pass

Eval kinds:
    accuracy               calibration skill vs random walk, calibration error
                           (06.09 walk-forward realised outcomes)
    explanation_fidelity   every number in a decision brief's explanation and
                           counter-evidence must trace to the brief's evidence
    reliability            gate consistency (decision brief, 07.10 gate),
                           validation-verdict consistency (07.02), tool traces
    performance            latency / cost per decision (audit ledger)
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

from records import EVAL_JUDGE, EVAL_RUN, EVAL_SUITE, stamp, validate

EVAL_KINDS = ("accuracy", "explanation_fidelity", "reliability", "performance")
STATUSES = ("pass", "fail", "unavailable")
OVERALLS = ("pass", "fail", "incomplete")

OPS = {
    "gt": lambda value, threshold: value > threshold,
    "gte": lambda value, threshold: value >= threshold,
    "lt": lambda value, threshold: value < threshold,
    "lte": lambda value, threshold: value <= threshold,
    "eq": lambda value, threshold: value == threshold,
}

CALIBRATION_DIR = "06_forecasting/09_calibration/forecast"
BRIEF_DIR = "agents/records/decision_brief"
DECISION_DIR = "07_strategy/10_decision_gate/decision"
VALIDATION_DIR = "07_strategy/02_research_protocol/validation"
AUDIT_DIR = "08_risk_execution/10_audit/audit"
FILLS_DIR = "08_risk_execution/05_fill_tracking/fills"
TRADES_DIR = "08_risk_execution/06_trade_lifecycle/trades"
TRACES_DIR = "agents/traces"

SUITE_ID = "apex_eval_v1"
SUITE_NAME = "APEX EvalSuite — calibration, explanation fidelity, reliability, performance"
SUITE_VERSION = 1

DEFAULT_MIN_EFFECTIVE_N = 30
DEFAULT_SKILL_THRESHOLD = 0.0
DEFAULT_CALIBRATION_ERROR_THRESHOLD = 0.10
DEFAULT_GROUNDING_THRESHOLD = 1.0
DEFAULT_LATENCY_THRESHOLD_MS = 5000.0
DEFAULT_MIN_CLOSED_TRADES = 20

DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
HORIZON_RE = re.compile(r"\b(?:1w|1m|3m|12m)\b")
NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class EvalSpec:
    instruments: tuple = ("EURUSD", "XAUUSD")
    horizons: tuple = ("1w", "1m", "3m")
    min_effective_n: int = DEFAULT_MIN_EFFECTIVE_N
    skill_threshold: float = DEFAULT_SKILL_THRESHOLD
    calibration_error_threshold: float = DEFAULT_CALIBRATION_ERROR_THRESHOLD
    grounding_threshold: float = DEFAULT_GROUNDING_THRESHOLD
    latency_threshold_ms: float = DEFAULT_LATENCY_THRESHOLD_MS
    min_closed_trades: int = DEFAULT_MIN_CLOSED_TRADES

    def to_dict(self):
        return {
            "instruments": list(self.instruments),
            "horizons": list(self.horizons),
            "min_effective_n": self.min_effective_n,
            "skill_threshold": self.skill_threshold,
            "calibration_error_threshold": self.calibration_error_threshold,
            "grounding_threshold": self.grounding_threshold,
            "latency_threshold_ms": self.latency_threshold_ms,
            "min_closed_trades": self.min_closed_trades,
        }


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest16(payload):
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:16]


def eval_run_id(suite_id, suite_version, as_of):
    return "eval-" + digest16({"suite_id": suite_id, "version": suite_version, "as_of": str(as_of)})


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def compare(value, op, threshold):
    if op not in OPS:
        raise ValueError(f"unknown comparison op {op!r}; allowed: {sorted(OPS)}")
    return bool(OPS[op](value, threshold))


def dotted(record, path):
    current = record
    for part in str(path).split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_dated_record(folder, as_of):
    """Newest record named <yyyy-mm-dd>.json with stem <= as_of — no look-ahead."""
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = []
    for path in folder.glob("*.json"):
        if path.stem <= str(as_of):
            dated.append((path.stem, path))
    if not dated:
        return None, None
    dated.sort(key=lambda item: item[0])
    stem, path = dated[-1]
    return stem, read_json(path)


def numbers_in(text):
    """Numeric tokens in prose after stripping dates and horizon labels (1w/1m/3m)."""
    if not isinstance(text, str):
        return []
    cleaned = DATE_RE.sub(" ", text)
    cleaned = HORIZON_RE.sub(" ", cleaned)
    out = []
    for token in NUMBER_RE.findall(cleaned):
        try:
            out.append(float(token))
        except ValueError:
            continue
    return out


def flatten_numbers(value, acc=None):
    acc = [] if acc is None else acc
    if isinstance(value, bool):
        return acc
    if isinstance(value, (int, float)):
        acc.append(float(value))
    elif isinstance(value, dict):
        for item in value.values():
            flatten_numbers(item, acc)
    elif isinstance(value, (list, tuple)):
        for item in value:
            flatten_numbers(item, acc)
    return acc


def _matches_number(number, pool, tolerance=1e-6):
    for candidate in pool:
        if abs(number - candidate) <= tolerance * max(1.0, abs(candidate)):
            return True
    return False


def grounding_pool(brief):
    """All deterministic numbers a brief's prose is allowed to cite."""
    gate = brief.get("gate") if isinstance(brief.get("gate"), dict) else {}
    evidence = brief.get("evidence") if isinstance(brief.get("evidence"), dict) else {}
    review = brief.get("review") if isinstance(brief.get("review"), dict) else {}
    pool = []
    flatten_numbers(gate, pool)
    flatten_numbers(evidence, pool)
    breaches = gate.get("breaches") if isinstance(gate.get("breaches"), list) else []
    blockers = review.get("blockers") if isinstance(review.get("blockers"), list) else []
    counter = review.get("counter_evidence") if isinstance(review.get("counter_evidence"), list) else []
    pool.extend([float(len(breaches)), float(len(blockers)), float(len(counter))])
    horizons = evidence.get("horizons") if isinstance(evidence.get("horizons"), dict) else {}
    decisions = [h.get("decision") for h in horizons.values() if isinstance(h, dict)]
    for label in ("trade_allowed", "no_trade"):
        pool.append(float(sum(1 for decision in decisions if decision == label)))
    return pool


# ---------------------------------------------------------------- case builders


def _accuracy_case(instrument, horizon, spec, metric, metric_label, op, value, reason_basis):
    return {
        "case_id": f"accuracy_{metric_label}_{instrument}_{horizon}",
        "eval_kind": "accuracy",
        "check": "calibration_metric",
        "instrument": instrument,
        "horizon": horizon,
        "inputs": {"calibration": f"{CALIBRATION_DIR}/{instrument}/<date>.json"},
        "metric": metric,
        "threshold": {"op": op, "value": value},
        "min_effective_n": spec.min_effective_n,
        "ground_truth_basis": reason_basis,
        "advisory": False,
    }


def build_suite(spec=None, as_of=None):
    """Canonical EvalSuite definition; cases sorted by case_id."""
    spec = spec or EvalSpec()
    cases = []
    for instrument in spec.instruments:
        for horizon in spec.horizons:
            cases.append(
                _accuracy_case(
                    instrument,
                    horizon,
                    spec,
                    metric="calibration.brier.skill_vs_random_walk",
                    metric_label="calibration_skill",
                    op="gt",
                    value=spec.skill_threshold,
                    reason_basis="06.09 walk-forward realised outcomes through data_through; score = 1 - Brier_model / Brier_random_walk",
                )
            )
            cases.append(
                _accuracy_case(
                    instrument,
                    horizon,
                    spec,
                    metric="calibration.calibration_error",
                    metric_label="calibration_error",
                    op="lte",
                    value=spec.calibration_error_threshold,
                    reason_basis="06.09 walk-forward coverage error = max |realized - nominal| across 50/80 bands",
                )
            )
        cases.append(
            {
                "case_id": f"explanation_fidelity_{instrument}",
                "eval_kind": "explanation_fidelity",
                "check": "explanation_fidelity",
                "instrument": instrument,
                "inputs": {"brief": f"{BRIEF_DIR}/{instrument}/<date>.json"},
                "metric": "grounded_checks_share",
                "threshold": {"op": "gte", "value": spec.grounding_threshold},
                "ground_truth_basis": "decision brief evidence block; every cited number must resolve to a record value",
                "rubric": {
                    "rubric_version": "explanation_fidelity.v1",
                    "criteria": ["numbers_grounded", "source_field_resolves", "decision_stated"],
                    "judge_role": "advisory_only",
                },
                "advisory": False,
            }
        )
        cases.append(
            {
                "case_id": f"reliability_decision_gate_{instrument}",
                "eval_kind": "reliability",
                "check": "reliability_decision_gate",
                "instrument": instrument,
                "inputs": {"decision": f"{DECISION_DIR}/{instrument}/<date>.json"},
                "metric": "consistent_checks_share",
                "threshold": {"op": "gte", "value": 1.0},
                "ground_truth_basis": "07.10 decision record internal invariants (no_trade => no intents, reasons present)",
                "advisory": False,
            }
        )
        cases.append(
            {
                "case_id": f"reliability_gate_consistency_{instrument}",
                "eval_kind": "reliability",
                "check": "reliability_brief",
                "instrument": instrument,
                "inputs": {"brief": f"{BRIEF_DIR}/{instrument}/<date>.json"},
                "metric": "consistent_checks_share",
                "threshold": {"op": "gte", "value": 1.0},
                "ground_truth_basis": "decision brief gate block vs decision/review/intent consistency",
                "advisory": False,
            }
        )
    cases.append(
        {
            "case_id": "reliability_validation_verdicts",
            "eval_kind": "reliability",
            "check": "reliability_validation",
            "inputs": {"validation": f"{VALIDATION_DIR}/<hypothesis_id>/<date>.json"},
            "metric": "consistent_records_share",
            "threshold": {"op": "gte", "value": 1.0},
            "ground_truth_basis": "07.02 verdict rule vs its own checks block (validated/thin/rejected/unavailable)",
            "advisory": False,
        }
    )
    cases.append(
        {
            "case_id": "reliability_tool_traces",
            "eval_kind": "reliability",
            "check": "reliability_traces",
            "inputs": {"traces": f"{TRACES_DIR}/<date>.jsonl"},
            "metric": "expected_tool_call_recall",
            "threshold": {"op": "gte", "value": 1.0},
            "ground_truth_basis": "agent run traces with expected_tools ground truth",
            "advisory": False,
        }
    )
    cases.append(
        {
            "case_id": "performance_latency_cost",
            "eval_kind": "performance",
            "check": "performance_latency_cost",
            "inputs": {"audit": f"{AUDIT_DIR}/<yyyy-mm>.jsonl"},
            "metric": "median_latency_ms",
            "threshold": {"op": "lte", "value": spec.latency_threshold_ms},
            "ground_truth_basis": "audit ledger events carrying payload.latency_ms / payload.cost_usd",
            "advisory": False,
        }
    )
    cases.append(
        {
            "case_id": "outcome_track_record",
            "eval_kind": "accuracy",
            "check": "outcome_track_record",
            "inputs": {"fills": f"{FILLS_DIR}/<date>.jsonl", "trades": f"{TRADES_DIR}/<trade_id>.json"},
            "metric": "mean_net_pnl_per_trade",
            "threshold": {"op": "gt", "value": 0.0},
            "min_closed_trades": spec.min_closed_trades,
            "ground_truth_basis": "closed Layer 08 trade records with realised net pnl (as_of bound)",
            "advisory": False,
        }
    )
    cases.sort(key=lambda case: case["case_id"])
    suite = {
        "suite_id": SUITE_ID,
        "name": SUITE_NAME,
        "version": SUITE_VERSION,
        "cases": cases,
        "spec": spec.to_dict(),
        "limits": {
            "no_gate_authority": "Layer 09 measures only; nothing here gates, routes, resizes or promotes",
            "judge": "LLM judge is advisory only; deterministic checks are authoritative",
            "unavailable": "missing data / ground truth -> status unavailable, overall incomplete; no invented score",
            "point_in_time": "dated inputs are selected with stem <= as_of; no wall clock is read",
        },
    }
    if as_of is not None:
        suite["created_as_of"] = str(as_of)
    return suite


def validate_suite(suite):
    """Fail-closed suite validation; raises ValueError naming the problem."""
    if not isinstance(suite, dict):
        raise ValueError("suite must be a JSON object")
    missing = [key for key in ("suite_id", "name", "version", "cases") if key not in suite]
    if missing:
        raise ValueError(f"suite missing required keys: {missing}")
    cases = suite["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("suite cases must be a non-empty list")
    seen = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("each case must be an object")
        for key in ("case_id", "eval_kind", "check"):
            if not case.get(key):
                raise ValueError(f"case missing {key}: {case.get('case_id')!r}")
        if case["case_id"] in seen:
            raise ValueError(f"duplicate case_id: {case['case_id']}")
        seen.add(case["case_id"])
        if case["eval_kind"] not in EVAL_KINDS:
            raise ValueError(f"case {case['case_id']}: unknown eval_kind {case['eval_kind']!r}")
        if case["check"] not in CHECKS:
            raise ValueError(f"case {case['case_id']}: unknown check {case['check']!r}")
        if "advisory" in case and not isinstance(case["advisory"], bool):
            raise ValueError(f"case {case['case_id']}: advisory must be a boolean")
        threshold = case.get("threshold")
        if threshold is not None:
            if not isinstance(threshold, dict) or threshold.get("op") not in OPS or not is_number(threshold.get("value")):
                raise ValueError(f"case {case['case_id']}: threshold must be {{op in {sorted(OPS)}, value: number}}")
    return suite


# ------------------------------------------------------------------- evaluators


def _result(case, status, score=None, passed=None, reason=None, **extra):
    result = {
        "case_id": case["case_id"],
        "eval_kind": case["eval_kind"],
        "status": status,
        "score": score,
        "threshold": case.get("threshold"),
        "passed": passed,
        "advisory": bool(case.get("advisory", False)),
        "reason": reason,
    }
    result.update(extra)
    return result


def unavailable(case, reason, **extra):
    return _result(case, "unavailable", None, None, reason, **extra)


def _verdict_from_score(case, score, reason_prefix, **extra):
    threshold = case.get("threshold") or {}
    passed = compare(score, threshold.get("op", "gte"), threshold.get("value", 1.0))
    reason = f"{reason_prefix}_{'met' if passed else 'not_met'}"
    return _result(case, "pass" if passed else "fail", score, passed, reason, **extra)


def eval_calibration_metric(case, root, as_of):
    instrument = case.get("instrument")
    horizon = case.get("horizon")
    stem, record = latest_dated_record(Path(root) / CALIBRATION_DIR / instrument, as_of)
    if record is None:
        return unavailable(case, "calibration_record_missing")
    if not record.get("available", False):
        return unavailable(case, "calibration_unavailable")
    horizon_data = (record.get("horizons") or {}).get(horizon) or {}
    calibration = horizon_data.get("calibration") or {}
    if not calibration.get("available", False):
        return unavailable(case, "outcomes_unavailable")
    value = dotted(horizon_data, case.get("metric"))
    if not is_number(value):
        return unavailable(case, "metric_missing")
    effective_n = calibration.get("effective_n")
    sample = {
        "n": calibration.get("n"),
        "effective_n": effective_n,
        "period": calibration.get("period"),
        "data_through": record.get("data_through"),
    }
    minimum = case.get("min_effective_n", DEFAULT_MIN_EFFECTIVE_N)
    if is_number(effective_n) and effective_n < minimum:
        return unavailable(
            case,
            "insufficient_sample",
            observed={"metric": round(float(value), 6), "effective_n": effective_n, "min_effective_n": minimum},
            sample=sample,
        )
    return _verdict_from_score(
        case,
        round(float(value), 6),
        "calibration_threshold",
        sample=sample,
        input_record=str(Path(CALIBRATION_DIR) / instrument / f"{stem}.json"),
    )


def eval_explanation_fidelity(case, root, as_of):
    instrument = case.get("instrument")
    stem, brief = latest_dated_record(Path(root) / BRIEF_DIR / instrument, as_of)
    if brief is None:
        return unavailable(case, "decision_brief_missing")
    if not brief.get("available", False):
        return unavailable(case, "brief_unavailable")
    review = brief.get("review") if isinstance(brief.get("review"), dict) else {}
    explanation = review.get("explanation")
    if not isinstance(explanation, str) or not explanation.strip():
        return unavailable(case, "explanation_missing")
    pool = grounding_pool(brief)
    checks = []
    decision = brief.get("decision")
    checks.append({"name": "decision_stated", "ok": isinstance(decision, str) and decision in explanation})
    for number in numbers_in(explanation):
        checks.append({"name": "explanation_number_grounded", "ok": _matches_number(number, pool), "detail": number})
    evidence = brief.get("evidence") if isinstance(brief.get("evidence"), dict) else {}
    for index, item in enumerate(review.get("counter_evidence") or []):
        if not isinstance(item, dict):
            checks.append({"name": "counter_evidence_item", "ok": False, "detail": index})
            continue
        source_field = item.get("source_field")
        resolved = dotted(evidence, source_field) if isinstance(source_field, str) else None
        checks.append({"name": "source_field_resolves", "ok": resolved is not None, "detail": source_field})
        statement_numbers = numbers_in(item.get("statement"))
        if not statement_numbers:
            checks.append({"name": "counter_statement_numbers_present", "ok": False, "detail": index})
        for number in statement_numbers:
            checks.append({"name": "counter_number_grounded", "ok": _matches_number(number, pool), "detail": number})
        if resolved is not None and statement_numbers:
            resolved_values = flatten_numbers(resolved)
            checks.append(
                {
                    "name": "source_value_cited",
                    "ok": any(_matches_number(number, resolved_values) for number in statement_numbers),
                    "detail": source_field,
                }
            )
    total = len(checks)
    grounded = sum(1 for check in checks if check["ok"])
    score = round(grounded / total, 6) if total else None
    if score is None:
        return unavailable(case, "no_checks_possible")
    failed = [check for check in checks if not check["ok"]]
    threshold = case.get("threshold") or {"op": "gte", "value": DEFAULT_GROUNDING_THRESHOLD}
    passed = compare(score, threshold["op"], threshold["value"])
    return _result(
        case,
        "pass" if passed else "fail",
        score,
        passed,
        "explanation_grounded" if passed else "explanation_ungrounded",
        checks_checked=total,
        checks_failed=len(failed),
        failed_checks=failed[:10],
        input_record=str(Path(BRIEF_DIR) / instrument / f"{stem}.json"),
    )


def _share_result(case, checks, reason_prefix, **extra):
    total = len(checks)
    passed_count = sum(1 for name, ok in checks if ok)
    score = round(passed_count / total, 6) if total else None
    if score is None:
        return unavailable(case, "no_checks_possible")
    failed = [name for name, ok in checks if not ok]
    threshold = case.get("threshold") or {"op": "gte", "value": 1.0}
    passed = compare(score, threshold["op"], threshold["value"])
    return _result(
        case,
        "pass" if passed else "fail",
        score,
        passed,
        f"{reason_prefix}_{'consistent' if passed else 'inconsistent'}",
        checks_checked=total,
        checks_failed=len(failed),
        failed_checks=failed,
        **extra,
    )


def eval_reliability_brief(case, root, as_of):
    instrument = case.get("instrument")
    stem, brief = latest_dated_record(Path(root) / BRIEF_DIR / instrument, as_of)
    if brief is None:
        return unavailable(case, "decision_brief_missing")
    if not brief.get("available", False):
        return unavailable(case, "brief_unavailable")
    gate = brief.get("gate") if isinstance(brief.get("gate"), dict) else {}
    review = brief.get("review") if isinstance(brief.get("review"), dict) else {}
    intent = brief.get("intent") if isinstance(brief.get("intent"), dict) else {}
    decision = brief.get("decision")
    breaches = gate.get("breaches") if isinstance(gate.get("breaches"), list) else []
    breach_names = sorted(
        f"{item.get('scope')}.{item.get('rule')}" for item in breaches if isinstance(item, dict)
    )
    blockers = review.get("blockers") if isinstance(review.get("blockers"), list) else []
    checks = [
        ("gate_block_present", all(key in gate for key in ("gate", "approved", "decision", "breaches"))),
        ("decision_matches_gate", gate.get("decision") == decision),
        ("review_gate_decision_matches", review.get("gate_decision") == decision),
        (
            "approval_consistent",
            (gate.get("approved") is True and decision == "trade")
            or (gate.get("approved") is False and decision == "no_trade"),
        ),
        ("blockers_match_breaches", sorted(blockers) == breach_names),
        ("review_blockers_present_when_no_trade", decision != "no_trade" or bool(blockers)),
        (
            "no_trade_reason_matches_blockers",
            decision != "no_trade" or review.get("no_trade_reason") == ", ".join(blockers),
        ),
        ("intents_empty_on_no_trade", decision != "no_trade" or (intent.get("intents") or []) == []),
    ]
    return _share_result(
        case,
        checks,
        "gate_consistency",
        input_record=str(Path(BRIEF_DIR) / instrument / f"{stem}.json"),
        decision=decision,
    )


def eval_reliability_decision_gate(case, root, as_of):
    instrument = case.get("instrument")
    stem, record = latest_dated_record(Path(root) / DECISION_DIR / instrument, as_of)
    if record is None:
        return unavailable(case, "decision_record_missing")
    if not record.get("available", False):
        return unavailable(case, "decision_unavailable")
    decision = record.get("decision")
    intents = record.get("intents")
    reasons = record.get("reasons") if isinstance(record.get("reasons"), list) else []
    horizons = record.get("horizons") if isinstance(record.get("horizons"), dict) else {}
    horizon_values = [value for value in horizons.values() if isinstance(value, dict)]
    checks = [
        ("decision_valid", decision in ("trade", "no_trade")),
        ("intents_list", isinstance(intents, list)),
        ("no_intents_when_no_trade", decision != "no_trade" or intents == []),
        ("reasons_present_when_no_trade", decision != "no_trade" or bool(reasons)),
        ("reasons_have_codes", all(isinstance(reason, dict) and reason.get("code") for reason in reasons)),
        ("intents_have_refs", all(isinstance(item, dict) for item in (intents or []))),
        (
            "horizons_action_valid",
            all(horizon.get("action") in ("propose", "no_trade") for horizon in horizon_values)
            if horizon_values
            else True,
        ),
        (
            "horizons_no_trade_consistent",
            decision != "no_trade"
            or not any(horizon.get("action") == "propose" for horizon in horizon_values),
        ),
    ]
    return _share_result(
        case,
        checks,
        "decision_gate_consistency",
        input_record=str(Path(DECISION_DIR) / instrument / f"{stem}.json"),
        decision=decision,
    )


def validation_verdict_consistent(record):
    """07.02 verdict rule vs the record's own checks block."""
    if not isinstance(record, dict):
        return False
    verdict = record.get("verdict")
    available = record.get("available")
    checks = record.get("checks") if isinstance(record.get("checks"), dict) else {}
    if verdict == "unavailable":
        return available is False
    if available is not True:
        return False
    if verdict == "validated":
        return bool(checks) and all(value is True for value in checks.values())
    if verdict == "thin":
        return checks.get("sample") is False
    if verdict == "rejected":
        return checks.get("sample") is True and any(value is False for value in checks.values())
    return False


def eval_reliability_validation(case, root, as_of):
    base = Path(root) / VALIDATION_DIR
    if not base.exists():
        return unavailable(case, "validation_records_missing")
    records = []
    for path in sorted(base.glob("*/*.json")):
        if path.stem > str(as_of):
            continue
        record = read_json(path)
        if record is None:
            continue
        records.append((path, record))
    if not records:
        return unavailable(case, "no_validation_records")
    inconsistent = []
    verdicts = {}
    for path, record in records:
        verdict = record.get("verdict")
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
        if not validation_verdict_consistent(record):
            inconsistent.append(str(path.relative_to(root)).replace("\\", "/"))
    total = len(records)
    consistent = total - len(inconsistent)
    score = round(consistent / total, 6)
    threshold = case.get("threshold") or {"op": "gte", "value": 1.0}
    passed = compare(score, threshold["op"], threshold["value"])
    return _result(
        case,
        "pass" if passed else "fail",
        score,
        passed,
        "validation_verdicts_consistent" if passed else "validation_verdicts_inconsistent",
        records=total,
        verdicts=verdicts,
        inconsistent=inconsistent[:10],
    )


def eval_reliability_traces(case, root, as_of):
    folder = Path(root) / TRACES_DIR
    files = sorted(folder.glob("*.jsonl")) if folder.exists() else []
    files = [path for path in files if path.stem <= str(as_of)]
    if not files:
        return unavailable(case, "trace_unavailable")
    expected_total = 0
    matched = 0
    lines_with_ground_truth = 0
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return unavailable(case, "trace_unreadable")
        for raw in text.splitlines():
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                return unavailable(case, "trace_unreadable")
            if not isinstance(row, dict):
                continue
            expected = row.get("expected_tools")
            called = row.get("tools_called")
            if not isinstance(expected, list) or not isinstance(called, list):
                continue
            lines_with_ground_truth += 1
            expected_total += len(expected)
            matched += sum(1 for tool in expected if tool in called)
    if lines_with_ground_truth == 0 or expected_total == 0:
        return unavailable(case, "expected_tools_ground_truth_missing", trace_files=len(files))
    score = round(matched / expected_total, 6)
    return _verdict_from_score(
        case,
        score,
        "tool_call_recall_threshold",
        trace_files=len(files),
        expected_calls=expected_total,
        matched_calls=matched,
    )


def eval_performance_latency_cost(case, root, as_of):
    audit_dir = Path(root) / AUDIT_DIR
    events = []
    if audit_dir.exists():
        for path in sorted(audit_dir.glob("*.jsonl")):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            for raw in text.splitlines():
                if not raw.strip():
                    continue
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                if str(event.get("ts", ""))[:10] <= str(as_of):
                    events.append(event)
    latencies = []
    costs = []
    for event in events:
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if is_number(payload.get("latency_ms")):
            latencies.append(float(payload["latency_ms"]))
        if is_number(payload.get("cost_usd")):
            costs.append(float(payload["cost_usd"]))
    if not latencies:
        return unavailable(case, "latency_cost_unavailable", events_scanned=len(events))
    score = round(float(statistics.median(latencies)), 6)
    return _verdict_from_score(
        case,
        score,
        "latency_threshold",
        events_scanned=len(events),
        latencies=len(latencies),
        mean_cost_usd=round(sum(costs) / len(costs), 6) if costs else None,
    )


def eval_outcome_track_record(case, root, as_of):
    fills_dir = Path(root) / FILLS_DIR
    trades_dir = Path(root) / TRADES_DIR
    fill_files = (
        [path for path in sorted(fills_dir.glob("*.jsonl")) if path.stem <= str(as_of)]
        if fills_dir.exists()
        else []
    )
    trade_files = sorted(trades_dir.glob("*.json")) if trades_dir.exists() else []
    fills = 0
    for path in fill_files:
        try:
            fills += sum(1 for raw in path.read_text(encoding="utf-8").splitlines() if raw.strip())
        except OSError:
            continue
    closed_pnl = []
    for path in trade_files:
        record = read_json(path)
        if not isinstance(record, dict):
            continue
        closed_at = record.get("closed_at")
        if not closed_at or str(closed_at)[:10] > str(as_of):
            continue
        if is_number(record.get("pnl")):
            closed_pnl.append(float(record["pnl"]))
    if not fill_files and not trade_files:
        return unavailable(case, "no_fills", fills=0, trade_records=0)
    if not closed_pnl:
        return unavailable(case, "no_track_record", fills=fills, trade_records=len(trade_files))
    minimum = case.get("min_closed_trades", DEFAULT_MIN_CLOSED_TRADES)
    if len(closed_pnl) < minimum:
        return unavailable(
            case,
            "insufficient_history",
            closed_trades=len(closed_pnl),
            min_closed_trades=minimum,
            fills=fills,
        )
    score = round(sum(closed_pnl) / len(closed_pnl), 6)
    return _verdict_from_score(
        case,
        score,
        "mean_net_pnl_threshold",
        closed_trades=len(closed_pnl),
        fills=fills,
    )


def eval_metric(case, root, as_of):
    """Generic task-metric case: read one record, score a dotted metric."""
    relative = case.get("input")
    if not relative:
        return unavailable(case, "input_missing")
    record = read_json(Path(root) / relative)
    if record is None:
        return unavailable(case, "input_missing")
    value = dotted(record, case.get("metric"))
    if not is_number(value):
        return unavailable(case, "metric_missing")
    min_n_path = case.get("min_n_path")
    if min_n_path:
        count = dotted(record, min_n_path)
        minimum = case.get("min_n", 1)
        if not is_number(count) or count < minimum:
            return unavailable(case, "insufficient_sample", observed={"metric": round(float(value), 6), "n": count, "min_n": minimum})
    return _verdict_from_score(case, round(float(value), 6), "metric_threshold", input_record=str(relative))


CHECKS = {
    "calibration_metric": eval_calibration_metric,
    "explanation_fidelity": eval_explanation_fidelity,
    "reliability_brief": eval_reliability_brief,
    "reliability_decision_gate": eval_reliability_decision_gate,
    "reliability_validation": eval_reliability_validation,
    "reliability_traces": eval_reliability_traces,
    "performance_latency_cost": eval_performance_latency_cost,
    "outcome_track_record": eval_outcome_track_record,
    "metric": eval_metric,
}


# ------------------------------------------------------------------------ judge


def normalize_judge(record):
    """Stamp an advisory judge record; advisory: false is refused (judge is never a gate)."""
    if not isinstance(record, dict):
        raise ValueError("judge record must be an object")
    required = ("case_id", "model_id", "rubric_version", "scores")
    missing = [key for key in required if key not in record]
    if missing:
        raise ValueError(f"judge record missing keys: {missing}")
    if record.get("advisory") is not True:
        raise ValueError("judge advisory must be true — an advisory judge can never be a gate")
    if not isinstance(record.get("scores"), dict):
        raise ValueError("judge scores must be an object")
    payload = {key: value for key, value in record.items() if key not in ("schema", "schema_version", "advisory")}
    payload["advisory"] = True
    stamped = stamp(payload, EVAL_JUDGE)
    validate(stamped)
    return stamped


# ------------------------------------------------------------------------- run


def aggregate(results):
    counts = {"pass": 0, "fail": 0, "unavailable": 0}
    for result in results:
        status = result.get("status")
        counts[status] = counts.get(status, 0) + 1
    if not results:
        overall = "incomplete"
    elif counts["fail"] > 0:
        overall = "fail"
    elif counts["unavailable"] > 0:
        overall = "incomplete"
    else:
        overall = "pass"
    return counts, overall


def run_case(case, root, as_of):
    evaluator = CHECKS.get(case.get("check"))
    if evaluator is None:
        raise ValueError(f"unknown check {case.get('check')!r}")
    return evaluator(case, root, as_of)


def run_suite(suite, root, as_of, judges=None):
    """Run every case in deterministic order; a case error marks the run incomplete."""
    validate_suite(suite)
    judge_records = {}
    for record in judges or []:
        stamped = normalize_judge(record)
        judge_records[stamped["case_id"]] = stamped
    case_ids = {case["case_id"] for case in suite["cases"]}
    orphans = sorted(case_id for case_id in judge_records if case_id not in case_ids)
    if orphans:
        raise ValueError(f"judge record for unknown case(s): {orphans}")
    results = []
    for case in sorted(suite["cases"], key=lambda item: item["case_id"]):
        try:
            result = run_case(case, root, as_of)
        except Exception as exc:  # a broken case is visible as unavailable, never skipped
            result = unavailable(case, "case_error", error=f"{type(exc).__name__}: {exc}")
        judge = judge_records.get(case["case_id"])
        if judge is not None:
            result["judge"] = {
                "status": "recorded",
                "advisory": True,
                "model_id": judge["model_id"],
                "rubric_version": judge["rubric_version"],
                "scores": judge["scores"],
            }
        results.append(result)
    counts, overall = aggregate(results)
    payload = {
        "run_id": eval_run_id(suite["suite_id"], suite["version"], as_of),
        "suite_id": suite["suite_id"],
        "suite_version": suite["version"],
        "suite_digest": digest16(suite["cases"]),
        "as_of": str(as_of),
        "results": results,
        "counts": counts,
        "overall": overall,
        "judge_mode": "advisory_only",
        "limits": {
            "no_gate_authority": "Layer 09 evals report only; they never gate or change live behaviour",
            "judge_advisory": "any judge block is advisory and cannot change status, score, passed or overall",
            "unavailable": "unavailable means missing ground truth or data; no score is invented",
        },
    }
    record = stamp(payload, EVAL_RUN)
    validate(record)
    return record


# ----------------------------------------------------------------------- writes


def write_json(path, record):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return target


def write_suite(suite, out_dir):
    validate_suite(suite)
    if "schema" not in suite:
        suite = stamp(suite, EVAL_SUITE)
    validate(suite)
    return write_json(Path(out_dir) / "suites" / f"{suite['suite_id']}.json", suite)


def write_run(run, out_dir, as_of):
    validate(run)
    return write_json(Path(out_dir) / "evals" / f"{as_of}.json", run)


def write_judge(judge, out_dir, as_of):
    return write_json(Path(out_dir) / "evals" / f"{as_of}" / "judge" / f"{judge['case_id']}.json", judge)
