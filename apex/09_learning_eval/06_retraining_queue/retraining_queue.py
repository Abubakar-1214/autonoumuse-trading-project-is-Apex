"""Retraining queue and continual learning gate (09.06).

Contract: apex/09_learning_eval/06_retraining_queue/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. Answers one question:
"what should be re-fitted or re-validated, and is it allowed to change live
behaviour?" Three records, three rules:

    trigger  -> candidate   drift alert, decay report, explicit research-question
                            request or manual feed becomes a queue entry
    candidate -> shadow     training window + data hash + config + champion ref;
                            candidate and champion metrics compared (delta)
    gate                     promote ONLY when shadow.ok and champion_delta >
                            threshold and a human approval record says approve
                            and the Layer 10 registry record exists; anything
                            missing -> fail-closed (blocked / unavailable)

Rules that never bend:

    deterministic id     candidate_id / trigger_id / promotion_id are sha256 digests
                         of their canonical inputs; same input -> same id
    immutable records    candidates/<id>.json and promotions/<id>.json are create-only;
                         a differing collision is refused, never overwritten
    no silent mutation   live champion is never edited in place; a promotion record
                         names champion_before / champion_after and a rollback ref
    human approval only  llm / agent / auto / system / bot / strategy / model actors
                         can never approve; approval dated after as_of is refused
    honest missing       no trigger -> queue_empty; no champion / eval / training data
                         -> shadow.ok false, delta null, no number invented
    no look-ahead        every source is filtered to as_of <= --date; training window
                         end must be <= as_of; replays/eval runs filtered by as_of
    no gate authority    this component writes proposals and its own gate record; it
                         never edits strategy library, risk limits, mode gate or any
                         live behaviour (Layer 10 / humans own the actual switch)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path

from records import (
    RETRAIN_CANDIDATE,
    RETRAIN_PROMOTION,
    RETRAIN_QUEUE,
    stamp,
    validate,
)

TRIGGER_TYPES = ("drift", "decay", "research", "manual")
CANDIDATE_KINDS = ("strategy", "model")
CANDIDATE_STATUSES = (
    "proposed",
    "shadow_evaluated",
    "awaiting_approval",
    "approved",
    "rejected",
    "blocked",
    "abandoned",
)
PROMOTION_STATUSES = ("promoted", "unavailable", "rejected", "blocked")

NON_HUMAN_ACTORS = (
    "llm",
    "agent",
    "auto",
    "system",
    "bot",
    "strategy",
    "capy",
    "particle",
    "model",
)
_ACTOR_BOUNDARY = (":", "/", "@", "-", "_", ".", " ")

DECAYING_STATUS = "decaying"
DRIFT_TRIGGER_LEVELS = ("alert", "drift")

BARS_FIXTURES = {
    "EURUSD": "tests/fixtures/mt5_eurusd_d1_long.json",
    "XAUUSD": "tests/fixtures/mt5_xauusd_d1.json",
}

LIMITS = {
    "no_trigger_invented": "triggers come only from real drift alerts, decay reports, explicit research-question requests or an explicit --candidate feed; an absent source contributes zero",
    "shadow_computed_first": "candidate and champion metrics are compared before any approval is considered; missing champion, metric or training data leaves shadow.ok false and champion_delta null",
    "human_approval_hard_gate": "promotion requires a separate approval record whose actor is human and whose decision is approve; llm/agent/auto/system/bot/strategy/model actors are rejected",
    "fail_closed_gate": "shadow.ok false, delta <= threshold, missing champion, missing approval, non-human actor or future-dated approval -> no promotion (blocked / rejected)",
    "no_silent_mutation": "live champion is never edited in place; a promotion record carries champion_before, champion_after and a rollback pointer",
    "layer10_boundary": "deployment is Layer 10's job; without a Layer 10 registry record a gate-passing candidate is recorded as promotion status unavailable",
    "no_look_ahead": "every source is filtered to as_of <= the queue date; training window end must be <= as_of; replays and eval runs after as_of are ignored",
    "deterministic_ids": "trigger_id, candidate_id and promotion_id are sha256 digests of canonical inputs; no wall clock and no LLM in the path",
    "immutable_records": "candidates/<id>.json and promotions/<id>.json are create-only; a differing collision is refused, never overwritten",
    "no_gate_authority": "this component writes proposals and its own gate record only; it never edits the strategy library, risk limits, mode gate or live behaviour",
}


class RetrainError(RuntimeError):
    """Raised when a trigger, candidate or approval cannot be trusted."""


@dataclass(frozen=True)
class RetrainingSpec:
    threshold: float = 0.0
    dir_queue: str = "queue"
    dir_candidates: str = "candidates"
    dir_promotions: str = "promotions"
    dir_approvals: str = "approvals"

    def to_dict(self):
        return {
            "formula": "promote = shadow.ok and shadow.champion_delta > threshold and champion exists and approval.approved_by is human and approval.decision == approve and layer10_registry_present",
            "threshold": self.threshold,
            "trigger_types": list(TRIGGER_TYPES),
            "candidate_kinds": list(CANDIDATE_KINDS),
            "candidate_statuses": list(CANDIDATE_STATUSES),
            "promotion_statuses": list(PROMOTION_STATUSES),
            "non_human_actors": list(NON_HUMAN_ACTORS),
            "schemas": [RETRAIN_QUEUE, RETRAIN_CANDIDATE, RETRAIN_PROMOTION],
        }


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def parse_day(text):
    if text is None:
        return None
    if isinstance(text, _date):
        return text
    raw = str(text).strip()
    if not raw:
        return None
    try:
        return _date.fromisoformat(raw[:10])
    except ValueError:
        return None


def parse_day_str(text):
    parsed = parse_day(text)
    return parsed.isoformat() if parsed else None


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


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


def fmt_value(value):
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def is_human_actor(actor):
    if not isinstance(actor, str):
        return False
    text = actor.strip().lower()
    if not text:
        return False
    for word in NON_HUMAN_ACTORS:
        if text == word:
            return False
        if text.startswith(word) and len(text) > len(word) and text[len(word)] in _ACTOR_BOUNDARY:
            return False
    return True


def make_trigger_id(trigger_type, source_ref, instrument, reason):
    payload = "|".join(
        [str(trigger_type), str(source_ref or ""), str(instrument or ""), " ".join(str(reason or "").split())]
    )
    return "trg-" + sha256_hex(payload)[:16]


def make_candidate_id(kind, instrument, horizon, binding, config_digest, window_end, data_hash):
    payload = "|".join(
        [
            str(kind),
            str(instrument or ""),
            str(horizon or ""),
            str(binding or ""),
            str(config_digest or ""),
            str(window_end or ""),
            str(data_hash or ""),
        ]
    )
    return "rc-" + sha256_hex(payload)[:16]


def make_promotion_id(candidate_id, approved_by, approved_at, decision):
    payload = "|".join([str(candidate_id), str(approved_by or ""), str(approved_at or ""), str(decision or "")])
    return "prom-" + sha256_hex(payload)[:16]


# ------------------------------------------------------------------ bar window


def load_bars(root, instrument):
    if not instrument:
        return []
    key = str(instrument).upper()
    rel = BARS_FIXTURES.get(key) or f"tests/fixtures/mt5_{str(instrument).lower()}_d1.json"
    path = Path(root) / rel
    if not path.exists():
        return []
    raw = read_json(path)
    if isinstance(raw, dict):
        bars = raw.get("bars")
    else:
        bars = raw
    if not isinstance(bars, list):
        return []
    rows = [bar for bar in bars if isinstance(bar, dict) and bar.get("time")]
    rows.sort(key=lambda bar: str(bar.get("time")))
    return rows


def build_training_window(root, instrument, start, end, day):
    """Point-in-time training window: bars between start and end, never past day."""
    end_str = parse_day_str(end) or day
    start_str = parse_day_str(start)
    bars = load_bars(root, instrument)
    if end_str > day:
        return {
            "start": start_str or (str(bars[0]["time"])[:10] if bars else None),
            "end": end_str,
            "data_hash": None,
            "rows": 0,
            "source": None,
            "reason": "training_window_look_ahead",
        }
    sliced = [bar for bar in bars if str(bar.get("time"))[:10] <= end_str]
    if start_str:
        sliced = [bar for bar in sliced if str(bar.get("time"))[:10] >= start_str]
    if not sliced:
        return {
            "start": start_str,
            "end": end_str,
            "data_hash": None,
            "rows": 0,
            "source": None,
            "reason": "training_data_unavailable",
        }
    actual_start = start_str or str(sliced[0].get("time"))[:10]
    rel = BARS_FIXTURES.get(str(instrument).upper()) or f"tests/fixtures/mt5_{str(instrument).lower()}_d1.json"
    return {
        "start": actual_start,
        "end": end_str,
        "data_hash": sha256_hex(canonical_json(sliced)),
        "rows": len(sliced),
        "source": rel,
        "reason": None,
    }


# ------------------------------------------------------------------ state load


def _latest_visible(path, day):
    return path.stem <= day if path.suffix == ".json" else path.stem <= day


def load_state(root, day, model_registry_path=None):
    root = Path(root)
    state = {
        "drift": [],
        "decay": [],
        "questions": [],
        "strategies": {},
        "model_registry": None,
        "model_registry_available": False,
        "replays_by_id": {},
        "replays_by_strategy": {},
        "eval_runs": {},
        "problems": [],
    }

    drift_dir = root / "09_learning_eval" / "04_drift_detection" / "alerts"
    if drift_dir.exists():
        for path in sorted(drift_dir.glob("*.jsonl")):
            if path.stem > day:
                continue
            for line in read_jsonl(path):
                stamp_day = line.get("as_of") or line.get("date") or path.stem
                if str(stamp_day)[:10] > day:
                    continue
                state["drift"].append((line, path))

    decay_dir = root / "09_learning_eval" / "05_decay_monitor" / "decay"
    if decay_dir.exists():
        for path in sorted(decay_dir.glob("*.json")):
            if path.stem > day:
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                state["problems"].append(f"decay record unreadable: {path.name}")
                continue
            signals = None
            for key in ("monitors", "signals"):
                if isinstance(record.get(key), list):
                    signals = record.get(key)
                    break
            if signals is None:
                signals = [record]
            for signal in signals:
                if not isinstance(signal, dict):
                    continue
                stamp_day = signal.get("as_of") or signal.get("date") or path.stem
                if str(stamp_day)[:10] > day:
                    continue
                state["decay"].append((signal, path))

    question_dir = root / "09_learning_eval" / "10_research_question_queue" / "questions"
    if question_dir.exists():
        for path in sorted(question_dir.glob("*.json")):
            question = read_json(path)
            if not isinstance(question, dict):
                state["problems"].append(f"research question unreadable: {path.name}")
                continue
            created = question.get("created_as_of")
            if created and str(created)[:10] > day:
                continue
            state["questions"].append((question, path))

    library_dir = root / "07_strategy" / "04_strategy_library" / "library"
    index = read_json(library_dir / "index.json")
    if isinstance(index, dict):
        index_as_of = index.get("as_of")
        if not index_as_of or str(index_as_of)[:10] <= day:
            for row in index.get("strategies") or []:
                if not isinstance(row, dict):
                    continue
                strategy_id = row.get("id")
                if not strategy_id or row.get("state") != "active":
                    continue
                spec_path = library_dir / f"{strategy_id}.json"
                state["strategies"][strategy_id] = {
                    "row": row,
                    "record": read_json(spec_path) if spec_path.exists() else None,
                    "path": relative_ref(root, spec_path),
                }

    default_registry = root / "10_governance" / "model_registry" / "index.json"
    registry_path = Path(model_registry_path) if model_registry_path else default_registry
    if registry_path.exists():
        registry = read_json(registry_path)
        if isinstance(registry, dict):
            state["model_registry"] = registry
            state["model_registry_available"] = True
    elif model_registry_path:
        state["problems"].append(f"model registry unreadable: {model_registry_path}")

    replay_dir = root / "09_learning_eval" / "03_backtest_replay" / "replays"
    if replay_dir.exists():
        for path in sorted(replay_dir.glob("*.json")):
            if path.name == "index.json":
                continue
            replay = read_json(path)
            if not isinstance(replay, dict):
                state["problems"].append(f"replay unreadable: {path.name}")
                continue
            as_of = replay.get("as_of")
            if as_of and str(as_of)[:10] > day:
                continue
            if replay.get("status") != "completed":
                continue
            replay["_path"] = relative_ref(root, path)
            state["replays_by_id"][replay.get("replay_id") or path.stem] = replay
            key = replay.get("strategy_id")
            if key:
                state["replays_by_strategy"][key] = replay
            hid = replay.get("hypothesis_id")
            if hid:
                state["replays_by_strategy"]["hypothesis:" + str(hid)] = replay

    eval_dir = root / "09_learning_eval" / "02_evaluation_harness" / "evals"
    if eval_dir.exists():
        for path in sorted(eval_dir.glob("*.json")):
            if path.stem > day:
                continue
            run = read_json(path)
            if not isinstance(run, dict):
                continue
            as_of = run.get("as_of")
            if as_of and str(as_of)[:10] > day:
                continue
            state["eval_runs"][path.stem] = run
            if run.get("run_id"):
                state["eval_runs"][run["run_id"]] = run

    return state


# ------------------------------------------------------------------- triggers


def build_trigger(trigger_type, source, source_ref, instrument, reason, priority, kind, as_of):
    if trigger_type not in TRIGGER_TYPES:
        raise RetrainError(f"unknown trigger type {trigger_type!r}")
    payload = {
        "trigger_id": make_trigger_id(trigger_type, source_ref, instrument, reason),
        "type": trigger_type,
        "source": source,
        "source_ref": source_ref,
        "instrument": instrument,
        "reason": reason,
        "priority": priority,
        "kind": kind,
        "as_of": as_of,
    }
    return payload


def _drift_trigger(alert, path, root, day):
    level = str(alert.get("level") or alert.get("severity") or "").lower()
    action = str(alert.get("action") or "").lower()
    if level not in DRIFT_TRIGGER_LEVELS and action != "review_retraining":
        return None
    alert_id = alert.get("alert_id") or alert.get("id") or sha256_hex(canonical_json(alert))[:8]
    instrument = alert.get("instrument") or alert.get("pair")
    affected = [str(item) for item in (alert.get("affected_components") or [])]
    kind = "strategy" if any(item.startswith("07") for item in affected) else "model"
    priority = "high" if level in DRIFT_TRIGGER_LEVELS else "medium"
    reason = alert.get("reason") or alert.get("detail") or f"drift {level or 'alert'} on {instrument or 'all instruments'}"
    source = f"{relative_ref(root, path)}#{alert_id}"
    return build_trigger(
        "drift",
        source,
        str(alert_id),
        instrument,
        str(reason),
        priority,
        kind,
        str(alert.get("as_of") or alert.get("date") or Path(path).stem)[:10],
    )


def _decay_trigger(signal, path, root, day):
    status = str(signal.get("status") or signal.get("decay_status") or "").lower()
    if status != DECAYING_STATUS:
        return None
    signal_id = signal.get("signal_id") or signal.get("monitor_id") or signal.get("id") or sha256_hex(canonical_json(signal))[:8]
    instrument = signal.get("instrument") or signal.get("pair")
    strategy_id = signal.get("strategy_id")
    kind = "strategy" if strategy_id else "model"
    reason = signal.get("reason") or f"decay monitor status is {DECAYING_STATUS}"
    source = f"{relative_ref(root, path)}#{signal_id}"
    return build_trigger(
        "decay",
        source,
        str(signal_id),
        instrument,
        str(reason),
        "high",
        kind,
        str(signal.get("as_of") or signal.get("date") or Path(path).stem)[:10],
    )


def _question_requests_retraining(question):
    if str(question.get("source") or "") in ("drift", "decay"):
        return True
    if question.get("retraining_request") is True:
        return True
    links = question.get("links") if isinstance(question.get("links"), dict) else {}
    return bool(links.get("retraining") or links.get("retraining_request"))


def _research_trigger(question, path, root, day):
    if not _question_requests_retraining(question):
        return None
    question_id = question.get("question_id") or Path(path).stem
    links = question.get("links") if isinstance(question.get("links"), dict) else {}
    kind = links.get("candidate_kind") if links.get("candidate_kind") in CANDIDATE_KINDS else "model"
    reason = question.get("question") or question.get("reason") or "research question requests retraining"
    source = relative_ref(root, path)
    return build_trigger(
        "research",
        source,
        str(question_id),
        question.get("instrument"),
        str(reason),
        "medium",
        kind,
        str(question.get("created_as_of") or day)[:10],
    )


def collect_triggers(state, day, root):
    root = Path(root)
    triggers = []
    for alert, path in state["drift"]:
        trigger = _drift_trigger(alert, path, root, day)
        if trigger:
            triggers.append(trigger)
    for signal, path in state["decay"]:
        trigger = _decay_trigger(signal, path, root, day)
        if trigger:
            triggers.append(trigger)
    for question, path in state["questions"]:
        trigger = _research_trigger(question, path, root, day)
        if trigger:
            triggers.append(trigger)
    unique = {}
    for trigger in triggers:
        unique.setdefault(trigger["trigger_id"], trigger)
    return [unique[key] for key in sorted(unique)]


def manual_trigger_from_request(item, feed_ref, day):
    if not isinstance(item, dict):
        raise RetrainError("manual candidate must be an object")
    kind = item.get("kind") or "strategy"
    if kind not in CANDIDATE_KINDS:
        raise RetrainError(f"manual candidate kind must be one of {CANDIDATE_KINDS}")
    instrument = item.get("instrument")
    if not isinstance(instrument, str) or not instrument.strip():
        raise RetrainError("manual candidate needs a non-empty 'instrument'")
    instrument = instrument.strip().upper()
    reason = item.get("reason") or "manual retraining request"
    source_ref = item.get("request_id") or sha256_hex(canonical_json(item))[:12]
    return build_trigger(
        "manual",
        f"manual:{feed_ref}#{source_ref}",
        str(source_ref),
        instrument,
        str(reason),
        "medium",
        kind,
        str(item.get("as_of") or day)[:10],
    )


# --------------------------------------------------------------- champion / metric


def resolve_champion(state, kind, strategy_id=None, hypothesis_id=None, model_id=None):
    if kind == "strategy":
        entry = None
        if strategy_id and strategy_id in state["strategies"]:
            entry = state["strategies"][strategy_id]
        elif hypothesis_id:
            for sid, candidate in state["strategies"].items():
                row = candidate.get("row") or {}
                if hypothesis_id in (row.get("hypothesis_ids") or []):
                    strategy_id, entry = sid, candidate
                    break
        if entry is None:
            return None
        row = entry.get("row") or {}
        version = row.get("version", 1)
        return {
            "id": strategy_id,
            "kind": "strategy_library",
            "version": str(strategy_id) if str(strategy_id).endswith(f"@v{version}") else f"{strategy_id}@v{version}",
            "source": entry.get("path"),
            "record": entry.get("record"),
        }
    registry = state.get("model_registry")
    if isinstance(registry, dict) and model_id:
        for model in registry.get("models") or []:
            if not isinstance(model, dict):
                continue
            ident = model.get("model_id") or model.get("id")
            if ident == model_id:
                version = model.get("version", 1)
                return {
                    "id": ident,
                    "kind": "model_registry",
                    "version": model.get("version_label") or f"{ident}@v{version}",
                    "source": "10_governance/model_registry/index.json",
                    "record": model,
                }
    return None


def _metric_from_record(record, metric_preference="net_edge_bps"):
    if not isinstance(record, dict):
        return None
    metrics = record.get("metrics")
    if isinstance(metrics, dict):
        name = metric_preference if is_number(metrics.get(metric_preference)) else None
        if name is None:
            for key in sorted(metrics):
                if is_number(metrics.get(key)):
                    name = key
                    break
        if name is not None:
            return name, float(metrics[name])
    eval_block = record.get("eval")
    if isinstance(eval_block, dict) and isinstance(eval_block.get("metric"), str) and is_number(eval_block.get("value")):
        return eval_block["metric"], float(eval_block["value"])
    for key in sorted(record):
        if key in ("net_edge_bps", "value", "score") and is_number(record.get(key)):
            return ("net_edge_bps" if key == "net_edge_bps" else key), float(record[key])
    return None


def resolve_champion_metric(candidate, state):
    champion = candidate.get("champion_ref")
    if not isinstance(champion, dict):
        return None
    kind = candidate.get("kind")
    if kind == "strategy":
        replay = state["replays_by_strategy"].get(champion.get("id"))
        if isinstance(replay, dict):
            metrics = replay.get("metrics") if isinstance(replay.get("metrics"), dict) else {}
            if is_number(metrics.get("net_edge_bps")):
                return {
                    "metric": "net_edge_bps",
                    "value": float(metrics["net_edge_bps"]),
                    "basis": {
                        "kind": "replay",
                        "replay_id": replay.get("replay_id"),
                        "path": replay.get("_path"),
                        "as_of": replay.get("as_of"),
                    },
                }
        entry = state["strategies"].get(champion.get("id"))
        found = _metric_from_record((entry or {}).get("record"))
        if found:
            metric, value = found
            return {
                "metric": metric,
                "value": float(value),
                "basis": {
                    "kind": "strategy_library",
                    "id": champion.get("id"),
                    "version": champion.get("version"),
                    "source": (entry or {}).get("path"),
                },
            }
    else:
        registry = state.get("model_registry")
        if isinstance(registry, dict):
            for model in registry.get("models") or []:
                if not isinstance(model, dict):
                    continue
                ident = model.get("model_id") or model.get("id")
                if ident != champion.get("id"):
                    continue
                found = _metric_from_record(model)
                if found:
                    metric, value = found
                    return {
                        "metric": metric,
                        "value": float(value),
                        "basis": {"kind": "model_registry", "model_id": ident, "version": model.get("version")},
                    }
    found = _metric_from_record(champion.get("record"))
    if found:
        metric, value = found
        return {
            "metric": metric,
            "value": float(value),
            "basis": {"kind": champion.get("kind"), "id": champion.get("id"), "source": champion.get("source")},
        }
    return None


def resolve_candidate_metric(request, state, day):
    replay_id = request.get("replay_id")
    replay = None
    if replay_id:
        replay = state["replays_by_id"].get(replay_id)
        if replay is None:
            return {
                "available": False,
                "metric": None,
                "value": None,
                "basis": {"kind": "replay", "replay_id": replay_id},
                "reason": "replay_not_found",
            }
    else:
        strategy_id = request.get("strategy_id")
        hypothesis_id = request.get("hypothesis_id")
        key = strategy_id or (f"hypothesis:{hypothesis_id}" if hypothesis_id else None)
        if key:
            replay = state["replays_by_strategy"].get(key)
    if isinstance(replay, dict):
        metrics = replay.get("metrics") if isinstance(replay.get("metrics"), dict) else {}
        value = metrics.get("net_edge_bps")
        if not is_number(value):
            return {
                "available": False,
                "metric": "net_edge_bps",
                "value": None,
                "basis": {"kind": "replay", "replay_id": replay.get("replay_id"), "path": replay.get("_path")},
                "reason": "replay_metric_unavailable",
            }
        return {
            "available": True,
            "metric": "net_edge_bps",
            "value": float(value),
            "basis": {
                "kind": "replay",
                "replay_id": replay.get("replay_id"),
                "path": replay.get("_path"),
                "as_of": replay.get("as_of"),
            },
            "reason": None,
        }
    eval_block = request.get("eval")
    if isinstance(eval_block, dict) and isinstance(eval_block.get("metric"), str) and is_number(eval_block.get("value")):
        return {
            "available": True,
            "metric": eval_block["metric"],
            "value": float(eval_block["value"]),
            "basis": {"kind": "manual_feed", "as_of": day},
            "reason": None,
        }
    return {
        "available": False,
        "metric": None,
        "value": None,
        "basis": {"kind": "none"},
        "reason": "candidate_metric_unavailable",
    }


# ------------------------------------------------------------------- shadow


def compute_shadow(candidate, state, day, spec=None):
    spec = spec or RetrainingSpec()
    eval_result = candidate.get("eval_result") if isinstance(candidate.get("eval_result"), dict) else {}
    champion_ref = candidate.get("champion_ref")
    shadow = {
        "ok": False,
        "champion_delta": None,
        "above_threshold": False,
        "threshold": spec.threshold,
        "metric": eval_result.get("metric"),
        "metrics": {"candidate": eval_result.get("value") if eval_result.get("available") else None, "champion": None},
        "evidence": {"candidate": eval_result.get("basis"), "champion": None},
        "evaluated_at": day,
        "reason": None,
    }
    if not champion_ref:
        shadow["reason"] = "champion_unavailable"
        return shadow
    if not eval_result.get("available"):
        shadow["reason"] = eval_result.get("reason") or "candidate_metric_unavailable"
        return shadow
    champion_metric = resolve_champion_metric(candidate, state)
    if champion_metric is None:
        shadow["reason"] = "champion_metric_unavailable"
        return shadow
    if champion_metric["metric"] != eval_result.get("metric"):
        shadow["reason"] = "metric_mismatch"
        shadow["metrics"]["champion"] = champion_metric["value"]
        shadow["evidence"]["champion"] = champion_metric["basis"]
        return shadow
    delta = round(float(eval_result["value"]) - float(champion_metric["value"]), 6)
    above = delta > spec.threshold
    shadow["ok"] = bool(above)
    shadow["champion_delta"] = delta
    shadow["above_threshold"] = bool(above)
    shadow["metrics"]["champion"] = champion_metric["value"]
    shadow["evidence"]["champion"] = champion_metric["basis"]
    shadow["reason"] = None if above else "champion_delta_below_threshold"
    return shadow


# ------------------------------------------------------------------ candidate


def validate_manual_request(item):
    if not isinstance(item, dict):
        raise RetrainError("manual candidate must be an object")
    kind = item.get("kind") or "strategy"
    if kind not in CANDIDATE_KINDS:
        raise RetrainError(f"manual candidate kind must be one of {CANDIDATE_KINDS}")
    instrument = item.get("instrument")
    if not isinstance(instrument, str) or not instrument.strip():
        raise RetrainError("manual candidate needs a non-empty 'instrument'")
    window = item.get("training_window")
    if window is not None and not isinstance(window, dict):
        raise RetrainError("training_window must be an object with start/end")
    eval_block = item.get("eval")
    if eval_block is not None:
        if not isinstance(eval_block, dict) or not isinstance(eval_block.get("metric"), str) or not is_number(eval_block.get("value")):
            raise RetrainError("eval must be an object with a string 'metric' and numeric 'value'")
    config = item.get("config")
    if config is not None and not isinstance(config, dict):
        raise RetrainError("config must be an object")
    return item


def build_candidate(request, trigger, state, day, root, spec=None):
    spec = spec or RetrainingSpec()
    request = request if isinstance(request, dict) else {}
    kind = request.get("kind") or (trigger or {}).get("kind") or "strategy"
    if kind not in CANDIDATE_KINDS:
        raise RetrainError(f"unknown candidate kind {kind!r}")
    instrument = request.get("instrument") or (trigger or {}).get("instrument")
    if isinstance(instrument, str):
        instrument = instrument.strip().upper() or None
    horizon = request.get("horizon")
    strategy_id = request.get("strategy_id")
    hypothesis_id = request.get("hypothesis_id")
    model_id = request.get("model_id")
    window = request.get("training_window") if isinstance(request.get("training_window"), dict) else {}
    training = build_training_window(root, instrument, window.get("start"), window.get("end") or day, day)
    config = request.get("config") if isinstance(request.get("config"), dict) else {}
    config_digest = sha256_hex(canonical_json(config))[:16]
    binding = strategy_id or hypothesis_id or model_id or (trigger or {}).get("source_ref") or instrument
    candidate_id = make_candidate_id(
        kind,
        instrument,
        horizon,
        binding,
        config_digest,
        training.get("end"),
        training.get("data_hash"),
    )
    champion = resolve_champion(
        state, kind, strategy_id=strategy_id, hypothesis_id=hypothesis_id, model_id=model_id
    )
    champion_ref = None
    champion_version = None
    rollback_ref = None
    if champion is not None:
        champion_version = champion.get("version")
        champion_ref = {
            "id": champion.get("id"),
            "kind": champion.get("kind"),
            "version": champion_version,
            "source": champion.get("source"),
        }
        rollback_ref = {"previous_version": champion_version, "ref": champion.get("source")}
    eval_result = resolve_candidate_metric(request, state, day)
    candidate = {
        "candidate_id": candidate_id,
        "kind": kind,
        "version": str(request.get("version") or candidate_id),
        "instrument": instrument,
        "horizon": horizon,
        "strategy_id": strategy_id,
        "hypothesis_id": hypothesis_id,
        "model_id": model_id,
        "champion_version": champion_version,
        "champion_ref": champion_ref,
        "training_window": {
            "start": training.get("start"),
            "end": training.get("end"),
            "data_hash": training.get("data_hash"),
            "rows": training.get("rows", 0),
            "source": training.get("source"),
        },
        "config": config,
        "config_digest": config_digest,
        "trigger": trigger,
        "eval_result": eval_result,
        "shadow": None,
        "gate": {"passed": False, "blocked_by": [], "threshold": spec.threshold},
        "status": "proposed",
        "approval": None,
        "rollback_ref": rollback_ref,
        "reason": None,
        "created_as_of": day,
        "limits": dict(LIMITS),
    }
    shadow = compute_shadow(candidate, state, day, spec)
    candidate["shadow"] = shadow
    blocked_by = []
    if training.get("reason") == "training_window_look_ahead":
        blocked_by.append("training_window_look_ahead")
    elif not training.get("rows"):
        blocked_by.append("training_data_unavailable")
    if champion is None:
        blocked_by.append("champion_unavailable")
    if not eval_result.get("available"):
        blocked_by.append(eval_result.get("reason") or "candidate_metric_unavailable")
    elif champion is not None and not shadow.get("ok") and shadow.get("champion_delta") is None:
        blocked_by.append(shadow.get("reason") or "shadow_unavailable")
    elif champion is not None and shadow.get("champion_delta") is not None and not shadow.get("above_threshold"):
        blocked_by.append("champion_delta_below_threshold")
    if blocked_by:
        if blocked_by == ["champion_delta_below_threshold"]:
            candidate["status"] = "shadow_evaluated"
        else:
            candidate["status"] = "blocked"
        candidate["gate"] = {"passed": False, "blocked_by": blocked_by, "threshold": spec.threshold}
        candidate["reason"] = blocked_by[0]
    else:
        candidate["status"] = "awaiting_approval"
        candidate["gate"] = {"passed": True, "blocked_by": [], "threshold": spec.threshold}
        candidate["reason"] = "shadow_ok_above_threshold_awaiting_human_approval"
    candidate = validate(stamp(candidate, RETRAIN_CANDIDATE))
    return candidate


# ------------------------------------------------------------------- approval


def validate_approval(item, day):
    if not isinstance(item, dict):
        raise RetrainError("approval must be an object")
    candidate_id = item.get("candidate_id")
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise RetrainError("approval needs a non-empty candidate_id")
    decision = item.get("decision")
    if decision not in ("approve", "reject"):
        raise RetrainError("approval decision must be 'approve' or 'reject'")
    approved_by = item.get("approved_by")
    if not is_human_actor(approved_by):
        raise RetrainError("approval actor must be a human (llm/agent/auto/system/bot/strategy/model rejected)")
    approved_at = parse_day_str(item.get("approved_at") or day)
    if approved_at is None:
        raise RetrainError("approval approved_at must be a date string (YYYY-MM-DD)")
    if approved_at > day:
        raise RetrainError("approval approved_at is in the future relative to the queue date")
    return {
        "candidate_id": candidate_id.strip(),
        "approved_by": str(approved_by).strip(),
        "approved_at": approved_at,
        "decision": decision,
        "reason": item.get("reason"),
    }


def evaluate_promotion(candidate, approval, state, day, spec=None):
    spec = spec or RetrainingSpec()
    if approval is None:
        return None, candidate
    approval = dict(approval)
    candidate = dict(candidate)
    shadow = candidate.get("shadow") if isinstance(candidate.get("shadow"), dict) else {}
    delta = shadow.get("champion_delta")
    checks = [
        {"name": "shadow_ok", "passed": bool(shadow.get("ok"))},
        {
            "name": "champion_delta_above_threshold",
            "passed": is_number(delta) and float(delta) > spec.threshold,
        },
        {"name": "champion_resolved", "passed": bool(candidate.get("champion_version"))},
        {
            "name": "approval_human",
            "passed": is_human_actor(approval.get("approved_by")),
        },
        {
            "name": "approval_approved",
            "passed": approval.get("decision") == "approve",
        },
        {
            "name": "approval_not_future",
            "passed": (parse_day_str(approval.get("approved_at")) or "9999") <= day,
        },
        {
            "name": "layer10_registry_present",
            "passed": bool(state.get("model_registry_available")),
        },
    ]
    blocked_by = [row["name"] for row in checks if not row["passed"]]
    gate_passed = not blocked_by
    if approval.get("decision") == "reject":
        status = "rejected"
        reason = "human_rejected"
        candidate_status = "rejected"
    elif gate_passed:
        status = "promoted"
        reason = "shadow_and_human_approval_and_registry_passed"
        candidate_status = "approved"
    elif blocked_by == ["layer10_registry_present"]:
        status = "unavailable"
        reason = "layer10_registry_unavailable"
        candidate_status = "blocked"
    else:
        status = "blocked"
        reason = blocked_by[0]
        candidate_status = "blocked"
    champion_before = None
    if candidate.get("champion_version"):
        champion_before = {
            "version": candidate.get("champion_version"),
            "ref": (candidate.get("champion_ref") or {}).get("source"),
        }
    champion_after = (
        {"version": candidate.get("version"), "ref": candidate.get("candidate_id")}
        if status == "promoted"
        else champion_before
    )
    rollback = (
        {"previous_version": candidate.get("champion_version"), "ref": champion_before.get("ref") if champion_before else None}
        if candidate.get("champion_version")
        else None
    )
    promotion = {
        "promotion_id": make_promotion_id(
            candidate["candidate_id"], approval.get("approved_by"), approval.get("approved_at"), approval.get("decision")
        ),
        "candidate_id": candidate["candidate_id"],
        "approved_by": approval.get("approved_by"),
        "approved_at": approval.get("approved_at"),
        "decision": approval.get("decision"),
        "reason": reason,
        "champion_before": champion_before,
        "champion_after": champion_after,
        "rollback": rollback,
        "gate": {"passed": gate_passed, "checks": checks, "blocked_by": blocked_by},
        "status": status,
        "created_as_of": day,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
    promotion = validate(stamp(promotion, RETRAIN_PROMOTION))
    updated = dict(candidate)
    updated["approval"] = approval
    updated["status"] = candidate_status
    updated["reason"] = reason
    updated["gate"] = {
        "passed": gate_passed,
        "checks": checks,
        "blocked_by": blocked_by,
        "threshold": spec.threshold,
    }
    if champion_before is not None and not updated.get("rollback_ref"):
        updated["rollback_ref"] = {"previous_version": champion_before["version"], "ref": champion_before.get("ref")}
    updated = validate(stamp(updated, RETRAIN_CANDIDATE))
    return promotion, updated


# ------------------------------------------------------------------- queue


def build_queue(triggers, candidates, day, spec=None):
    spec = spec or RetrainingSpec()
    triggers = sorted(triggers, key=lambda item: (item.get("type") or "", item.get("source") or "", item.get("trigger_id") or ""))
    candidates = sorted(candidates, key=lambda item: item.get("candidate_id") or "")
    by_type, by_status = {}, {}
    for trigger in triggers:
        by_type[trigger.get("type")] = by_type.get(trigger.get("type"), 0) + 1
    summaries = []
    for candidate in candidates:
        status = candidate.get("status")
        by_status[status] = by_status.get(status, 0) + 1
        shadow = candidate.get("shadow") if isinstance(candidate.get("shadow"), dict) else {}
        summaries.append(
            {
                "candidate_id": candidate.get("candidate_id"),
                "kind": candidate.get("kind"),
                "instrument": candidate.get("instrument"),
                "version": candidate.get("version"),
                "champion_version": candidate.get("champion_version"),
                "status": status,
                "shadow_ok": bool(shadow.get("ok")),
                "champion_delta": shadow.get("champion_delta"),
                "reason": candidate.get("reason"),
            }
        )
    queue_id = "rq-" + sha256_hex(
        canonical_json(
            {
                "as_of": day,
                "triggers": [item.get("trigger_id") for item in triggers],
                "candidates": [item.get("candidate_id") for item in candidates],
            }
        )
    )[:16]
    status = "queue_empty" if not triggers and not candidates else "queued"
    if status == "queue_empty":
        reason = f"no retraining trigger as of {day}: 0 drift alerts, 0 decaying monitors, 0 research requests — nothing invented"
    else:
        reason = f"{len(triggers)} trigger(s), {len(candidates)} candidate(s) as of {day}"
    queue_hash = sha256_hex(
        canonical_json(
            {
                "queue_id": queue_id,
                "triggers": [item.get("trigger_id") for item in triggers],
                "candidates": [[row["candidate_id"], row["status"], row["champion_delta"]] for row in summaries],
            }
        )
    )[:16]
    payload = {
        "queue_id": queue_id,
        "as_of": day,
        "status": status,
        "triggers": triggers,
        "candidates": summaries,
        "counts": {
            "triggers": len(triggers),
            "candidates": len(candidates),
            "by_trigger_type": dict(sorted(by_type.items())),
            "by_status": dict(sorted(by_status.items())),
        },
        "queue_hash": queue_hash,
        "reason": reason,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
    return validate(stamp(payload, RETRAIN_QUEUE))


# --------------------------------------------------------------- persistence


def load_candidates(candidates_dir):
    candidates_dir = Path(candidates_dir)
    if not candidates_dir.exists():
        return []
    rows = []
    for path in sorted(candidates_dir.glob("*.json")):
        record = read_json(path)
        if isinstance(record, dict) and record.get("schema") == RETRAIN_CANDIDATE:
            validate(record)
            rows.append(record)
    rows.sort(key=lambda record: record["candidate_id"])
    return rows


def load_promotions(promotions_dir):
    promotions_dir = Path(promotions_dir)
    if not promotions_dir.exists():
        return []
    rows = []
    for path in sorted(promotions_dir.glob("*.json")):
        record = read_json(path)
        if isinstance(record, dict) and record.get("schema") == RETRAIN_PROMOTION:
            validate(record)
            rows.append(record)
    rows.sort(key=lambda record: record["promotion_id"])
    return rows


def load_approvals(approvals_dir):
    approvals_dir = Path(approvals_dir)
    if not approvals_dir.exists():
        return {}
    rows = {}
    for path in sorted(approvals_dir.glob("*.json")):
        record = read_json(path)
        if isinstance(record, dict) and record.get("candidate_id"):
            rows[record["candidate_id"]] = record
    return rows


def check_conflicts(existing, incoming, label):
    problems = []
    by_id = {record[("candidate_id" if label == "candidate" else "promotion_id")]: record for record in existing}
    key = "candidate_id" if label == "candidate" else "promotion_id"
    for record in incoming:
        current = by_id.get(record[key])
        if current is None:
            continue
        if canonical_json(current) != canonical_json(record):
            problems.append(f"{label} {record[key]} already exists with different content — immutable")
    return problems


def write_immutable(folder, record, name):
    folder = Path(folder)
    path = folder / name
    if path.exists():
        existing = read_json(path)
        if existing is not None and canonical_json(existing) == canonical_json(record):
            return "duplicate"
        raise RetrainError(f"{path.name} already exists with different content — immutable")
    folder.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=2))
    return "written"


def write_candidate(candidates_dir, record):
    return write_immutable(candidates_dir, record, f"{record['candidate_id']}.json")


def write_promotion(promotions_dir, record):
    return write_immutable(promotions_dir, record, f"{record['promotion_id']}.json")


def write_queue(queue_dir, record):
    queue_dir = Path(queue_dir)
    queue_dir.mkdir(parents=True, exist_ok=True)
    path = queue_dir / f"{record['as_of']}.json"
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return path
