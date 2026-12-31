"""Observability and tracing (10.06).

Contract: apex/10_governance/06_observability_tracing/CONTEXT.md

Pure Python, stdlib only, deterministic. This component only observes: it never
approves, blocks, routes or mutates anything. It answers one question:

    "what ran, how long did it take and what did it cost, where did it fail,
     and does the trace match the audit ledger?"

Trace sources, in order of trust:

    audit ledger (08.10)   append-only hash-chained events -> derived runs
    agent decision briefs  agents/records/decision_brief -> agent_brief runs
    --runs feed            AgentOS / scheduler records -> runs with timing/cost

Rules that never bend:

    observe only           evidence only; no gate, no action, ledger is read-only
    no invented metrics    duration_ms / latency_ms / cost stay null unless a
                           record or the feed carries them; telemetry says
                           available or unavailable
    no secrets             tool-call arguments are scrubbed and stored as a
                           sha256 digest only; the value never enters a trace
    deterministic          run_id = run-<sha256(source|source_ref|started_at|
                           actor)[:16]>; same input -> same record
    immutable traces       an existing run file is never overwritten; a
                           different record for the same run_id is a conflict
    no look-ahead          only inputs dated <= as_of are read
    fail-closed health     status is partial/unavailable whenever a check is
                           unavailable; never green without telemetry
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from records import OBS_HEALTH, TRACE_INDEX, TRACE_RUN, stamp, validate

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import AuditError, read_events, verify_ledger  # noqa: E402

UTC = timezone.utc

AUDIT_DIR = "08_risk_execution/10_audit/audit"
BRIEFS_DIR = "agents/records/decision_brief"
RECON_DIR = "08_risk_execution/07_position_reconciliation/recon"
MODE_PATH = "08_risk_execution/09_mode_gate/state/mode.json"
KILL_PATH = "08_risk_execution/08_kill_switch/state/kill_switch.json"
EVAL_DIR = "09_learning_eval/02_evaluation_harness/evals"
COST_LEDGER_DIR = "09_learning_eval/08_cost_mistake_ledger/ledger"
COMPONENT_DIR = "10_governance/06_observability_tracing"

RUN_KINDS = (
    "decision_gate",
    "pre_trade_risk",
    "order_construction",
    "order_routing",
    "fill_tracking",
    "trade_lifecycle",
    "reconciliation",
    "kill_switch",
    "mode_gate",
    "retraining_gate",
    "agent_brief",
    "schedule",
    "manual",
    "error",
)

RUN_STATUSES = ("ok", "error", "unknown")
STEP_STATUSES = ("ok", "error", "unknown", "stopped")

# Audit event type -> run kind. The audit ledger is the truth source; every
# event type maps to the component run that produced it.
AUDIT_KIND_MAP = {
    "intent_seen": "decision_gate",
    "pretrade_verdict": "pre_trade_risk",
    "order_planned": "order_construction",
    "confirmation_recorded": "order_routing",
    "confirmation_rejected": "order_routing",
    "send_attempt": "order_routing",
    "broker_response": "order_routing",
    "fill_recorded": "fill_tracking",
    "lifecycle_transition": "trade_lifecycle",
    "reconciliation": "reconciliation",
    "kill_switch_armed": "kill_switch",
    "kill_switch_disarmed": "kill_switch",
    "kill_switch_disarm_rejected": "kill_switch",
    "kill_switch_request_rejected": "kill_switch",
    "mode_change": "mode_gate",
    "order_cancelled": "order_routing",
    "error": "error",
}

# Payload statuses / outcomes that mean the step produced no usable outcome.
UNAVAILABLE_OUTCOMES = ("unavailable", "failed", "error", "timeout")

# Tool-call argument redaction: a key whose name hints at a credential is
# replaced wholesale, and secret-shaped values are masked even inside prose.
SECRET_KEY_HINTS = (
    "secret",
    "token",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "credential",
    "authorization",
    "private_key",
    "auth_key",
    "key",
)
SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?:[Bb]earer|[Tt]oken)\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}"),
)
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")
DATE_FILE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")
MONTH_FILE_RE = re.compile(r"^\d{4}-\d{2}\.jsonl$")

SPEC = {
    "component": "10.06_observability_tracing",
    "run_kinds": list(RUN_KINDS),
    "run_statuses": list(RUN_STATUSES),
    "step_statuses": list(STEP_STATUSES),
    "audit_type_to_kind": dict(AUDIT_KIND_MAP),
    "run_id": "run-<sha256(source|source_ref|started_at|actor)[:16]>",
    "derived_traces": "audit events grouped by (actor, ts); one step per event; only events with ts <= as_of",
    "agent_brief_traces": "one agent_brief run per decision brief; steps from workflow.steps",
    "run_feed": "jsonl of {kind, started_at, status, duration_ms, cost, steps[], tool_calls[]}",
    "tool_call_args": "sha256 over scrubbed args; raw args and secret values are never stored",
    "health_checks": [
        "audit_chain",
        "broker_available",
        "mode",
        "kill_switch",
        "latency_available",
        "cost_available",
        "scheduler",
        "trace_coverage",
    ],
    "observe_only": "reads and records; never approves, blocks, routes or mutates any layer",
}

LIMITS = {
    "observe_only": "reads and records; never approves, blocks, routes or mutates any layer",
    "no_invented_metrics": "duration_ms, latency_ms and cost stay null unless a run or feed supplies them; telemetry flags say available/unavailable",
    "derived_traces_are_partial": "audit-derived traces are step evidence only (event ts, actor, outcome); they carry no timing or cost",
    "no_look_ahead": "only inputs dated <= as_of are read; later records are ignored",
    "no_secrets": "tool-call arguments are scrubbed and stored as a sha256 digest only; the value never enters a trace",
    "immutable_traces": "an existing run file is never overwritten; same run_id with different content is a conflict (exit 1)",
    "audit_chain_is_read_only": "the audit ledger is verified, never modified",
    "fail_closed_health": "health is partial/unavailable whenever a check is unavailable; never green without telemetry",
    "idempotent": "same input -> same run_ids -> duplicate skipped",
    "run_feed_required_for_timing": "latency and cost become available only when a --runs feed supplies duration_ms, latency_ms or cost",
}


class TraceError(RuntimeError):
    """Raised when an input cannot be trusted or would break immutability."""


class TraceConflict(TraceError):
    """Raised when an existing trace record differs from the one being written."""


# ------------------------------------------------------------------ primitives


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest16(text):
    return sha256_text(text)[:16]


def date_part(value):
    """YYYY-MM-DD prefix of an ISO timestamp / date, or None if not a date."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    head = value[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", head):
        return None
    try:
        datetime.strptime(head, "%Y-%m-%d")
    except ValueError:
        return None
    return head


def parse_ts(value):
    """Parse an ISO timestamp to an aware UTC datetime; None when invalid."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def within_as_of(value, as_of):
    day = date_part(value)
    return day is not None and day <= as_of


def run_identity(source, source_ref, started_at, actor):
    key = "|".join(str(part) for part in (source, source_ref, started_at, actor))
    return "run-" + digest16(key)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------- secret scrub


def _is_secret_key(name):
    lowered = str(name).lower()
    return any(hint in lowered for hint in SECRET_KEY_HINTS)


def scrub_value(value):
    """Return (scrubbed, redacted_fields). Never returns the secret value."""
    redacted = []

    def walk(obj, path):
        if isinstance(obj, dict):
            out = {}
            for key, item in obj.items():
                pointer = f"{path}.{key}" if path else str(key)
                if _is_secret_key(key):
                    redacted.append(pointer)
                    out[key] = "<redacted>"
                else:
                    out[key] = walk(item, pointer)
            return out
        if isinstance(obj, list):
            return [walk(item, f"{path}[{index}]") for index, item in enumerate(obj)]
        if isinstance(obj, str):
            text = obj
            for pattern in SECRET_PATTERNS:
                if pattern.search(text):
                    redacted.append(path or "value")
                    text = pattern.sub("<redacted>", text)
            return text
        return obj

    return walk(value, ""), redacted


def args_digest(args):
    scrubbed, redacted = scrub_value(args if args is not None else {})
    return sha256_text(canonical_json(scrubbed)), redacted


def assert_no_secrets(record, where="trace"):
    text = canonical_json(record)
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            raise TraceError(f"{where}: a secret-shaped value survived the scrubber")
    return record


def normalise_tool_call(raw, where="tool_call"):
    if not isinstance(raw, dict):
        raise TraceError(f"{where}: tool call must be an object")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TraceError(f"{where}: tool call needs a name")
    status = raw.get("status", "ok")
    if status not in RUN_STATUSES:
        raise TraceError(f"{where}: tool call status {status!r} not in {RUN_STATUSES}")
    if "args" in raw and raw["args"] is not None:
        digest, redacted = args_digest(raw["args"])
    elif isinstance(raw.get("args_digest"), str) and raw["args_digest"]:
        digest, redacted = raw["args_digest"], []
    else:
        digest, redacted = args_digest({})
    call = {"name": name.strip(), "args_digest": digest, "status": status}
    if redacted:
        call["redacted_fields"] = [str(field) for field in redacted]
    return call


def normalise_step(raw, default_actor, where="step", index=0):
    if not isinstance(raw, dict):
        raise TraceError(f"{where}[{index}]: step must be an object")
    name = raw.get("step") if isinstance(raw.get("step"), str) else raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise TraceError(f"{where}[{index}]: step needs a name")
    status = raw.get("status", "ok")
    if status not in STEP_STATUSES:
        raise TraceError(f"{where}[{index}]: step status {status!r} not in {STEP_STATUSES}")
    actor = raw.get("actor") if isinstance(raw.get("actor"), str) and raw.get("actor") else default_actor
    latency = raw.get("latency_ms")
    if latency is not None and not is_number(latency):
        raise TraceError(f"{where}[{index}]: latency_ms must be a number or null")
    cost = raw.get("cost")
    if cost is not None and not is_number(cost):
        raise TraceError(f"{where}[{index}]: cost must be a number or null")
    raw_calls = raw.get("tool_calls") or []
    if not isinstance(raw_calls, list):
        raise TraceError(f"{where}[{index}]: tool_calls must be a list")
    calls = [
        normalise_tool_call(call, f"{where}[{index}].tool_calls[{position}]")
        for position, call in enumerate(raw_calls)
    ]
    evidence = raw.get("evidence_ref")
    step = {
        "step": name.strip(),
        "actor": actor,
        "status": status,
        "tool_calls": calls,
        "latency_ms": latency,
        "cost": cost,
        "evidence_ref": evidence if isinstance(evidence, str) and evidence else None,
    }
    for extra in ("event_id", "outcome", "seq"):
        if extra in raw and raw[extra] is not None:
            step[extra] = raw[extra]
    return step


def derive_status(steps, errors=()):
    if errors or any(step["status"] == "error" for step in steps):
        return "error"
    if any(step["status"] == "unknown" for step in steps):
        return "unknown"
    return "ok"


def flatten_tool_calls(steps):
    calls = []
    for step in steps:
        calls.extend(step.get("tool_calls") or [])
    return calls


def build_run(
    *,
    run_id,
    kind,
    actor,
    source,
    source_ref,
    started_at,
    ended_at,
    duration_ms,
    cost,
    status,
    steps,
    errors,
    caveats,
    extras=None,
):
    if kind not in RUN_KINDS:
        raise TraceError(f"run kind {kind!r} not in {RUN_KINDS}")
    if status not in RUN_STATUSES:
        raise TraceError(f"run status {status!r} not in {RUN_STATUSES}")
    calls = flatten_tool_calls(steps)
    has_latency = duration_ms is not None or any(step.get("latency_ms") is not None for step in steps)
    has_cost = cost is not None or any(step.get("cost") is not None for step in steps)
    payload = {
        "run_id": run_id,
        "kind": kind,
        "actor": actor,
        "source": source,
        "source_ref": source_ref,
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_ms": duration_ms,
        "cost": cost,
        "status": status,
        "steps": steps,
        "tool_calls": calls,
        "errors": list(errors),
        "telemetry": {
            "latency": has_latency,
            "cost": has_cost,
            "tool_calls": len(calls),
        },
        "caveats": list(caveats),
    }
    if extras:
        payload.update({key: value for key, value in extras.items() if value is not None})
    record = stamp(payload, TRACE_RUN)
    validate(record)
    assert_no_secrets(record, where=f"trace {run_id}")
    return record


# ------------------------------------------------------------- audit-derived


def load_audit(apex_root, as_of):
    """(events, report) — verify the chain and read articles; never mutates."""
    audit_dir = Path(apex_root) / AUDIT_DIR
    if not audit_dir.exists():
        return [], {
            "ok": False,
            "available": False,
            "events": 0,
            "files": [],
            "problems": [{"code": "audit_dir_missing", "detail": f"{AUDIT_DIR} not found"}],
            "reason": "audit ledger dir missing",
        }
    report = dict(verify_ledger(audit_dir))
    report["available"] = True
    try:
        events = read_events(audit_dir)
    except AuditError as exc:
        events = []
        report["ok"] = False
        report["problems"] = list(report.get("problems") or []) + [
            {"code": "audit_unreadable", "detail": str(exc)}
        ]
    return events, report


def events_as_of(events, as_of):
    return [event for event in events if within_as_of(event.get("ts"), as_of)]


def _audit_outcome(event_type, payload):
    status = payload.get("status")
    if isinstance(status, str) and status:
        return status
    decision = payload.get("decision")
    if isinstance(decision, str) and decision:
        return decision
    if event_type == "mode_change" and isinstance(payload.get("to"), str):
        return f"mode:{payload['to']}"
    return None


def _audit_kind(types):
    counts = {}
    for event_type in types:
        kind = AUDIT_KIND_MAP.get(event_type, "manual")
        counts[kind] = counts.get(kind, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def audit_runs(apex_root, events, as_of):
    apex_root = Path(apex_root)
    scoped = events_as_of(events, as_of)
    groups = {}
    order = []
    for event in scoped:
        key = (event.get("actor"), event.get("ts"))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(event)

    runs = []
    for key in order:
        actor, ts = key
        group = sorted(groups[key], key=lambda event: (event.get("seq") or 0, str(event.get("event_id"))))
        month = date_part(ts)[:7]
        month_file = apex_root / AUDIT_DIR / f"{month}.jsonl"
        ledger_ref = f"{AUDIT_DIR}/{month}.jsonl" if month_file.exists() else AUDIT_DIR
        steps = []
        errors = []
        event_ids = []
        event_types = []
        for event in group:
            event_type = str(event.get("type"))
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            outcome = _audit_outcome(event_type, payload)
            if event_type == "error":
                status = "error"
            elif outcome in UNAVAILABLE_OUTCOMES:
                status = "unknown"
            else:
                status = "ok"
            step = {
                "step": event_type,
                "actor": actor,
                "status": status,
                "tool_calls": [],
                "latency_ms": None,
                "cost": None,
                "evidence_ref": f"{ledger_ref}#{event.get('event_id')}",
                "event_id": event.get("event_id"),
                "seq": event.get("seq"),
            }
            if outcome is not None:
                step["outcome"] = outcome
            steps.append(step)
            event_ids.append(event.get("event_id"))
            event_types.append(event_type)
            if status == "error":
                errors.append(
                    {
                        "step": event_type,
                        "code": str(payload.get("code") or "audit_error"),
                        "detail": str(payload.get("reason") or payload.get("detail") or event_type),
                    }
                )
        kind = _audit_kind(event_types)
        status = derive_status(steps, errors)
        runs.append(
            build_run(
                run_id=run_identity("audit_ledger", ledger_ref, ts, actor),
                kind=kind,
                actor=actor,
                source="audit_ledger",
                source_ref=ledger_ref,
                started_at=ts,
                ended_at=ts,
                duration_ms=None,
                cost=None,
                status=status,
                steps=steps,
                errors=errors,
                caveats=["derived from audit events only — no timing or cost recorded"],
                extras={"event_ids": event_ids},
            )
        )
    return runs


# -------------------------------------------------------------- agent briefs


def load_briefs(apex_root, as_of):
    folder = Path(apex_root) / BRIEFS_DIR
    briefs = []
    if not folder.exists():
        return briefs
    for path in sorted(folder.glob("*/*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            continue
        brief_date = date_part(doc.get("as_of") or path.stem)
        if brief_date is None or brief_date > as_of:
            continue
        rel = path.relative_to(apex_root).as_posix()
        briefs.append((rel, doc))
    return briefs


def brief_runs(apex_root, as_of):
    runs = []
    for rel, doc in load_briefs(apex_root, as_of):
        workflow = doc.get("workflow") if isinstance(doc.get("workflow"), dict) else {}
        name = workflow.get("name") if isinstance(workflow.get("name"), str) else "decision_cycle"
        actor = f"agent:{name}"
        started_at = str(doc.get("as_of") or rel)
        steps = []
        raw_steps = workflow.get("steps") if isinstance(workflow.get("steps"), list) else []
        for index, raw in enumerate(raw_steps):
            if not isinstance(raw, dict):
                continue
            stopped = bool(raw.get("stopped"))
            steps.append(
                {
                    "step": str(raw.get("step") or f"step_{index}"),
                    "actor": actor,
                    "status": "stopped" if stopped else "ok",
                    "tool_calls": [],
                    "latency_ms": None,
                    "cost": None,
                    "evidence_ref": f"{rel}#workflow.steps[{index}]",
                }
            )
        if not steps:
            steps.append(
                {
                    "step": name,
                    "actor": actor,
                    "status": "ok",
                    "tool_calls": [],
                    "latency_ms": None,
                    "cost": None,
                    "evidence_ref": rel,
                }
            )
        status = derive_status(steps)
        if doc.get("available") is False:
            status = "unknown"
        meta = workflow.get("review_meta") if isinstance(workflow.get("review_meta"), dict) else {}
        extras = {
            "attributes": {
                "instrument": doc.get("instrument"),
                "decision": doc.get("decision"),
                "reason": doc.get("reason"),
                "workflow": name,
                "runtime": meta.get("runtime"),
            },
        }
        runs.append(
            build_run(
                run_id=run_identity("agent_brief", rel, started_at, actor),
                kind="agent_brief",
                actor=actor,
                source="agent_brief",
                source_ref=rel,
                started_at=started_at,
                ended_at=None,
                duration_ms=None,
                cost=None,
                status=status,
                steps=steps,
                errors=[],
                caveats=["derived from agent decision brief — no timing or cost recorded"],
                extras=extras,
            )
        )
    return runs


# ------------------------------------------------------------------- run feed


def feed_runs(path, as_of, feed_ref=None):
    feed_path = Path(path)
    if not feed_path.exists():
        raise TraceError(f"run feed not found: {feed_path}")
    try:
        lines = feed_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise TraceError(f"run feed unreadable: {feed_path} ({exc})") from exc
    feed_name = feed_ref or feed_path.name
    runs = []
    for number, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        where = f"{feed_name} line {number}"
        try:
            doc = json.loads(raw)
        except ValueError as exc:
            raise TraceError(f"{where}: not JSON ({exc})") from exc
        if not isinstance(doc, dict):
            raise TraceError(f"{where}: must be a JSON object")
        kind = doc.get("kind")
        if kind not in RUN_KINDS:
            raise TraceError(f"{where}: kind {kind!r} not in {RUN_KINDS}")
        started_at = doc.get("started_at")
        started_dt = parse_ts(started_at)
        if started_dt is None:
            raise TraceError(f"{where}: started_at must be an ISO timestamp")
        if not within_as_of(started_at, as_of):
            continue
        ended_at = doc.get("ended_at")
        if ended_at is not None:
            ended_dt = parse_ts(ended_at)
            if ended_dt is None:
                raise TraceError(f"{where}: ended_at must be an ISO timestamp or null")
            if ended_dt < started_dt:
                raise TraceError(f"{where}: ended_at is before started_at")
        duration_ms = doc.get("duration_ms")
        if duration_ms is not None and (not is_number(duration_ms) or duration_ms < 0):
            raise TraceError(f"{where}: duration_ms must be a non-negative number or null")
        cost = doc.get("cost")
        if cost is not None and (not is_number(cost) or cost < 0):
            raise TraceError(f"{where}: cost must be a non-negative number or null")
        status = doc.get("status", "ok")
        if status not in RUN_STATUSES:
            raise TraceError(f"{where}: status {status!r} not in {RUN_STATUSES}")
        actor = doc.get("actor") if isinstance(doc.get("actor"), str) and doc.get("actor") else "service:agentos"
        evidence = doc.get("evidence_ref") if isinstance(doc.get("evidence_ref"), str) else None

        steps = []
        if isinstance(doc.get("steps"), list) and doc["steps"]:
            for index, raw_step in enumerate(doc["steps"]):
                step = normalise_step(raw_step, actor, where=where, index=index)
                if step.get("evidence_ref") is None:
                    step["evidence_ref"] = f"{feed_name}#line:{number}"
                steps.append(step)
        else:
            steps.append(
                normalise_step(
                    {
                        "step": doc.get("step") or kind,
                        "actor": actor,
                        "status": status,
                        "tool_calls": doc.get("tool_calls") or [],
                        "latency_ms": doc.get("latency_ms"),
                        "cost": cost,
                        "evidence_ref": evidence or f"{feed_name}#line:{number}",
                    },
                    actor,
                    where=where,
                    index=0,
                )
            )
        if isinstance(doc.get("steps"), list) and doc["steps"] and doc.get("tool_calls"):
            steps.append(
                normalise_step(
                    {
                        "step": "tool_calls",
                        "actor": actor,
                        "status": status,
                        "tool_calls": doc["tool_calls"],
                        "evidence_ref": f"{feed_name}#line:{number}",
                    },
                    actor,
                    where=where,
                    index=len(steps),
                )
            )
        errors = []
        for step in steps:
            if step["status"] == "error":
                errors.append({"step": step["step"], "code": "feed_error", "detail": "step failed in run feed"})
        if errors:
            status = "error"
        supplied_id = doc.get("run_id")
        if supplied_id is not None:
            if not isinstance(supplied_id, str) or not RUN_ID_RE.match(supplied_id):
                raise TraceError(f"{where}: run_id must match {RUN_ID_RE.pattern}")
            run_id = supplied_id
        else:
            source_ref = doc.get("source_ref") if isinstance(doc.get("source_ref"), str) and doc.get("source_ref") else feed_name
            run_id = run_identity("run_feed", source_ref, started_at, actor)
        source_ref = doc.get("source_ref") if isinstance(doc.get("source_ref"), str) and doc.get("source_ref") else feed_name
        runs.append(
            build_run(
                run_id=run_id,
                kind=kind,
                actor=actor,
                source="run_feed",
                source_ref=source_ref,
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                cost=cost,
                status=status,
                steps=steps,
                errors=errors,
                caveats=[],
            )
        )
    return runs


# ------------------------------------------------------------------ assemble


def derive_runs(apex_root, as_of, runs_feed=None, audit=None):
    apex_root = Path(apex_root)
    events, report = audit if audit is not None else load_audit(apex_root, as_of)
    runs = []
    runs.extend(audit_runs(apex_root, events, as_of))
    runs.extend(brief_runs(apex_root, as_of))
    if runs_feed:
        runs.extend(feed_runs(runs_feed, as_of))
    unique = {}
    for run in runs:
        run_id = run["run_id"]
        if run_id in unique:
            if canonical_json(unique[run_id]) != canonical_json(run):
                raise TraceConflict(f"conflicting runs for run_id {run_id}")
            continue
        unique[run_id] = run
    return sorted(unique.values(), key=lambda run: (run["started_at"], run["kind"], run["run_id"]))


# -------------------------------------------------------------------- index


def build_index(runs, as_of):
    by_kind = {}
    by_status = {}
    for run in runs:
        by_kind[run["kind"]] = by_kind.get(run["kind"], 0) + 1
        by_status[run["status"]] = by_status.get(run["status"], 0) + 1
    runs_with_latency = sum(1 for run in runs if run["telemetry"]["latency"])
    runs_with_cost = sum(1 for run in runs if run["telemetry"]["cost"])
    tool_calls = sum(run["telemetry"]["tool_calls"] for run in runs)
    telemetry = {
        "latency": "available" if runs_with_latency else "unavailable",
        "cost": "available" if runs_with_cost else "unavailable",
        "tool_calls": tool_calls,
        "runs_with_latency": runs_with_latency,
        "runs_with_cost": runs_with_cost,
    }
    if not runs:
        status = "empty"
    elif runs_with_latency and runs_with_cost:
        status = "available"
    else:
        status = "partial"
    summary = [
        {
            "run_id": run["run_id"],
            "kind": run["kind"],
            "actor": run["actor"],
            "started_at": run["started_at"],
            "status": run["status"],
            "duration_ms": run["duration_ms"],
            "steps": len(run["steps"]),
            "tool_calls": run["telemetry"]["tool_calls"],
        }
        for run in runs
    ]
    payload = {
        "as_of": as_of,
        "status": status,
        "runs": summary,
        "counts": {
            "total": len(runs),
            "by_kind": dict(sorted(by_kind.items())),
            "by_status": dict(sorted(by_status.items())),
        },
        "telemetry": telemetry,
        "spec": SPEC,
        "limits": LIMITS,
    }
    record = stamp(payload, TRACE_INDEX)
    validate(record)
    return record


# ------------------------------------------------------------------- health


def _latest_recon(apex_root, as_of):
    recon_dir = Path(apex_root) / RECON_DIR
    found = []
    if recon_dir.exists():
        for path in sorted(recon_dir.iterdir()):
            if not path.is_file() or not DATE_FILE_RE.match(path.name):
                continue
            day = path.stem
            if day > as_of:
                continue
            doc = read_json(path)
            if isinstance(doc, dict):
                found.append((day, path, doc))
    found.sort(key=lambda item: item[0])
    return found[-1] if found else None


def _latest_account(apex_root, as_of):
    folder = Path(apex_root) / RECON_DIR / "account"
    found = []
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if not path.is_file() or not DATE_FILE_RE.match(path.name):
                continue
            day = path.stem
            if day > as_of:
                continue
            doc = read_json(path)
            if isinstance(doc, dict):
                found.append((day, path, doc))
    found.sort(key=lambda item: item[0])
    return found[-1] if found else None


def _state_at(apex_root, relative, as_of):
    doc = read_json(Path(apex_root) / relative)
    if not isinstance(doc, dict):
        return None
    if not within_as_of(doc.get("as_of"), as_of):
        return None
    return doc


def _latest_eval(apex_root, as_of):
    folder = Path(apex_root) / EVAL_DIR
    found = []
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if not path.is_file() or not DATE_FILE_RE.match(path.name):
                continue
            day = path.stem
            if day > as_of:
                continue
            doc = read_json(path)
            if isinstance(doc, dict):
                found.append((day, path, doc))
    found.sort(key=lambda item: item[0])
    return found[-1] if found else None


def _cost_ledger_count(apex_root, as_of):
    folder = Path(apex_root) / COST_LEDGER_DIR
    count = 0
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if not path.is_file() or not MONTH_FILE_RE.match(path.name):
                continue
            if path.name[:7] > as_of[:7]:
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            count += sum(1 for line in lines if line.strip())
    return count


def _broker_check(recon, account):
    if recon is not None:
        day, _path, doc = recon
        details = doc.get("account") if isinstance(doc.get("account"), dict) else {}
        available = details.get("available")
        connected = details.get("connected")
        source = details.get("source")
        if available and connected:
            return {
                "name": "broker_available",
                "status": "pass",
                "detail": f"reconciliation {day} status={doc.get('status')} broker={source} connected",
            }
        if available is False or connected is False:
            return {
                "name": "broker_available",
                "status": "fail",
                "detail": f"reconciliation {day} status={doc.get('status')} broker unavailable",
            }
    if account is not None:
        day, _path, doc = account
        if doc.get("available") and doc.get("connected"):
            return {
                "name": "broker_available",
                "status": "pass",
                "detail": f"account snapshot {day} source={doc.get('source')} connected",
            }
    return {
        "name": "broker_available",
        "status": "unavailable",
        "detail": "no reconciliation or account snapshot <= as_of",
    }


def _mode_check(doc):
    if not isinstance(doc, dict) or doc.get("available") is False:
        return {
            "name": "mode",
            "status": "unavailable",
            "detail": "mode state missing or unavailable — fail-closed default paper",
        }
    mode = doc.get("mode")
    if mode == "paper":
        return {
            "name": "mode",
            "status": "pass",
            "detail": f"mode=paper live_allowed={doc.get('live_allowed')} manual_approval_required={doc.get('manual_approval_required')}",
        }
    if mode in ("micro_live", "live"):
        arm = doc.get("arm") if isinstance(doc.get("arm"), dict) else {}
        return {
            "name": "mode",
            "status": "warn",
            "detail": f"mode={mode} live_allowed={doc.get('live_allowed')} armed={arm.get('armed')}",
        }
    return {"name": "mode", "status": "unavailable", "detail": f"unknown mode {mode!r}"}


def _kill_check(doc):
    if not isinstance(doc, dict) or doc.get("available") is False:
        return {"name": "kill_switch", "status": "unavailable", "detail": "kill switch state missing or unavailable"}
    if doc.get("armed"):
        return {
            "name": "kill_switch",
            "status": "fail",
            "detail": f"armed trigger={doc.get('trigger')} armed_at={doc.get('armed_at')}",
        }
    if doc.get("status") == "clear":
        return {
            "name": "kill_switch",
            "status": "pass",
            "detail": f"status=clear armed=False sequence={doc.get('sequence')}",
        }
    return {
        "name": "kill_switch",
        "status": "warn",
        "detail": f"status={doc.get('status')} armed={doc.get('armed')}",
    }


def build_health(apex_root, as_of, runs, audit_report, audit_events, feed_supplied=False):
    apex_root = Path(apex_root)
    sources = []
    checks = []

    scoped_events = events_as_of(audit_events, as_of)
    audit_ts = [event.get("ts") for event in scoped_events if isinstance(event.get("ts"), str)]
    audit_last = max(audit_ts) if audit_ts else None

    # --- audit ledger
    if not audit_report.get("available"):
        audit_check = {"name": "audit_chain", "status": "unavailable", "detail": audit_report.get("reason") or "audit ledger missing"}
        audit_source_status = "unavailable"
    elif audit_report.get("ok"):
        first = audit_report.get("first_seq")
        last = audit_report.get("last_seq")
        head = str(audit_report.get("head_hash") or "")[:12]
        audit_check = {
            "name": "audit_chain",
            "status": "pass",
            "detail": f"{audit_report.get('events', 0)} events, seq {first}..{last}, head {head}",
        }
        audit_source_status = "pass"
    else:
        problems = audit_report.get("problems") or []
        first_problem = problems[0].get("code") if problems else "unknown"
        audit_check = {
            "name": "audit_chain",
            "status": "fail",
            "detail": f"{len(problems)} problem(s); first {first_problem}",
        }
        audit_source_status = "fail"
    checks.append(audit_check)
    sources.append(
        {
            "name": "audit_ledger",
            "available": bool(audit_report.get("available")),
            "last_event_at": audit_last,
            "status": audit_source_status,
            "detail": f"{len(scoped_events)} event(s) <= as_of",
        }
    )

    # --- trace coverage of audit events
    covered = set()
    for run in runs:
        for step in run["steps"]:
            event_id = step.get("event_id")
            if isinstance(event_id, str) and event_id:
                covered.add(event_id)
    ledger_ids = [event.get("event_id") for event in scoped_events if isinstance(event.get("event_id"), str)]
    if not audit_report.get("available"):
        checks.append({"name": "trace_coverage", "status": "unavailable", "detail": "audit ledger unavailable"})
    elif not ledger_ids:
        checks.append({"name": "trace_coverage", "status": "unavailable", "detail": "no audit events <= as_of"})
    else:
        missing = [event_id for event_id in ledger_ids if event_id not in covered]
        if missing:
            checks.append(
                {
                    "name": "trace_coverage",
                    "status": "fail",
                    "detail": f"{len(missing)} of {len(ledger_ids)} audit events have no trace step",
                }
            )
        else:
            checks.append(
                {
                    "name": "trace_coverage",
                    "status": "pass",
                    "detail": f"{len(ledger_ids)}/{len(ledger_ids)} audit events have a trace step",
                }
            )

    # --- agent briefs
    briefs = load_briefs(apex_root, as_of)
    brief_dates = [date_part(doc.get("as_of") or rel) for rel, doc in briefs]
    brief_last = max((value for value in brief_dates if value), default=None)
    sources.append(
        {
            "name": "agent_briefs",
            "available": bool(briefs),
            "last_event_at": brief_last,
            "status": "available" if briefs else "unavailable",
            "detail": f"{len(briefs)} decision brief(s) <= as_of",
        }
    )

    # --- reconciliation + account snapshot
    recon = _latest_recon(apex_root, as_of)
    account = _latest_account(apex_root, as_of)
    if recon is not None:
        day, _path, doc = recon
        account_block = doc.get("account") if isinstance(doc.get("account"), dict) else {}
        recon_last = account_block.get("as_of") if isinstance(account_block.get("as_of"), str) else day
        sources.append(
            {
                "name": "reconciliation",
                "available": bool(doc.get("available", True)),
                "last_event_at": recon_last,
                "status": str(doc.get("status") or "unknown"),
                "detail": f"recon {day} status={doc.get('status')} mismatches={doc.get('mismatch_count')}",
            }
        )
    else:
        sources.append(
            {
                "name": "reconciliation",
                "available": False,
                "last_event_at": None,
                "status": "unavailable",
                "detail": "no reconciliation record <= as_of",
            }
        )
    if account is not None:
        day, _path, doc = account
        sources.append(
            {
                "name": "account_snapshot",
                "available": bool(doc.get("available")),
                "last_event_at": str(doc.get("as_of")) if doc.get("as_of") else day,
                "status": "available" if doc.get("available") and doc.get("connected") else "unavailable",
                "detail": f"source={doc.get('source')} equity={doc.get('equity')} {doc.get('currency') or ''}".strip(),
            }
        )
    else:
        sources.append(
            {
                "name": "account_snapshot",
                "available": False,
                "last_event_at": None,
                "status": "unavailable",
                "detail": "no account snapshot <= as_of",
            }
        )
    checks.append(_broker_check(recon, account))

    # --- mode gate
    mode_doc = _state_at(apex_root, MODE_PATH, as_of)
    checks.append(_mode_check(mode_doc))
    sources.append(
        {
            "name": "mode_gate",
            "available": mode_doc is not None,
            "last_event_at": mode_doc.get("as_of") if mode_doc else None,
            "status": str(mode_doc.get("mode")) if mode_doc else "unavailable",
            "detail": f"mode={mode_doc.get('mode')} live_allowed={mode_doc.get('live_allowed')}" if mode_doc else "mode state missing or after as_of",
        }
    )

    # --- kill switch
    kill_doc = _state_at(apex_root, KILL_PATH, as_of)
    checks.append(_kill_check(kill_doc))
    sources.append(
        {
            "name": "kill_switch",
            "available": kill_doc is not None,
            "last_event_at": kill_doc.get("as_of") if kill_doc else None,
            "status": str(kill_doc.get("status")) if kill_doc else "unavailable",
            "detail": f"status={kill_doc.get('status')} armed={kill_doc.get('armed')} sequence={kill_doc.get('sequence')}" if kill_doc else "kill switch state missing or after as_of",
        }
    )

    # --- eval runs
    evaluation = _latest_eval(apex_root, as_of)
    if evaluation is not None:
        day, _path, doc = evaluation
        has_timing = any(key in doc for key in ("latency", "cost", "duration_ms"))
        sources.append(
            {
                "name": "eval_runs",
                "available": True,
                "last_event_at": str(doc.get("as_of") or day),
                "status": "available",
                "detail": f"eval run {day} present" + ("" if has_timing else ", no latency/cost fields"),
            }
        )
    else:
        sources.append(
            {
                "name": "eval_runs",
                "available": False,
                "last_event_at": None,
                "status": "unavailable",
                "detail": "no eval run <= as_of",
            }
        )

    # --- cost ledger
    ledger_count = _cost_ledger_count(apex_root, as_of)
    sources.append(
        {
            "name": "cost_ledger",
            "available": ledger_count > 0,
            "last_event_at": None,
            "status": "available" if ledger_count > 0 else "unavailable",
            "detail": f"{ledger_count} cost ledger record(s)",
        }
    )

    # --- telemetry checks
    runs_with_latency = sum(1 for run in runs if run["telemetry"]["latency"])
    runs_with_cost = sum(1 for run in runs if run["telemetry"]["cost"])
    tool_calls = sum(run["telemetry"]["tool_calls"] for run in runs)
    checks.append(
        {
            "name": "latency_available",
            "status": "pass" if runs_with_latency else "unavailable",
            "detail": f"{runs_with_latency} of {len(runs)} run(s) carry duration_ms/latency_ms"
            if runs
            else "no runs and no timing record",
        }
    )
    checks.append(
        {
            "name": "cost_available",
            "status": "pass" if runs_with_cost else "unavailable",
            "detail": f"{runs_with_cost} of {len(runs)} run(s) carry a cost value"
            if runs
            else "no runs and no cost record",
        }
    )

    # --- scheduler
    scheduled = [run for run in runs if run["kind"] == "schedule"]
    checks.append(
        {
            "name": "scheduler",
            "status": "pass" if scheduled else "unavailable",
            "detail": f"{len(scheduled)} schedule-kind run(s)" if scheduled else "no schedule-kind run in feed or ledger",
        }
    )
    sources.append(
        {
            "name": "scheduler",
            "available": bool(scheduled),
            "last_event_at": max((run["started_at"] for run in scheduled), default=None),
            "status": "available" if scheduled else "unavailable",
            "detail": f"{len(scheduled)} schedule-kind run(s)",
        }
    )
    sources.append(
        {
            "name": "run_feed",
            "available": bool(feed_supplied),
            "last_event_at": None,
            "status": "available" if feed_supplied else "unavailable",
            "detail": "run feed supplied" if feed_supplied else "no --runs feed supplied",
        }
    )

    # --- overall status
    candidates = []
    for value in [audit_last, brief_last]:
        if value:
            candidates.append((parse_ts(value), value))
    if mode_doc and isinstance(mode_doc.get("as_of"), str):
        candidates.append((parse_ts(mode_doc["as_of"]), mode_doc["as_of"]))
    if kill_doc and isinstance(kill_doc.get("as_of"), str):
        candidates.append((parse_ts(kill_doc["as_of"]), kill_doc["as_of"]))
    if recon:
        candidates.append((parse_ts(recon[0]), recon[0]))
    if evaluation:
        candidates.append((parse_ts(evaluation[0]), evaluation[0]))
    candidates = [item for item in candidates if item[0] is not None]
    last_event_at = max(candidates, key=lambda item: item[0])[1] if candidates else None

    failed_checks = [check for check in checks if check["status"] != "pass"]
    if not runs:
        status = "unavailable"
        reason = "no trace runs from audit ledger, agent briefs or run feed"
    elif not failed_checks:
        status = "available"
        reason = None
    else:
        status = "partial"
        reason = "; ".join(f"{check['name']}: {check['status']}" for check in failed_checks)

    payload = {
        "as_of": as_of,
        "status": status,
        "sources_checked": sources,
        "checks": checks,
        "last_event_at": last_event_at,
        "reason": reason,
        "spec": SPEC,
        "limits": LIMITS,
    }
    record = stamp(payload, OBS_HEALTH)
    validate(record)
    return record


# ------------------------------------------------------------------- writing


def write_run(out_root, record):
    target = Path(out_root) / "tracing" / "runs" / f"{record['run_id']}.json"
    if target.exists():
        existing = read_json(target)
        if existing is None:
            raise TraceConflict(f"existing trace unreadable: {target}")
        if canonical_json(existing) == canonical_json(record):
            return {"written": False, "duplicate": True, "path": str(target)}
        raise TraceConflict(f"trace conflict for {record['run_id']}: existing record differs ({target})")
    validate(record)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return {"written": True, "duplicate": False, "path": str(target)}


def write_index(out_root, record):
    validate(record)
    target = Path(out_root) / "tracing" / "index.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return target


def write_health(out_root, record):
    validate(record)
    target = Path(out_root) / "observability" / "health" / f"{record['as_of']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return target


def default_as_of(apex_root):
    """Latest date present in any input — deterministic, never wall clock."""
    apex_root = Path(apex_root)
    days = []
    audit_dir = apex_root / AUDIT_DIR
    if audit_dir.exists():
        try:
            for event in read_events(audit_dir):
                day = date_part(event.get("ts"))
                if day:
                    days.append(day)
        except AuditError:
            pass
    briefs = apex_root / BRIEFS_DIR
    if briefs.exists():
        for path in briefs.glob("*/*.json"):
            doc = read_json(path)
            if isinstance(doc, dict):
                day = date_part(doc.get("as_of") or path.stem)
                if day:
                    days.append(day)
    for relative in (RECON_DIR, EVAL_DIR, RECON_DIR + "/account"):
        folder = apex_root / relative
        if folder.exists():
            for path in folder.iterdir():
                if path.is_file() and DATE_FILE_RE.match(path.name):
                    days.append(path.stem)
    for relative in (MODE_PATH, KILL_PATH):
        doc = read_json(apex_root / relative)
        if isinstance(doc, dict):
            day = date_part(doc.get("as_of"))
            if day:
                days.append(day)
    return max(days) if days else None


def run_tracing(apex_root, as_of, write=True, out_root=None, runs_feed=None):
    apex_root = Path(apex_root)
    as_of_day = date_part(as_of)
    if as_of_day is None:
        raise TraceError(f"as_of must be YYYY-MM-DD or an ISO timestamp, got {as_of!r}")
    out = Path(out_root) if out_root else apex_root / COMPONENT_DIR

    audit_events, audit_report = load_audit(apex_root, as_of_day)
    runs = derive_runs(apex_root, as_of_day, runs_feed=runs_feed, audit=(audit_events, audit_report))
    index = build_index(runs, as_of_day)
    health = build_health(apex_root, as_of_day, runs, audit_report, audit_events, feed_supplied=bool(runs_feed))

    written = 0
    duplicates = 0
    run_paths = []
    if write:
        for run in runs:
            outcome = write_run(out, run)
            run_paths.append(outcome["path"])
            written += 1 if outcome["written"] else 0
            duplicates += 1 if outcome["duplicate"] else 0
        write_index(out, index)
        write_health(out, health)

    return {
        "as_of": as_of_day,
        "runs": runs,
        "index": index,
        "health": health,
        "written": written,
        "duplicates": duplicates,
        "run_paths": run_paths,
        "index_path": str(out / "tracing" / "index.json") if write else None,
        "health_path": str(out / "observability" / "health" / f"{as_of_day}.json") if write else None,
        "audit_report": audit_report,
    }
