"""Research question queue and active learning (09.10).

Contract: apex/09_learning_eval/10_research_question_queue/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. The queue answers one
question: "what should we investigate next, and why first?" It turns real
upstream records into prioritised questions with evidence refs:

    thin / unavailable validation verdicts   -> validation_thin / validation_unavailable
    blocked hypotheses (07.01)               -> blocked_hypothesis
    forecast skill <= 0 (06.09)              -> calibration_gap
    abstention / uncertainty rules (06.10)   -> uncertainty
    drift / decay / mistakes / knowledge gap -> only when those records exist
    explicit --questions feed                -> manual

Rules that never bend:

    deterministic id     question_id = q-<sha256(source|source_ref|instrument|
                         horizon|normalized question)[:16]>; same question + same
                         source -> same id -> duplicate, never a second record
    deterministic score  pure formula over stored components and spec weights;
                         no LLM, no wall clock, same input -> same rank
    immutable questions  an existing question file is never edited; answers and
                         drops are separate resolution records
    honest missing       no source -> no question; absent data stays a data-gap
                         question, never an invented number
    no look-ahead        every source is filtered to as_of <= --date
    no gate authority    the queue asks; it never pre-registers a hypothesis,
                         never writes a verdict, never changes live behaviour
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path

from records import (
    RESEARCH_QUESTION,
    RESEARCH_QUEUE,
    RESEARCH_RESOLUTION,
    stamp,
    validate,
)

QUESTION_SOURCES = (
    "validation_thin",
    "validation_unavailable",
    "blocked_hypothesis",
    "calibration_gap",
    "uncertainty",
    "drift",
    "decay",
    "mistake",
    "knowledge_gap",
    "manual",
)

QUESTION_STATUSES = ("open", "queued", "testing", "answered", "dropped")
OPEN_STATUSES = ("open", "queued", "testing")
RESOLUTION_KINDS = ("answered", "dropped")

# Low effort to act on = high cost_ease. Fixed per source, never data-fitted.
SOURCE_COST_EASE = {
    "validation_thin": 0.7,
    "validation_unavailable": 0.2,
    "blocked_hypothesis": 0.1,
    "calibration_gap": 0.8,
    "uncertainty": 0.8,
    "drift": 0.5,
    "decay": 0.5,
    "mistake": 0.5,
    "knowledge_gap": 0.9,
    "manual": 0.5,
}

# Skill gap that saturates evidence_gap for calibration questions: the 06.10
# policy's max_calibration_error / min_skill_vs_random_walk scale (0.1).
SKILL_GAP_SCALE = 0.1

DEFAULT_WEIGHTS = {
    "evidence_gap": 0.40,
    "data_ready": 0.25,
    "cost_ease": 0.15,
    "novelty": 0.20,
}
DEFAULT_DUPLICATE_PENALTY = 0.10
DEFAULT_RECENT_DAYS = 30
DEFAULT_TOP_N = 10

VERDICT_ANSWERS = ("validated", "rejected")

NON_ACTIONABLE_DECAY_STATUSES = (
    "no_strategies",
    "stable",
    "insufficient_history",
    "no_history",
    "unavailable",
    "retired",
)

LIMITS = {
    "no_question_invented": "questions come only from real upstream records or an explicit --questions feed; an absent source contributes zero questions",
    "deterministic_priority": "score is a pure function of stored components and spec weights; no LLM, no wall clock, same input -> same rank",
    "immutable_questions": "an existing question file is never edited; answers and drops are separate resolution records under questions/resolutions/",
    "answer_requires_link": "a question is answered only by a resolution record carrying the answered_by ref (experiment / validation / calibration / abstention); no silent status change",
    "dropped_retained": "dropped questions keep their record and reason (selection-bias control)",
    "no_look_ahead": "every source is filtered to as_of <= the queue date; future-dated records are ignored",
    "no_gate_authority": "the queue asks questions only; it never pre-registers a hypothesis, writes a validation verdict, or changes a strategy, limit or live behaviour",
    "expected_value_advisory": "expected_value is advisory and null unless supplied by a manual feed; it never enters the deterministic score",
}


class QueueError(RuntimeError):
    """Raised when a question cannot be trusted or would break immutability."""


@dataclass(frozen=True)
class QueueSpec:
    weights: dict = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    duplicate_penalty: float = DEFAULT_DUPLICATE_PENALTY
    recent_tested_days: int = DEFAULT_RECENT_DAYS
    top_n: int = DEFAULT_TOP_N
    dir_questions: str = "questions"
    dir_queue: str = "queue"

    def to_dict(self):
        return {
            "formula": "score = w_evidence_gap*evidence_gap + w_data_ready*data_ready + w_cost_ease*cost_ease + w_novelty*novelty - duplicate_penalty",
            "weights": dict(self.weights),
            "duplicate_penalty": self.duplicate_penalty,
            "recent_tested_days": self.recent_tested_days,
            "top_n": self.top_n,
            "skill_gap_scale": SKILL_GAP_SCALE,
            "cost_ease": dict(SOURCE_COST_EASE),
            "sources": list(QUESTION_SOURCES),
            "statuses": list(QUESTION_STATUSES),
            "resolution_kinds": list(RESOLUTION_KINDS),
            "schemas": [RESEARCH_QUESTION, RESEARCH_QUEUE, RESEARCH_RESOLUTION],
        }


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def clamp01(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:  # NaN
        return 0.0
    return round(min(1.0, max(0.0, number)), 4)


def parse_day(text):
    if text is None:
        return None
    if isinstance(text, _date):
        return text
    raw = str(text).strip()
    if not raw:
        return None
    for length in (10, 7):
        piece = raw[:length]
        try:
            if length == 10:
                return _date.fromisoformat(piece)
            return _date.fromisoformat(piece + "-01")
        except ValueError:
            continue
    return None


def days_apart(later, earlier):
    a, b = parse_day(later), parse_day(earlier)
    if a is None or b is None:
        return None
    return (a - b).days


def relative_ref(root, path):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    except OSError:
        return []
    return rows


def latest_dated(folder, day):
    folder = Path(folder)
    if not folder.exists() or not folder.is_dir():
        return None, None
    dated = [(path.stem, path) for path in sorted(folder.glob("*.json")) if path.stem <= day]
    if not dated:
        return None, None
    return dated[-1]


def fmt_value(value):
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def normalize_question(text):
    return " ".join(str(text).lower().split()).rstrip("?.! ")


def make_question_id(source, source_ref, instrument, horizon, question):
    payload = "|".join(
        [
            str(source),
            str(source_ref or ""),
            str(instrument or ""),
            str(horizon or ""),
            normalize_question(question),
        ]
    )
    return "q-" + sha256_hex(payload)[:16]


def normalize_data_required(items):
    out = []
    for item in items or []:
        if isinstance(item, str):
            out.append({"name": item, "available": False, "detail": None})
        elif isinstance(item, dict):
            out.append(
                {
                    "name": str(item.get("name") or "unknown"),
                    "available": bool(item.get("available")),
                    "detail": item.get("detail"),
                }
            )
    return out


def data_ready_ratio(items):
    if not items:
        return 1.0
    return sum(1 for item in items if item.get("available")) / len(items)


# ------------------------------------------------------------------ build one


def build_question(
    *,
    source,
    question,
    source_ref,
    created_as_of,
    instrument=None,
    horizon=None,
    data_required=None,
    evidence_gap=0.5,
    links=None,
    reason=None,
    expected_value=None,
    previously_tested=False,
    recent_experiment=False,
    spec=None,
):
    if source not in QUESTION_SOURCES:
        raise QueueError(f"unknown question source {source!r}")
    text = " ".join(str(question or "").split())
    if not text:
        raise QueueError("question text is empty")
    spec = spec or QueueSpec()
    items = normalize_data_required(data_required)
    components = {
        "evidence_gap": clamp01(evidence_gap),
        "data_ready": round(data_ready_ratio(items), 4),
        "cost_ease": round(SOURCE_COST_EASE.get(source, 0.5), 4),
        "novelty": 0.0 if previously_tested else 1.0,
    }
    raw = sum(spec.weights.get(key, 0.0) * components[key] for key in spec.weights if key in components)
    if recent_experiment:
        raw -= spec.duplicate_penalty
    payload = {
        "question_id": make_question_id(source, source_ref, instrument, horizon, text),
        "question": text,
        "source": source,
        "source_ref": source_ref,
        "instrument": instrument,
        "horizon": horizon,
        "priority": {
            "score": round(raw, 4),
            "components": components,
            "weights": dict(spec.weights),
            "duplicate_penalty": spec.duplicate_penalty if recent_experiment else 0.0,
            "recent_experiment": bool(recent_experiment),
        },
        "data_required": items,
        "expected_value": expected_value,
        "status": "open",
        "answered_by": None,
        "links": dict(links or {}),
        "reason": reason,
        "created_as_of": created_as_of,
        "limits": dict(LIMITS),
    }
    return validate(stamp(payload, RESEARCH_QUESTION))


def _tested_flags(experiment_row, day, spec):
    if not experiment_row:
        return False, False
    created = experiment_row.get("created_as_of")
    recent = False
    if created:
        delta = days_apart(day, created)
        recent = delta is not None and 0 <= delta <= spec.recent_tested_days
    return True, recent


def _hypothesis_data_items(hypothesis):
    if not isinstance(hypothesis, dict):
        return []
    return normalize_data_required(hypothesis.get("data_required") or [])


# ------------------------------------------------------------- per-source build


def build_thin_question(record, path, root, hypothesis, experiment_row, day, spec):
    hid = record.get("hypothesis_id") or Path(path).parent.name
    instrument = record.get("instrument")
    horizon = record.get("horizon")
    metrics = record.get("metrics") if isinstance(record.get("metrics"), dict) else {}
    n = metrics.get("n")
    effective_n = metrics.get("effective_n")
    packet = record.get("spec") if isinstance(record.get("spec"), dict) else {}
    min_effective = packet.get("min_effective_n")
    rule = _rule_of(record, hypothesis)
    maybe_min = min_effective if isinstance(min_effective, (int, float)) else 10.0
    if isinstance(effective_n, (int, float)):
        gap = (maybe_min - float(effective_n)) / maybe_min
    else:
        gap = 0.5
    text = (
        f"{hid} ({instrument} {horizon}): sample is thin — effective_n {fmt_value(effective_n)} is below the "
        f"{fmt_value(maybe_min)} minimum (n={fmt_value(n)}). Would more history or a wider signal window lift "
        f"the independent-observation count enough to test the claim (rule '{rule or 'unknown'}')?"
    )
    data = _hypothesis_data_items(hypothesis)
    if not data:
        data = [{"name": "daily_bars", "available": bool(instrument), "detail": f"{instrument} daily bars"}]
    tested, recent = _tested_flags(experiment_row, day, spec)
    links = {
        "hypothesis_id": hid,
        "validation": relative_ref(root, path),
        "hypothesis": (relative_ref(root, path) if hypothesis is None else _hypothesis_rel(root, hid)),
    }
    if experiment_row:
        links["experiment"] = experiment_row.get("experiment_id")
    return build_question(
        source="validation_thin",
        question=text,
        source_ref=relative_ref(root, path),
        created_as_of=record.get("as_of") or Path(path).stem,
        instrument=instrument,
        horizon=horizon,
        data_required=data,
        evidence_gap=gap,
        links=links,
        reason=record.get("reason"),
        previously_tested=tested,
        recent_experiment=recent,
        spec=spec,
    )


def build_unavailable_question(record, path, root, hypothesis, experiment_row, day, spec):
    hid = record.get("hypothesis_id") or Path(path).parent.name
    instrument = record.get("instrument")
    horizon = record.get("horizon")
    reason_text = record.get("reason") or "data unavailable"
    rule = _rule_of(record, hypothesis)
    text = (
        f"{hid} ({instrument} {horizon}): validation is unavailable — {reason_text}. "
        f"What executable rule or approved data input would make this claim testable?"
    )
    missing = [item for item in _hypothesis_data_items(hypothesis) if not item.get("available")]
    if not missing:
        missing = [
            {
                "name": f"executable_rule:{rule or 'unknown'}",
                "available": False,
                "detail": reason_text,
            }
        ]
    tested, recent = _tested_flags(experiment_row, day, spec)
    links = {
        "hypothesis_id": hid,
        "validation": relative_ref(root, path),
        "hypothesis": _hypothesis_rel(root, hid),
    }
    if experiment_row:
        links["experiment"] = experiment_row.get("experiment_id")
    return build_question(
        source="validation_unavailable",
        question=text,
        source_ref=relative_ref(root, path),
        created_as_of=record.get("as_of") or Path(path).stem,
        instrument=instrument,
        horizon=horizon,
        data_required=missing,
        evidence_gap=1.0,
        links=links,
        reason=reason_text,
        previously_tested=tested,
        recent_experiment=recent,
        spec=spec,
    )


def build_blocked_question(hypothesis, path, root, experiment_row, day, spec):
    hid = hypothesis.get("id") or Path(path).stem
    instrument = hypothesis.get("instrument")
    horizon = hypothesis.get("horizon")
    missing = [item for item in _hypothesis_data_items(hypothesis) if not item.get("available")]
    if not missing:
        missing = [
            {
                "name": "missing_input",
                "available": False,
                "detail": hypothesis.get("status_reason") or "blocked in hypothesis registry",
            }
        ]
    names = ", ".join(item["name"] for item in missing) or "unknown input"
    text = (
        f"{hid} ({instrument} {horizon}) is blocked: which approved source would supply the missing "
        f"input ({names}) so the hypothesis can be tested?"
    )
    status_reason = hypothesis.get("status_reason")
    if isinstance(status_reason, dict):
        status_reason = status_reason.get("detail") or status_reason.get("reason") or canonical_json(status_reason)
    tested, recent = _tested_flags(experiment_row, day, spec)
    links = {"hypothesis_id": hid, "hypothesis": relative_ref(root, path)}
    if experiment_row:
        links["experiment"] = experiment_row.get("experiment_id")
    return build_question(
        source="blocked_hypothesis",
        question=text,
        source_ref=relative_ref(root, path),
        created_as_of=hypothesis.get("created_as_of") or day,
        instrument=instrument,
        horizon=horizon,
        data_required=missing,
        evidence_gap=1.0,
        links=links,
        reason=status_reason,
        previously_tested=tested,
        recent_experiment=recent,
        spec=spec,
    )


def calibration_skill(calibration):
    if not isinstance(calibration, dict):
        return None
    brier = calibration.get("brier")
    if isinstance(brier, dict) and isinstance(brier.get("skill_vs_random_walk"), (int, float)):
        return brier.get("skill_vs_random_walk")
    if isinstance(calibration.get("skill_vs_random_walk"), (int, float)):
        return calibration.get("skill_vs_random_walk")
    return None


def build_calibration_question(pair, horizon, calibration, record, path, root, day, spec):
    skill = calibration_skill(calibration)
    effective_n = calibration.get("effective_n")
    n = calibration.get("n")
    error = calibration.get("calibration_error")
    gap = (float(-skill) / SKILL_GAP_SCALE) if isinstance(skill, (int, float)) else 0.5
    text = (
        f"{pair} {horizon}: forecast skill vs random walk is {fmt_value(skill)} (brier) at "
        f"effective_n {fmt_value(effective_n)}. Which feature or conditioning would give the {horizon} "
        f"forecast genuine edge?"
    )
    links = {"calibration": relative_ref(root, path)}
    reason = (
        f"skill_vs_random_walk={fmt_value(skill)}; effective_n={fmt_value(effective_n)}; "
        f"calibration_error={fmt_value(error)}"
    )
    return build_question(
        source="calibration_gap",
        question=text,
        source_ref=relative_ref(root, path),
        created_as_of=record.get("as_of") or Path(path).stem,
        instrument=pair,
        horizon=horizon,
        data_required=[
            {"name": "forecast_outcomes", "available": True, "detail": f"n={fmt_value(n)}, effective_n={fmt_value(effective_n)}"}
        ],
        evidence_gap=gap,
        links=links,
        reason=reason,
        previously_tested=False,
        recent_experiment=False,
        spec=spec,
    )


def build_uncertainty_question(pair, record, path, root, spec):
    decision = record.get("decision")
    reasons = [item for item in (record.get("decision_reasons") or []) if isinstance(item, dict)]
    rules = [str(item.get("rule")) for item in reasons if item.get("rule")]
    detail = "; ".join(
        f"{item.get('rule')}={fmt_value(item.get('value'))} vs {fmt_value(item.get('threshold'))}" for item in reasons
    )
    text = (
        f"{pair} stays at '{decision}': which binding uncertainty component ({', '.join(rules) or 'unspecified'}) "
        f"is most likely to clear first, and what would move it under threshold?"
    )
    return build_question(
        source="uncertainty",
        question=text,
        source_ref=relative_ref(root, path),
        created_as_of=record.get("as_of") or Path(path).stem,
        instrument=pair,
        horizon=None,
        data_required=[
            {"name": "model_uncertainty_evidence", "available": True, "detail": f"{len(rules)} rule(s) binding"}
        ],
        evidence_gap=clamp01(len(rules) / 3.0),
        links={"abstention": relative_ref(root, path)},
        reason=detail or None,
        previously_tested=False,
        recent_experiment=False,
        spec=spec,
    )


def build_drift_question(alert, path, root, day, spec):
    detector = alert.get("detector") or alert.get("kind") or "unknown"
    instrument = alert.get("instrument") or alert.get("pair")
    identifier = alert.get("alert_id") or alert.get("id") or sha256_hex(canonical_json(alert))[:8]
    severity = str(alert.get("severity") or "").lower()
    gap = {"high": 1.0, "medium": 0.7, "low": 0.4}.get(severity, 0.5)
    detail = alert.get("detail") or alert.get("summary") or ""
    text = (
        f"Drift alert {identifier} ({detector}) on {instrument or 'all instruments'}: "
        f"is the shift real or noise{(' — ' + str(detail)) if detail else ''}?"
    )
    return build_question(
        source="drift",
        question=text,
        source_ref=f"{relative_ref(root, path)}#{identifier}",
        created_as_of=alert.get("as_of") or alert.get("date") or Path(path).stem,
        instrument=instrument,
        horizon=alert.get("horizon"),
        data_required=[{"name": "drift_evidence", "available": True, "detail": f"severity={severity or 'unknown'}"}],
        evidence_gap=gap,
        links={"drift_alert": relative_ref(root, path)},
        reason=str(detail) if detail else None,
        spec=spec,
    )


def build_decay_question(signal, path, root, day, spec):
    instrument = signal.get("instrument") or signal.get("pair")
    identifier = signal.get("signal_id") or signal.get("id") or sha256_hex(canonical_json(signal))[:8]
    detail = signal.get("detail") or signal.get("reason") or ""
    text = (
        f"Decay signal {identifier} on {instrument or 'strategy'}: does rolling skill sit below baseline"
        f"{(' — ' + str(detail)) if detail else ''} and what should be re-tested first?"
    )
    return build_question(
        source="decay",
        question=text,
        source_ref=f"{relative_ref(root, path)}#{identifier}",
        created_as_of=signal.get("as_of") or signal.get("date") or Path(path).stem,
        instrument=instrument,
        horizon=signal.get("horizon"),
        data_required=[{"name": "decay_evidence", "available": True, "detail": "decay report present"}],
        evidence_gap=0.8,
        links={"decay": relative_ref(root, path)},
        reason=str(detail) if detail else None,
        spec=spec,
    )


def build_mistake_question(entry, path, root, day, spec):
    instrument = entry.get("instrument")
    identifier = entry.get("mistake_id") or entry.get("id") or sha256_hex(canonical_json(entry))[:8]
    detail = entry.get("detail") or entry.get("cause") or entry.get("summary") or ""
    text = (
        f"Mistake {identifier}{(' on ' + str(instrument)) if instrument else ''}: "
        f"which process change would prevent recurrence{(', ' + str(detail)) if detail else ''}?"
    )
    return build_question(
        source="mistake",
        question=text,
        source_ref=f"{relative_ref(root, path)}#{identifier}",
        created_as_of=entry.get("as_of") or entry.get("date") or Path(path).stem,
        instrument=instrument,
        horizon=None,
        data_required=[{"name": "mistake_evidence", "available": True, "detail": "mistake ledger entry present"}],
        evidence_gap=0.8,
        links={"mistake": relative_ref(root, path)},
        reason=str(detail) if detail else None,
        spec=spec,
    )


def build_knowledge_gap_question(claim, path, root, day, spec):
    claim_id = claim.get("claim_id") or claim.get("id") or Path(path).stem
    statement = claim.get("statement") or claim.get("claim") or claim.get("text") or ""
    snippet = " ".join(str(statement).split())[:80]
    text = (
        f"Knowledge gap: claim {claim_id}{(' — ' + snippet) if snippet else ''} is ungraded. "
        f"Which evidence would grade it?"
    )
    return build_question(
        source="knowledge_gap",
        question=text,
        source_ref=relative_ref(root, path),
        created_as_of=claim.get("valid_as_of") or claim.get("as_of") or claim.get("created_as_of") or day,
        instrument=claim.get("instrument"),
        horizon=None,
        data_required=[{"name": "grading_evidence", "available": False, "detail": "claim has no evidence grade"}],
        evidence_gap=0.6,
        links={"claim": relative_ref(root, path)},
        reason="ungraded claim",
        spec=spec,
    )


def build_manual_question(item, feed_ref, day, spec):
    if not isinstance(item, dict):
        raise QueueError("manual question must be an object")
    text = item.get("question")
    if not isinstance(text, str) or not text.strip():
        raise QueueError("manual question needs a non-empty 'question' string")
    instrument = item.get("instrument")
    horizon = item.get("horizon")
    data_required = item.get("data_required") or []
    evidence_gap = item.get("evidence_gap", 0.5)
    if isinstance(evidence_gap, bool) or not isinstance(evidence_gap, (int, float)):
        raise QueueError("manual question 'evidence_gap' must be a number in [0, 1]")
    if not 0.0 <= float(evidence_gap) <= 1.0:
        raise QueueError("manual question 'evidence_gap' must be in [0, 1]")
    return build_question(
        source="manual",
        question=text,
        source_ref=item.get("source_ref") or feed_ref,
        created_as_of=item.get("as_of") or day,
        instrument=instrument,
        horizon=horizon,
        data_required=data_required,
        evidence_gap=float(evidence_gap),
        links={"feed": feed_ref},
        reason=item.get("reason"),
        expected_value=item.get("expected_value"),
        spec=spec,
    )


def _rule_of(record, hypothesis):
    inner = record.get("hypothesis")
    if isinstance(inner, dict) and inner.get("rule"):
        return inner.get("rule")
    if isinstance(hypothesis, dict):
        mechanism = hypothesis.get("mechanism")
        if isinstance(mechanism, dict) and mechanism.get("key"):
            return mechanism.get("key")
        if isinstance(mechanism, str):
            return mechanism
    return None


def _hypothesis_rel(root, hid):
    return f"07_strategy/01_hypothesis_registry/registry/{hid}.json"


# --------------------------------------------------------------- state loading


def load_state(root, day):
    root = Path(root)
    state = {
        "validations": {},
        "hypotheses": {},
        "calibration": {},
        "abstention": {},
        "experiments": {},
        "drift": [],
        "decay": [],
        "mistakes": [],
        "claims": [],
        "problems": [],
    }

    validation_dir = root / "07_strategy" / "02_research_protocol" / "validation"
    if validation_dir.exists():
        for hyp_dir in sorted(path for path in validation_dir.iterdir() if path.is_dir()):
            _, path = latest_dated(hyp_dir, day)
            if path is None:
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                state["problems"].append(f"validation record unreadable: {hyp_dir.name}/{path.name}")
                continue
            hid = record.get("hypothesis_id") or hyp_dir.name
            state["validations"][hid] = (record, path)

    registry_dir = root / "07_strategy" / "01_hypothesis_registry" / "registry"
    if registry_dir.exists():
        for path in sorted(registry_dir.glob("*.json")):
            if path.name == "index.json":
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                continue
            created = record.get("created_as_of")
            if created and str(created) > day:
                continue
            hid = record.get("id") or path.stem
            state["hypotheses"][hid] = (record, path)

    calibration_dir = root / "06_forecasting" / "09_calibration" / "forecast"
    if calibration_dir.exists():
        for pair_dir in sorted(path for path in calibration_dir.iterdir() if path.is_dir()):
            _, path = latest_dated(pair_dir, day)
            if path is None:
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                state["problems"].append(f"calibration record unreadable: {pair_dir.name}/{path.name}")
                continue
            horizons = record.get("horizons") if isinstance(record.get("horizons"), dict) else {}
            for horizon, block in horizons.items():
                if not isinstance(block, dict):
                    continue
                calibration = block.get("calibration")
                if not isinstance(calibration, dict) or not calibration.get("available"):
                    continue
                state["calibration"][(pair_dir.name, horizon)] = (calibration, record, path)

    abstention_dir = root / "06_forecasting" / "10_abstention" / "uncertainty"
    if abstention_dir.exists():
        for pair_dir in sorted(path for path in abstention_dir.iterdir() if path.is_dir()):
            _, path = latest_dated(pair_dir, day)
            if path is None:
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                state["problems"].append(f"abstention record unreadable: {pair_dir.name}/{path.name}")
                continue
            state["abstention"][pair_dir.name] = (record, path)

    exp_index = root / "09_learning_eval" / "01_experiment_registry" / "experiments" / "index.json"
    index = read_json(exp_index)
    rows = index.get("experiments") if isinstance(index, dict) else None
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            hid = row.get("hypothesis_id")
            created = row.get("created_as_of")
            if not hid or (created and str(created) > day):
                continue
            current = state["experiments"].get(hid)
            key = (str(row.get("created_as_of") or ""), str(row.get("experiment_id") or ""))
            if current is None or key >= (
                str(current.get("created_as_of") or ""),
                str(current.get("experiment_id") or ""),
            ):
                state["experiments"][hid] = row

    drift_dir = root / "09_learning_eval" / "04_drift_detection" / "alerts"
    if drift_dir.exists():
        for path in sorted(drift_dir.glob("*.jsonl")):
            if path.stem > day:
                continue
            for line in read_jsonl(path):
                stamp_day = line.get("as_of") or line.get("date") or path.stem
                if str(stamp_day) > day:
                    continue
                state["drift"].append((line, path))

    decay_dir = root / "09_learning_eval" / "05_decay_monitor" / "decay"
    if decay_dir.exists():
        for path in sorted(decay_dir.glob("*.json")):
            if path.stem > day:
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                continue
            signals = record.get("signals")
            if not isinstance(signals, list):
                signals = [record] if str(record.get("status") or "").lower() == "decaying" else []
            for signal in signals:
                if not isinstance(signal, dict):
                    continue
                if str(signal.get("status") or signal.get("state") or "").lower() in NON_ACTIONABLE_DECAY_STATUSES:
                    continue
                stamp_day = signal.get("as_of") or signal.get("date") or path.stem
                if str(stamp_day) > day:
                    continue
                state["decay"].append((signal, path))

    mistake_dir = root / "09_learning_eval" / "08_cost_mistake_ledger" / "mistakes"
    if mistake_dir.exists():
        for path in sorted(mistake_dir.glob("*.jsonl")):
            if path.stem > str(day)[:7]:
                continue
            for line in read_jsonl(path):
                stamp_day = line.get("as_of") or line.get("date") or path.stem
                if str(stamp_day)[:10] > day and stamp_day != path.stem:
                    continue
                state["mistakes"].append((line, path))

    claim_dir = root / "09_learning_eval" / "09_knowledge_base" / "claims"
    if claim_dir.exists():
        for path in sorted(claim_dir.glob("*.json")):
            claim = read_json(path)
            if not isinstance(claim, dict):
                continue
            created = claim.get("valid_as_of") or claim.get("as_of") or claim.get("created_as_of")
            if created and str(created) > day:
                continue
            grade = claim.get("evidence_grade")
            if grade is None:
                grade = claim.get("grade")
            if isinstance(grade, dict):
                grade = grade.get("level")
            if grade is None or str(grade).lower() in ("", "none", "ungraded"):
                state["claims"].append((claim, path))

    return state


def questions_from_state(state, day, root, spec):
    root = Path(root)
    spec = spec or QueueSpec()
    questions, skipped = [], []

    for hid in sorted(state["validations"]):
        record, path = state["validations"][hid]
        verdict = record.get("verdict")
        hypothesis = state["hypotheses"].get(hid)
        hypothesis_record = hypothesis[0] if hypothesis else None
        experiment_row = state["experiments"].get(hid)
        if verdict == "thin":
            questions.append(
                build_thin_question(record, path, root, hypothesis_record, experiment_row, day, spec)
            )
        elif verdict == "unavailable":
            if hypothesis_record and hypothesis_record.get("status") == "blocked":
                skipped.append(
                    {
                        "hypothesis_id": hid,
                        "reason": "hypothesis is blocked — covered by blocked_hypothesis question",
                    }
                )
                continue
            questions.append(
                build_unavailable_question(record, path, root, hypothesis_record, experiment_row, day, spec)
            )
        elif verdict in VERDICT_ANSWERS:
            continue

    for hid in sorted(state["hypotheses"]):
        hypothesis, path = state["hypotheses"][hid]
        if hypothesis.get("status") != "blocked":
            continue
        experiment_row = state["experiments"].get(hid)
        questions.append(build_blocked_question(hypothesis, path, root, experiment_row, day, spec))

    for (pair, horizon) in sorted(state["calibration"]):
        calibration, record, path = state["calibration"][(pair, horizon)]
        skill = calibration_skill(calibration)
        if not isinstance(skill, (int, float)) or skill > 0:
            continue
        questions.append(build_calibration_question(pair, horizon, calibration, record, path, root, day, spec))

    for pair in sorted(state["abstention"]):
        record, path = state["abstention"][pair]
        if record.get("decision") != "no_trade":
            continue
        questions.append(build_uncertainty_question(pair, record, path, root, spec))

    for alert, path in state["drift"]:
        questions.append(build_drift_question(alert, path, root, day, spec))
    for signal, path in state["decay"]:
        questions.append(build_decay_question(signal, path, root, day, spec))
    for entry, path in state["mistakes"]:
        questions.append(build_mistake_question(entry, path, root, day, spec))
    for claim, path in state["claims"]:
        questions.append(build_knowledge_gap_question(claim, path, root, day, spec))

    return questions, skipped


# ------------------------------------------------------------- answer / resolve


def build_resolution(question_id, kind, resolved_as_of, ref, reason):
    if kind not in RESOLUTION_KINDS:
        raise QueueError(f"unknown resolution kind {kind!r}")
    if kind == "answered" and not ref:
        raise QueueError("an answered resolution requires the answered_by ref")
    payload = {
        "question_id": question_id,
        "kind": kind,
        "resolved_as_of": resolved_as_of,
        "ref": ref,
        "reason": reason,
    }
    return validate(stamp(payload, RESEARCH_RESOLUTION))


def answer_for_question(question, state, day):
    source = question.get("source")
    links = question.get("links") if isinstance(question.get("links"), dict) else {}
    hid = links.get("hypothesis_id")
    if source in ("validation_thin", "validation_unavailable") and hid:
        entry = state["validations"].get(hid)
        if not entry:
            return None
        record, path = entry
        verdict = record.get("verdict")
        if verdict not in VERDICT_ANSWERS:
            return None
        experiment = state["experiments"].get(hid)
        ref = experiment.get("experiment_id") if experiment else relative_ref(Path(state["root"]), path)
        return build_resolution(
            question["question_id"],
            "answered",
            record.get("as_of") or path.stem,
            ref,
            f"validation verdict is {verdict}",
        )
    if source == "blocked_hypothesis" and hid:
        entry = state["hypotheses"].get(hid)
        if not entry:
            return None
        hypothesis, path = entry
        status = hypothesis.get("status")
        if not status or status == "blocked":
            return None
        return build_resolution(
            question["question_id"],
            "answered",
            hypothesis.get("created_as_of") or day,
            relative_ref(Path(state["root"]), path),
            f"hypothesis status is {status}",
        )
    if source == "calibration_gap":
        pair, horizon = question.get("instrument"), question.get("horizon")
        entry = state["calibration"].get((pair, horizon))
        if not entry:
            return None
        calibration, record, path = entry
        skill = calibration_skill(calibration)
        if not isinstance(skill, (int, float)) or skill <= 0:
            return None
        return build_resolution(
            question["question_id"],
            "answered",
            record.get("as_of") or path.stem,
            relative_ref(Path(state["root"]), path),
            f"skill_vs_random_walk is {fmt_value(skill)}",
        )
    if source == "uncertainty":
        pair = question.get("instrument")
        entry = state["abstention"].get(pair)
        if not entry:
            return None
        record, path = entry
        decision = record.get("decision")
        if not decision or decision == "no_trade":
            return None
        return build_resolution(
            question["question_id"],
            "answered",
            record.get("as_of") or path.stem,
            relative_ref(Path(state["root"]), path),
            f"abstention decision is {decision}",
        )
    return None


def reconcile_answers(questions, state, day, root):
    state = dict(state)
    state["root"] = Path(root)
    resolutions = []
    for question in questions:
        resolution = answer_for_question(question, state, day)
        if resolution is not None:
            resolutions.append(resolution)
    return resolutions


# ----------------------------------------------------------------- queue build


def effective_status(question, resolutions_by_question):
    resolution = resolutions_by_question.get(question["question_id"])
    if resolution:
        if resolution.get("kind") == "answered":
            return "answered", resolution.get("ref")
        return "dropped", None
    return question.get("status") or "open", question.get("answered_by")


def build_queue(questions, resolutions, day, spec=None):
    spec = spec or QueueSpec()
    questions = [item for item in questions if str(item.get("created_as_of") or day) <= day]
    resolutions = [item for item in resolutions if str(item.get("resolved_as_of") or day) <= day]
    resolutions_by_question = {item["question_id"]: item for item in resolutions}
    by_source, by_status = {}, {}
    ranked = []
    for question in questions:
        status, answered_by = effective_status(question, resolutions_by_question)
        by_source[question["source"]] = by_source.get(question["source"], 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
        if status in OPEN_STATUSES:
            priority = question.get("priority") if isinstance(question.get("priority"), dict) else {}
            ranked.append(
                {
                    "question_id": question["question_id"],
                    "question": question["question"],
                    "source": question["source"],
                    "instrument": question.get("instrument"),
                    "horizon": question.get("horizon"),
                    "score": priority.get("score", 0.0),
                    "status": status,
                    "answered_by": answered_by,
                }
            )
    ranked.sort(key=lambda row: (-float(row["score"]), row["question_id"]))
    top = []
    for index, row in enumerate(ranked[: spec.top_n], start=1):
        entry = dict(row)
        entry["rank"] = index
        top.append(entry)
    open_count = len(ranked)
    digest_payload = {
        "as_of": day,
        "open_count": open_count,
        "top": [[row["question_id"], row["score"]] for row in top],
    }
    payload = {
        "as_of": day,
        "status": "queued" if open_count else "empty",
        "total": len(questions),
        "open_count": open_count,
        "by_source": dict(sorted(by_source.items())),
        "by_status": dict(sorted(by_status.items())),
        "top": top,
        "queue_hash": sha256_hex(canonical_json(digest_payload))[:16],
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
    return validate(stamp(payload, RESEARCH_QUEUE))


# ------------------------------------------------------------------- persistence


def load_questions(questions_dir):
    questions_dir = Path(questions_dir)
    if not questions_dir.exists():
        return []
    rows = []
    for path in sorted(questions_dir.glob("*.json")):
        record = read_json(path)
        if isinstance(record, dict) and record.get("schema") == RESEARCH_QUESTION:
            validate(record)
            rows.append(record)
    rows.sort(key=lambda record: record["question_id"])
    return rows


def load_resolutions(questions_dir):
    folder = Path(questions_dir) / "resolutions"
    if not folder.exists():
        return []
    rows = []
    for path in sorted(folder.glob("*.json")):
        record = read_json(path)
        if isinstance(record, dict) and record.get("schema") == RESEARCH_RESOLUTION:
            validate(record)
            rows.append(record)
    rows.sort(key=lambda record: record["question_id"])
    return rows


def check_conflicts(existing, incoming, label):
    problems = []
    by_id = {record["question_id"]: record for record in existing}
    for record in incoming:
        current = by_id.get(record["question_id"])
        if current is None:
            continue
        if canonical_json(current) != canonical_json(record):
            problems.append(f"{label} {record['question_id']} already exists with different content — immutable")
    return problems


def write_immutable(folder, record, name):
    folder = Path(folder)
    path = folder / name
    if path.exists():
        existing = read_json(path)
        if existing is not None and canonical_json(existing) == canonical_json(record):
            return "duplicate"
        raise QueueError(f"{path.name} already exists with different content — immutable")
    folder.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=2))
    return "written"


def write_question(questions_dir, record):
    return write_immutable(questions_dir, record, f"{record['question_id']}.json")


def write_resolution(questions_dir, record):
    return write_immutable(Path(questions_dir) / "resolutions", record, f"{record['question_id']}.json")


def write_queue(queue_dir, record):
    queue_dir = Path(queue_dir)
    queue_dir.mkdir(parents=True, exist_ok=True)
    path = queue_dir / f"{record['as_of']}.json"
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return path
