"""Incident and postmortem log (10.05).

Contract: apex/10_governance/05_incident_log/CONTEXT.md

Pure Python, stdlib only, deterministic. This component records operational and
safety incidents and their postmortems. It answers one question:

    "what broke, when was it detected, how long until it was fixed, and what
     changed so it does not happen again?"

Rules that never bend:

    append-only records    incidents/<incident_id>.json and
                           incidents/<incident_id>.postmortem.json are
                           create-only; a correction is a new record, and a
                           differing collision is refused (exit 1)
    human review           a postmortem's reviewed_by must be a human actor;
                           llm / agent / service / broker actors are rejected
    no invented metrics    mttd / mttr / recurrence stay null whenever the data
                           is absent
    no incident invention  automatic detection only fires on named evidence:
                           kill switch tripped, reconciliation mismatch,
                           non-baseline mode change, audit error
    expected states        recon no_book / unavailable and the null -> paper
                           baseline mode change are normal, never incidents
    advisory only          the log records and recommends; it never trips the
                           kill switch, changes mode or mutates Layer 08
    no look-ahead          only inputs dated <= as_of are read; the wall clock
                           never enters a decision
    blameless             postmortems carry facts and actions, not blame
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date as _date
from datetime import datetime, timedelta, timezone
from pathlib import Path

from records import INCIDENT_INDEX, INCIDENT_POSTMORTEM, INCIDENT_RECORD, stamp, validate

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import AuditError, read_events  # noqa: E402

UTC = timezone.utc

AUDIT_DIR = "08_risk_execution/10_audit/audit"
KILL_PATH = "08_risk_execution/08_kill_switch/state/kill_switch.json"
MODE_PATH = "08_risk_execution/09_mode_gate/state/mode.json"
RECON_DIR = "08_risk_execution/07_position_reconciliation/recon"
HEALTH_DIR = "10_governance/06_observability_tracing/observability/health"
DRIFT_DIR = "09_learning_eval/04_drift_detection/alerts"
COMPONENT_DIR = "10_governance/05_incident_log"

SEVERITIES = ("sev1", "sev2", "sev3", "sev4")
SEVERITY_ORDER = {"sev1": 1, "sev2": 2, "sev3": 3, "sev4": 4}
KINDS = (
    "kill_switch",
    "recon_mismatch",
    "broker_unavailable",
    "feed_outage",
    "execution_anomaly",
    "error_spike",
    "security",
    "manual",
)
STATUSES = ("open", "contained", "resolved", "closed")
POSTMORTEM_REQUIRED_SEVERITIES = ("sev1", "sev2")
ACTION_ITEM_STATUSES = ("open", "in_progress", "done", "cancelled")
RECURRENCE_WINDOW_DAYS = 30
LIVE_MODES = ("micro_live", "live")

NON_HUMAN_ACTORS = (
    "llm",
    "agent",
    "service",
    "broker",
    "auto",
    "system",
    "bot",
    "strategy",
    "capy",
    "particle",
    "model",
)
_ACTOR_BOUNDARY = (":", "/", "@", "-", "_", ".", " ")

DATE_FILE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")

DETECTION_RULES = {
    "kill_switch": "kill_switch.state armed=true or status=armed or trigger present -> sev1 kill_switch",
    "recon_mismatch": "recon/<date>.json status=mismatch -> sev2 recon_mismatch; clean/no_book/unavailable are expected states",
    "mode_change": "audit mode_change where not (from is null and to is paper) -> execution_anomaly; sev2 when to is a live mode, else sev4",
    "audit_error": "audit event type=error -> sev3 error_spike",
    "advisory_only": "drift alerts and observability health are read for context only; they never auto-open an incident",
}

SEVERITY_RULES = {
    "sev1": "live orders/positions affected or kill-switch trip",
    "sev2": "reconciliation mismatch, broker unavailable, or a transition into a live mode",
    "sev3": "feed degraded / advisory escalated / audit error",
    "sev4": "minor operational change",
}

SPEC = {
    "component": "10.05_incident_log",
    "severities": list(SEVERITIES),
    "kinds": list(KINDS),
    "statuses": list(STATUSES),
    "action_item_statuses": list(ACTION_ITEM_STATUSES),
    "postmortem_required_severities": list(POSTMORTEM_REQUIRED_SEVERITIES),
    "incident_id": "inc-<sha256(detected_at|kind|source_ref)[:16]>",
    "detection_rules": DETECTION_RULES,
    "severity_rules": SEVERITY_RULES,
    "metrics": {
        "mttd": "detected_at - first_signal_at, only when first_signal_at is recorded",
        "mttr": "resolution.at - opened_at for resolved/closed incidents with a resolution",
        "recurrence": "same kind within 30 days",
    },
    "postmortem": {
        "reviewed_by": "must be a human actor (llm/agent/service/broker rejected)",
        "action_items": "non-empty; each item needs item, owner, status",
        "immutable": "written as a separate file; the incident record is never mutated",
    },
    "writes": {
        "incident": "incidents/<incident_id>.json",
        "postmortem": "incidents/<incident_id>.postmortem.json",
        "index": "incidents/index.json",
    },
    "schemas": [INCIDENT_RECORD, INCIDENT_POSTMORTEM, INCIDENT_INDEX],
    "advisory_only": "records and reports; never trips the kill switch or changes mode",
    "blameless": "postmortems carry facts and actions, never person blame",
}

LIMITS = {
    "no_incident_invention": "automatic detection only fires on the named evidence rules; recon no_book/unavailable and the null -> paper baseline mode change are expected states, not incidents",
    "advisory_only": "the incident log records and recommends only; kill switch, mode gate and reconciliation stay in Layer 08",
    "immutable_records": "incident and postmortem files are create-only; a differing record for the same id is a conflict (exit 1)",
    "human_review": "postmortem.reviewed_by must be a human actor — an LLM, agent, service or broker id is rejected",
    "postmortem_required": "sev1/sev2 incidents carry postmortem_required=true; the index lists them in postmortem_due until a postmortem exists",
    "metrics_honest": "mttd, mttr and recurrence stay null whenever the input data is absent; no number is invented",
    "no_look_ahead": "only evidence dated <= as_of is read; future feed items and sources are ignored",
    "no_wall_clock": "as_of comes from --date; no wall clock enters detection, ids or metrics",
    "blameless": "postmortems record facts and actions, not blame",
    "dedupe": "same incident_id with the same canonical content is a duplicate skip",
}


class IncidentError(RuntimeError):
    """Raised when a source cannot be trusted or an immutable record conflicts."""


class IncidentConflict(IncidentError):
    """Raised when an existing immutable record differs from the one being written."""


class IncidentFeedError(IncidentError):
    """Raised when a --incident / --postmortem feed is unusable."""


# ------------------------------------------------------------------ primitives


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def digest16(text):
    return sha256_hex(text)[:16]


def date_part(value):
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


def within_as_of(value, as_of):
    day = date_part(value)
    return day is not None and day <= as_of


def seconds_between(start, end):
    return (end - start).total_seconds()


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


def incident_id_for(detected_at, kind, source_ref):
    key = "|".join((str(detected_at), str(kind), "" if source_ref is None else str(source_ref)))
    return "inc-" + digest16(key)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _require_json(path, label):
    target = Path(path)
    if not target.exists():
        return None
    doc = read_json(target)
    if not isinstance(doc, dict):
        raise IncidentError(f"{label} unreadable: {target}")
    return doc


def _rel(apex_root, path):
    try:
        return Path(path).resolve().relative_to(Path(apex_root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


# --------------------------------------------------------------- loading feeds


def load_feed_items(path, label):
    """Read a JSON / JSONL feed. Raises IncidentFeedError for unusable input."""
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise IncidentFeedError(f"--{label} feed not found: {source}")
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise IncidentFeedError(f"--{label} feed unreadable: {exc}") from exc
    stripped = text.strip()
    if not stripped:
        return []
    try:
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, list) else [parsed]
        if stripped.startswith("{"):
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                for key in ("items", "incidents", "postmortems"):
                    if isinstance(parsed.get(key), list):
                        return parsed[key]
            return [parsed]
        return [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        raise IncidentFeedError(f"--{label} feed unreadable: {exc}") from exc


# --------------------------------------------------------------- source loading


def _kill_doc(apex_root, as_of):
    doc = _require_json(Path(apex_root) / KILL_PATH, "kill switch state")
    if doc is None:
        return None
    day = date_part(doc.get("as_of"))
    if day is not None and day > as_of:
        return None
    return doc


def _mode_doc(apex_root, as_of):
    doc = _require_json(Path(apex_root) / MODE_PATH, "mode state")
    if doc is None:
        return None
    day = date_part(doc.get("as_of"))
    if day is not None and day > as_of:
        return None
    return doc


def _recon_docs(apex_root, as_of):
    folder = Path(apex_root) / RECON_DIR
    if not folder.exists():
        return []
    docs = []
    for path in sorted(folder.glob("????-??-??.json")):
        if not DATE_FILE_RE.match(path.name):
            continue
        day = date_part(path.stem)
        if day is None or day > as_of:
            continue
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise IncidentError(f"reconciliation unreadable: {path.name}")
        docs.append((_rel(apex_root, path), doc))
    return docs


def _audit_events(apex_root, as_of):
    audit_dir = Path(apex_root) / AUDIT_DIR
    if not audit_dir.exists():
        return []
    try:
        events = read_events(audit_dir)
    except AuditError as exc:
        raise IncidentError(f"audit ledger unreadable: {exc}") from exc
    return [event for event in events if isinstance(event, dict) and within_as_of(event.get("ts"), as_of)]


def _health_docs(apex_root, as_of):
    folder = Path(apex_root) / HEALTH_DIR
    if not folder.exists():
        return []
    docs = []
    for path in sorted(folder.glob("????-??-??.json")):
        if not DATE_FILE_RE.match(path.name):
            continue
        day = date_part(path.stem)
        if day is None or day > as_of:
            continue
        doc = _require_json(path, "observability health")
        if doc is not None:
            docs.append((_rel(apex_root, path), doc))
    return docs


def _drift_alerts(apex_root, as_of):
    folder = Path(apex_root) / DRIFT_DIR
    if not folder.exists():
        return []
    alerts = []
    for path in sorted(folder.glob("????-??-??.jsonl")):
        day = date_part(path.stem)
        if day is None or day > as_of:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise IncidentError(f"drift alerts unreadable: {path.name}: {exc}") from exc
        for line in lines:
            if not line.strip():
                continue
            try:
                alert = json.loads(line)
            except ValueError as exc:
                raise IncidentError(f"drift alert unreadable: {path.name}: {exc}") from exc
            if isinstance(alert, dict) and within_as_of(alert.get("as_of") or path.stem, as_of):
                alerts.append(alert)
    return alerts


def load_sources(apex_root, as_of):
    apex_root = Path(apex_root)
    kill = _kill_doc(apex_root, as_of)
    mode = _mode_doc(apex_root, as_of)
    recons = _recon_docs(apex_root, as_of)
    events = _audit_events(apex_root, as_of)
    health = _health_docs(apex_root, as_of)
    drift = _drift_alerts(apex_root, as_of)
    return {
        "kill": kill,
        "mode": mode,
        "recons": recons,
        "events": events,
        "health": health,
        "drift": drift,
    }


# --------------------------------------------------------------- auto detection


def _audit_ref(event):
    month = (date_part(event.get("ts")) or "")[:7]
    return f"{AUDIT_DIR}/{month}.jsonl#{event.get('event_id')}"


def _audit_timeline_entry(event, step=None):
    entry = {
        "ts": event.get("ts"),
        "event": step or str(event.get("type") or "audit_event"),
        "actor": str(event.get("actor") or "service:unknown"),
        "audit_event_id": event.get("event_id"),
        "ref": _audit_ref(event),
    }
    return entry


def _build_incident(fields, as_of):
    payload = {
        "incident_id": fields["incident_id"],
        "detected_at": fields["detected_at"],
        "opened_at": fields["opened_at"],
        "severity": fields["severity"],
        "kind": fields["kind"],
        "status": fields["status"],
        "source": fields["source"],
        "source_ref": fields.get("source_ref"),
        "affected": fields["affected"],
        "summary": fields["summary"],
        "timeline": fields["timeline"],
        "containment": fields.get("containment"),
        "resolution": fields.get("resolution"),
        "postmortem_required": bool(fields["postmortem_required"]),
        "recurrence_of": fields.get("recurrence_of"),
    }
    if fields.get("first_signal_at") is not None:
        payload["first_signal_at"] = fields["first_signal_at"]
    record = stamp(payload, INCIDENT_RECORD)
    validate(record)
    return record


def detect_kill_switch(kill, events, as_of):
    if not isinstance(kill, dict):
        return []
    armed = bool(kill.get("armed")) or kill.get("status") == "armed" or bool(kill.get("trigger"))
    if not armed:
        return []
    detected_at = kill.get("armed_at") or kill.get("as_of")
    if parse_ts(detected_at) is None or not within_as_of(detected_at, as_of):
        return []
    trigger = kill.get("trigger")
    trigger_text = trigger if isinstance(trigger, str) else canonical_json(trigger)
    sequence = kill.get("sequence")
    source_ref = f"{KILL_PATH}#sequence={sequence}" if sequence is not None else KILL_PATH
    actor = kill.get("actor") if isinstance(kill.get("actor"), str) else "service:kill_switch"
    timeline = [
        {
            "ts": detected_at,
            "event": "kill_switch_tripped",
            "actor": actor,
            "trigger": trigger_text,
            "sequence": sequence,
        }
    ]
    for event in events:
        if event.get("type") == "kill_switch_armed" and within_as_of(event.get("ts"), as_of):
            timeline.append(_audit_timeline_entry(event))
    timeline.sort(key=lambda item: (str(item.get("ts")), str(item.get("event"))))
    fields = {
        "incident_id": incident_id_for(detected_at, "kill_switch", source_ref),
        "detected_at": detected_at,
        "opened_at": detected_at,
        "first_signal_at": detected_at,
        "severity": "sev1",
        "kind": "kill_switch",
        "status": "open",
        "source": "kill_switch",
        "source_ref": source_ref,
        "affected": {
            "instruments": [],
            "layers": ["08_risk_execution/08_kill_switch"],
            "actors": sorted({actor}),
        },
        "summary": f"kill switch tripped ({trigger_text})",
        "timeline": timeline,
        "containment": None,
        "resolution": None,
        "postmortem_required": True,
        "recurrence_of": None,
    }
    return [_build_incident(fields, as_of)]


def detect_recon_mismatch(recons, events, as_of):
    found = []
    for rel, doc in recons:
        if doc.get("status") != "mismatch":
            continue
        detected_at = doc.get("as_of") or rel.rsplit("/", 1)[-1].replace(".json", "")
        if parse_ts(detected_at) is None or not within_as_of(detected_at, as_of):
            continue
        source_ref = f"{rel}#mismatch"
        mismatch_count = doc.get("mismatch_count")
        instruments = []
        for item in doc.get("mismatches") or []:
            if isinstance(item, dict) and isinstance(item.get("instrument"), str):
                instruments.append(item["instrument"])
        day = date_part(detected_at)
        timeline = [
            {
                "ts": detected_at,
                "event": "reconciliation_mismatch",
                "actor": "service:position_reconciliation",
                "mismatch_count": mismatch_count,
            }
        ]
        for event in events:
            payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
            if (
                event.get("type") == "reconciliation"
                and date_part(event.get("ts")) == day
                and payload.get("status") == "mismatch"
            ):
                timeline.append(_audit_timeline_entry(event))
        timeline.sort(key=lambda item: (str(item.get("ts")), str(item.get("event"))))
        fields = {
            "incident_id": incident_id_for(detected_at, "recon_mismatch", source_ref),
            "detected_at": detected_at,
            "opened_at": detected_at,
            "first_signal_at": detected_at,
            "severity": "sev2",
            "kind": "recon_mismatch",
            "status": "open",
            "source": "reconciliation",
            "source_ref": source_ref,
            "affected": {
                "instruments": sorted(set(instruments)),
                "layers": ["08_risk_execution/07_position_reconciliation"],
                "actors": ["service:position_reconciliation"],
            },
            "summary": f"reconciliation mismatch on {day}: {mismatch_count} mismatch(es)",
            "timeline": timeline,
            "containment": None,
            "resolution": None,
            "postmortem_required": True,
            "recurrence_of": None,
        }
        found.append(_build_incident(fields, as_of))
    return found


def detect_mode_change(events, as_of):
    found = []
    for event in events:
        if event.get("type") != "mode_change":
            continue
        if not within_as_of(event.get("ts"), as_of):
            continue
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        previous = payload.get("from")
        current = payload.get("to")
        if previous is None and current == "paper":
            continue
        if previous == current:
            continue
        ts = event.get("ts")
        if parse_ts(ts) is None:
            continue
        severity = "sev2" if current in LIVE_MODES else "sev4"
        source_ref = _audit_ref(event)
        fields = {
            "incident_id": incident_id_for(ts, "execution_anomaly", source_ref),
            "detected_at": ts,
            "opened_at": ts,
            "first_signal_at": ts,
            "severity": severity,
            "kind": "execution_anomaly",
            "status": "open",
            "source": "audit_ledger",
            "source_ref": source_ref,
            "affected": {
                "instruments": [],
                "layers": ["08_risk_execution/09_mode_gate"],
                "actors": sorted({str(event.get("actor") or "service:mode_gate")}),
            },
            "summary": f"mode change {previous} -> {current}",
            "timeline": [_audit_timeline_entry(event, step="mode_change")],
            "containment": None,
            "resolution": None,
            "postmortem_required": severity in POSTMORTEM_REQUIRED_SEVERITIES,
            "recurrence_of": None,
        }
        found.append(_build_incident(fields, as_of))
    return found


def detect_audit_errors(events, as_of):
    found = []
    for event in events:
        if event.get("type") != "error" or not within_as_of(event.get("ts"), as_of):
            continue
        ts = event.get("ts")
        if parse_ts(ts) is None:
            continue
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        source_ref = _audit_ref(event)
        summary = str(payload.get("reason") or payload.get("detail") or "audit error event")
        fields = {
            "incident_id": incident_id_for(ts, "error_spike", source_ref),
            "detected_at": ts,
            "opened_at": ts,
            "first_signal_at": ts,
            "severity": "sev3",
            "kind": "error_spike",
            "status": "open",
            "source": "audit_ledger",
            "source_ref": source_ref,
            "affected": {
                "instruments": [],
                "layers": [],
                "actors": sorted({str(event.get("actor") or "service:unknown")}),
            },
            "summary": summary,
            "timeline": [_audit_timeline_entry(event, step="audit_error")],
            "containment": None,
            "resolution": None,
            "postmortem_required": False,
            "recurrence_of": None,
        }
        found.append(_build_incident(fields, as_of))
    return found


def detect_incidents(sources, as_of):
    found = []
    found.extend(detect_kill_switch(sources["kill"], sources["events"], as_of))
    found.extend(detect_recon_mismatch(sources["recons"], sources["events"], as_of))
    found.extend(detect_mode_change(sources["events"], as_of))
    found.extend(detect_audit_errors(sources["events"], as_of))
    return found


# --------------------------------------------------------------- feed normalisers


def _feed_error(message):
    raise IncidentFeedError(message)


def _required_text(item, key):
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        _feed_error(f"incident feed item missing {key}")
    return value.strip()


def _string_list(value, label):
    if value is None:
        return []
    if not isinstance(value, list):
        _feed_error(f"{label} must be a list")
    out = []
    for item in value:
        if isinstance(item, (dict, list)):
            out.append(canonical_json(item))
        elif item is not None:
            out.append(str(item))
    return sorted(set(out))


def _normalise_affected(raw):
    if raw is None:
        return {"instruments": [], "layers": [], "actors": []}
    if not isinstance(raw, dict):
        _feed_error("affected must be an object with instruments/layers/actors")
    return {
        "instruments": _string_list(raw.get("instruments"), "affected.instruments"),
        "layers": _string_list(raw.get("layers"), "affected.layers"),
        "actors": _string_list(raw.get("actors"), "affected.actors"),
    }


def _normalise_event_action(raw, label, as_of, opened_at):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        _feed_error(f"{label} must be an object with action/actor/at")
    action = raw.get("action")
    actor = raw.get("actor")
    at = raw.get("at")
    if not isinstance(action, str) or not action.strip():
        _feed_error(f"{label} missing action")
    if not isinstance(actor, str) or not actor.strip():
        _feed_error(f"{label} missing actor")
    if parse_ts(at) is None:
        _feed_error(f"{label} has invalid at timestamp")
    if not within_as_of(at, as_of):
        _feed_error(f"{label} at is after as_of")
    if parse_ts(opened_at) is not None and parse_ts(at) < parse_ts(opened_at):
        _feed_error(f"{label} at is before opened_at")
    return {"action": action.strip(), "actor": actor.strip(), "at": at}


def _normalise_timeline(raw, detected_at, source, as_of):
    if raw is None:
        return [{"ts": detected_at, "event": "incident_opened", "actor": source}]
    if not isinstance(raw, list):
        _feed_error("timeline must be a list")
    out = []
    for entry in raw:
        if not isinstance(entry, dict):
            _feed_error("timeline entries must be objects")
        ts = entry.get("ts")
        event = entry.get("event")
        actor = entry.get("actor")
        if parse_ts(ts) is None:
            _feed_error("timeline entry has invalid ts")
        if not within_as_of(ts, as_of):
            _feed_error("timeline entry ts is after as_of")
        if not isinstance(event, str) or not event.strip():
            _feed_error("timeline entry missing event")
        if not isinstance(actor, str) or not actor.strip():
            _feed_error("timeline entry missing actor")
        normalised = {"ts": ts, "event": event.strip(), "actor": actor.strip()}
        for extra in ("ref", "audit_event_id"):
            if entry.get(extra) is not None:
                normalised[extra] = str(entry[extra])
        out.append(normalised)
    if not out:
        return [{"ts": detected_at, "event": "incident_opened", "actor": source}]
    return out


def normalise_incident_feed_item(raw, as_of, known_ids=None):
    if not isinstance(raw, dict):
        _feed_error("incident feed item must be an object")
    detected_at = raw.get("detected_at")
    if parse_ts(detected_at) is None:
        _feed_error("incident feed item has invalid detected_at")
    if not within_as_of(detected_at, as_of):
        return None
    opened_at = raw.get("opened_at") or detected_at
    if parse_ts(opened_at) is None:
        _feed_error("incident feed item has invalid opened_at")
    if parse_ts(opened_at) < parse_ts(detected_at):
        _feed_error("opened_at is before detected_at")
    if not within_as_of(opened_at, as_of):
        _feed_error("opened_at is after as_of")

    severity = raw.get("severity")
    if severity not in SEVERITIES:
        _feed_error(f"incident severity must be one of {list(SEVERITIES)}")
    kind = raw.get("kind")
    if kind not in KINDS:
        _feed_error(f"incident kind must be one of {list(KINDS)}")
    status = raw.get("status", "open")
    if status not in STATUSES:
        _feed_error(f"incident status must be one of {list(STATUSES)}")
    source = raw.get("source") or "manual"
    if not isinstance(source, str) or not source.strip():
        _feed_error("incident source must be a non-empty string")
    source = source.strip()
    source_ref = raw.get("source_ref")
    if source_ref is not None and (not isinstance(source_ref, str) or not source_ref.strip()):
        _feed_error("source_ref must be a non-empty string or null")
    source_ref = source_ref.strip() if isinstance(source_ref, str) else None
    summary = raw.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        _feed_error("incident summary must be a non-empty string")

    containment = _normalise_event_action(raw.get("containment"), "containment", as_of, opened_at)
    resolution = _normalise_event_action(raw.get("resolution"), "resolution", as_of, opened_at)
    if status == "contained" and containment is None:
        _feed_error("status contained requires a containment record")
    if status in ("resolved", "closed") and resolution is None:
        _feed_error(f"status {status} requires a resolution record (action, actor, at)")

    postmortem_required = bool(raw.get("postmortem_required", False))
    if severity in POSTMORTEM_REQUIRED_SEVERITIES:
        postmortem_required = True

    first_signal_at = raw.get("first_signal_at")
    if first_signal_at is not None:
        if parse_ts(first_signal_at) is None:
            _feed_error("first_signal_at is not a valid timestamp")
        if not within_as_of(first_signal_at, as_of):
            _feed_error("first_signal_at is after as_of")
        if parse_ts(first_signal_at) > parse_ts(detected_at):
            _feed_error("first_signal_at is after detected_at")

    recurrence_of = raw.get("recurrence_of")
    if recurrence_of is not None:
        if not isinstance(recurrence_of, str) or not recurrence_of.strip():
            _feed_error("recurrence_of must be an incident_id string or null")
        if known_ids is not None and recurrence_of not in known_ids:
            _feed_error(f"recurrence_of references unknown incident {recurrence_of}")
        recurrence_of = recurrence_of.strip()

    expected_id = incident_id_for(detected_at, kind, source_ref)
    incident_id = raw.get("incident_id") or expected_id
    if raw.get("incident_id") is not None and incident_id != expected_id:
        _feed_error("incident_id is derived from detected_at|kind|source_ref; leave it unset or pass the derived id")

    fields = {
        "incident_id": incident_id,
        "detected_at": detected_at,
        "opened_at": opened_at,
        "first_signal_at": first_signal_at,
        "severity": severity,
        "kind": kind,
        "status": status,
        "source": source,
        "source_ref": source_ref,
        "affected": _normalise_affected(raw.get("affected")),
        "summary": summary.strip(),
        "timeline": _normalise_timeline(raw.get("timeline"), detected_at, source, as_of),
        "containment": containment,
        "resolution": resolution,
        "postmortem_required": postmortem_required,
        "recurrence_of": recurrence_of,
    }
    return _build_incident(fields, as_of)


def normalise_postmortem_feed_item(raw, as_of):
    if not isinstance(raw, dict):
        _feed_error("postmortem feed item must be an object")
    incident_id = raw.get("incident_id")
    if not isinstance(incident_id, str) or not incident_id.strip():
        _feed_error("postmortem missing incident_id")
    incident_id = incident_id.strip()
    root_cause = raw.get("root_cause")
    if not isinstance(root_cause, str) or not root_cause.strip():
        _feed_error("postmortem missing root_cause")
    contributing = _string_list(raw.get("contributing"), "contributing")
    what_worked = _string_list(raw.get("what_worked"), "what_worked")
    reviewed_by = raw.get("reviewed_by")
    if not isinstance(reviewed_by, str) or not reviewed_by.strip():
        _feed_error("postmortem missing reviewed_by")
    if not is_human_actor(reviewed_by):
        _feed_error(f"postmortem reviewed_by must be a human actor, got {reviewed_by!r}")
    reviewed_at = raw.get("reviewed_at")
    if parse_ts(reviewed_at) is None:
        _feed_error("postmortem has invalid reviewed_at")
    if not within_as_of(reviewed_at, as_of):
        return None

    raw_items = raw.get("action_items")
    if not isinstance(raw_items, list) or not raw_items:
        _feed_error("postmortem requires at least one action item")
    action_items = []
    for item in raw_items:
        if not isinstance(item, dict):
            _feed_error("action item must be an object")
        text = item.get("item")
        owner = item.get("owner")
        status = item.get("status")
        due = item.get("due")
        if not isinstance(text, str) or not text.strip():
            _feed_error("action item missing item")
        if not isinstance(owner, str) or not owner.strip():
            _feed_error("action item missing owner")
        if status not in ACTION_ITEM_STATUSES:
            _feed_error(f"action item status must be one of {list(ACTION_ITEM_STATUSES)}")
        if due is not None and (not isinstance(due, str) or parse_ts(due) is None):
            _feed_error("action item due must be a date string or null")
        action_items.append(
            {
                "item": text.strip(),
                "owner": owner.strip(),
                "due": due,
                "status": status,
            }
        )

    payload = {
        "incident_id": incident_id,
        "root_cause": root_cause.strip(),
        "contributing": contributing,
        "what_worked": what_worked,
        "action_items": action_items,
        "reviewed_by": reviewed_by.strip(),
        "reviewed_at": reviewed_at,
    }
    record = stamp(payload, INCIDENT_POSTMORTEM)
    validate(record)
    return record


# --------------------------------------------------------------- recurrence


def attach_recurrence(incidents, existing_ids):
    """Fill recurrence_of for new incidents from earlier same-kind incidents."""
    ordered = sorted(incidents, key=lambda record: (str(record.get("detected_at")), str(record.get("incident_id"))))
    window = timedelta(days=RECURRENCE_WINDOW_DAYS)
    for index, incident in enumerate(ordered):
        if incident.get("recurrence_of"):
            continue
        if incident.get("incident_id") in existing_ids:
            continue
        current_ts = parse_ts(incident.get("detected_at"))
        if current_ts is None:
            continue
        for prior in ordered[:index]:
            if prior.get("kind") != incident.get("kind"):
                continue
            prior_ts = parse_ts(prior.get("detected_at"))
            if prior_ts is None:
                continue
            if timedelta(0) <= current_ts - prior_ts <= window:
                incident["recurrence_of"] = prior["incident_id"]
                break
    return incidents


# --------------------------------------------------------------- existing records


def _load_existing_incidents(incidents_dir):
    incidents_dir = Path(incidents_dir)
    if not incidents_dir.exists():
        return []
    records = []
    for path in sorted(incidents_dir.glob("*.json")):
        if path.name == "index.json" or path.name.endswith(".postmortem.json"):
            continue
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise IncidentError(f"incident record unreadable: {path.name}")
        if doc.get("schema") != INCIDENT_RECORD:
            raise IncidentError(f"incident record {path.name} has schema {doc.get('schema')!r}")
        if doc.get("incident_id") != path.stem:
            raise IncidentError(f"incident record {path.name} incident_id mismatch")
        try:
            validate(doc)
        except ValueError as exc:
            raise IncidentError(f"incident record {path.name}: {exc}") from exc
        records.append(doc)
    return records


def _load_existing_postmortems(incidents_dir):
    incidents_dir = Path(incidents_dir)
    if not incidents_dir.exists():
        return []
    records = []
    for path in sorted(incidents_dir.glob("*.postmortem.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise IncidentError(f"postmortem record unreadable: {path.name}")
        if doc.get("schema") != INCIDENT_POSTMORTEM:
            raise IncidentError(f"postmortem record {path.name} has schema {doc.get('schema')!r}")
        expected = path.name[: -len(".postmortem.json")]
        if doc.get("incident_id") != expected:
            raise IncidentError(f"postmortem record {path.name} incident_id mismatch")
        try:
            validate(doc)
        except ValueError as exc:
            raise IncidentError(f"postmortem record {path.name}: {exc}") from exc
        records.append(doc)
    return records


# --------------------------------------------------------------- index / metrics


def _metric_summary(samples):
    if not samples:
        return None
    return {
        "samples": len(samples),
        "mean_seconds": round(sum(samples) / len(samples), 3),
        "max_seconds": round(max(samples), 3),
    }


def _mttd(incidents):
    samples = []
    for incident in incidents:
        signal = incident.get("first_signal_at")
        if parse_ts(signal) is None or parse_ts(incident.get("detected_at")) is None:
            continue
        delta = seconds_between(parse_ts(signal), parse_ts(incident.get("detected_at")))
        if delta >= 0:
            samples.append(delta)
    return _metric_summary(samples)


def _mttr(incidents):
    samples = []
    for incident in incidents:
        if incident.get("status") not in ("resolved", "closed"):
            continue
        resolution = incident.get("resolution") if isinstance(incident.get("resolution"), dict) else None
        if not resolution or parse_ts(resolution.get("at")) is None:
            continue
        opened = parse_ts(incident.get("opened_at"))
        if opened is None:
            continue
        delta = seconds_between(opened, parse_ts(resolution.get("at")))
        if delta >= 0:
            samples.append(delta)
    return _metric_summary(samples)


def _recurrence(incidents):
    if not incidents:
        return None
    links = []
    ordered = sorted(incidents, key=lambda record: (str(record.get("detected_at")), str(record.get("incident_id"))))
    window = timedelta(days=RECURRENCE_WINDOW_DAYS)
    for incident in ordered:
        earlier = None
        current_ts = parse_ts(incident.get("detected_at"))
        for prior in ordered:
            if prior["incident_id"] == incident["incident_id"]:
                continue
            if prior.get("kind") != incident.get("kind"):
                continue
            prior_ts = parse_ts(prior.get("detected_at"))
            if prior_ts is None or current_ts is None:
                continue
            if timedelta(0) < current_ts - prior_ts <= window:
                earlier = prior["incident_id"]
                break
        if earlier:
            links.append({"incident_id": incident["incident_id"], "recurrence_of": earlier})
    return {"window_days": RECURRENCE_WINDOW_DAYS, "count": len(links), "links": links}


def _sources_checked(sources, incidents, postmortems, runbooks, extra):
    kill = sources.get("kill")
    if kill is None:
        kill_row = {"name": "kill_switch", "available": False, "status": "unavailable", "detail": "no kill switch state"}
    else:
        armed = bool(kill.get("armed")) or kill.get("status") == "armed" or bool(kill.get("trigger"))
        kill_row = {
            "name": "kill_switch",
            "available": True,
            "status": "armed" if armed else str(kill.get("status") or "clear"),
            "detail": f"status={kill.get('status')} armed={bool(kill.get('armed'))} sequence={kill.get('sequence')}",
        }
    mode = sources.get("mode")
    if mode is None:
        mode_row = {"name": "mode_gate", "available": False, "status": "unavailable", "detail": "no mode state"}
    else:
        mode_row = {
            "name": "mode_gate",
            "available": True,
            "status": str(mode.get("mode") or "unknown"),
            "detail": f"mode={mode.get('mode')} live_allowed={mode.get('live_allowed')}",
        }
    recons = sources.get("recons") or []
    recon_statuses = sorted({str(doc.get("status")) for _, doc in recons})
    recon_row = {
        "name": "reconciliation",
        "available": bool(recons),
        "status": "available" if recons else "unavailable",
        "detail": f"{len(recons)} recon record(s) <= as_of; statuses={recon_statuses}",
    }
    events = sources.get("events") or []
    audit_row = {
        "name": "audit_ledger",
        "available": True,
        "status": "available",
        "detail": f"{len(events)} event(s) <= as_of",
    }
    health = sources.get("health") or []
    health_row = {
        "name": "observability_health",
        "available": bool(health),
        "status": str(health[-1][1].get("status")) if health else "unavailable",
        "detail": f"{len(health)} health report(s) <= as_of"
        + (f"; latest={health[-1][1].get('status')}" if health else ""),
    }
    drift = sources.get("drift") or []
    drift_row = {
        "name": "drift_alerts",
        "available": bool(drift),
        "status": "advisory" if drift else "unavailable",
        "detail": f"{len(drift)} advisory drift alert(s); never auto-incidents",
    }
    return [
        kill_row,
        mode_row,
        recon_row,
        audit_row,
        health_row,
        drift_row,
        {
            "name": "existing_incidents",
            "available": bool(incidents),
            "status": "available" if incidents else "empty",
            "detail": f"{len(incidents)} existing incident record(s)",
        },
        {
            "name": "existing_postmortems",
            "available": bool(postmortems),
            "status": "available" if postmortems else "empty",
            "detail": f"{len(postmortems)} existing postmortem record(s)",
        },
        {
            "name": "runbooks",
            "available": bool(runbooks),
            "status": "available" if runbooks else "unavailable",
            "detail": f"{len(runbooks)} runbook(s)",
        },
        {
            "name": "incident_feed",
            "available": bool(extra.get("incident_feed")),
            "status": "supplied" if extra.get("incident_feed") else "unavailable",
            "detail": f"{extra.get('incident_feed', 0)} feed item(s)",
        },
        {
            "name": "postmortem_feed",
            "available": bool(extra.get("postmortem_feed")),
            "status": "supplied" if extra.get("postmortem_feed") else "unavailable",
            "detail": f"{extra.get('postmortem_feed', 0)} feed item(s)",
        },
    ]


def scan_runbooks(out_root):
    folder = Path(out_root) / "runbooks"
    if not folder.exists() or not folder.is_dir():
        return []
    return sorted(path.name for path in folder.iterdir() if path.is_file())


def build_index(as_of, incidents, postmortems, sources, runbooks, extra):
    visible = [record for record in incidents if within_as_of(record.get("detected_at"), as_of)]
    visible.sort(key=lambda record: (str(record.get("detected_at")), str(record.get("incident_id"))))
    visible_postmortems = [
        record for record in postmortems if within_as_of(record.get("reviewed_at"), as_of)
    ]
    postmortem_ids = {record.get("incident_id") for record in visible_postmortems}

    by_severity = {severity: 0 for severity in SEVERITIES}
    by_status = {status: 0 for status in STATUSES}
    rows = []
    postmortem_due = []
    for record in visible:
        severity = record.get("severity")
        status = record.get("status")
        by_severity[severity] = by_severity.get(severity, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
        has_postmortem = record.get("incident_id") in postmortem_ids
        if record.get("postmortem_required") and not has_postmortem:
            postmortem_due.append(record.get("incident_id"))
        rows.append(
            {
                "incident_id": record.get("incident_id"),
                "detected_at": record.get("detected_at"),
                "opened_at": record.get("opened_at"),
                "severity": severity,
                "kind": record.get("kind"),
                "status": status,
                "source": record.get("source"),
                "source_ref": record.get("source_ref"),
                "summary": record.get("summary"),
                "postmortem_required": bool(record.get("postmortem_required")),
                "has_postmortem": has_postmortem,
                "recurrence_of": record.get("recurrence_of"),
            }
        )

    total = len(visible)
    payload = {
        "as_of": as_of,
        "status": "available" if total else "no_incidents",
        "counts": {
            "total": total,
            "by_severity": by_severity,
            "by_status": by_status,
        },
        "incidents": rows,
        "mttd": _mttd(visible),
        "mttr": _mttr(visible),
        "recurrence": _recurrence(visible),
        "postmortem_due": sorted(postmortem_due),
        "runbooks": list(runbooks),
        "sources_checked": _sources_checked(sources, incidents, postmortems, runbooks, extra),
        "spec": SPEC,
        "limits": LIMITS,
    }
    record = stamp(payload, INCIDENT_INDEX)
    validate(record)
    return record


# ------------------------------------------------------------------- writing


def incident_path(incidents_dir, incident_id):
    return Path(incidents_dir) / f"{incident_id}.json"


def postmortem_path(incidents_dir, incident_id):
    return Path(incidents_dir) / f"{incident_id}.postmortem.json"


def write_immutable(path, record):
    """Create-only write. Returns 'written' or 'duplicate'; conflict raises."""
    path = Path(path)
    validate(record)
    if path.exists():
        existing = read_json(path)
        if existing is None:
            raise IncidentConflict(f"existing record unreadable: {path.name}")
        if canonical_json(existing) == canonical_json(record):
            return "duplicate"
        raise IncidentConflict(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(json.dumps(record, indent=2, ensure_ascii=False))
    except FileExistsError:
        return write_immutable(path, record)
    return "written"


def check_conflict(path, record):
    path = Path(path)
    if not path.exists():
        return
    existing = read_json(path)
    if existing is None:
        raise IncidentConflict(f"existing record unreadable: {path.name}")
    if canonical_json(existing) != canonical_json(record):
        raise IncidentConflict(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )


def write_index(path, record):
    validate(record)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


# -------------------------------------------------------------------- runner


def run_incident_log(
    apex_root,
    as_of,
    *,
    write=True,
    out_root=None,
    incident_feed_items=None,
    postmortem_feed_items=None,
):
    apex_root = Path(apex_root)
    day = date_part(as_of)
    if day is None:
        raise IncidentFeedError(f"as_of must be YYYY-MM-DD, got {as_of!r}")
    out = Path(out_root) if out_root else apex_root / COMPONENT_DIR
    incidents_dir = out / "incidents"

    sources = load_sources(apex_root, day)
    existing_incidents = _load_existing_incidents(incidents_dir)
    existing_postmortems = _load_existing_postmortems(incidents_dir)
    existing_by_id = {record["incident_id"]: record for record in existing_incidents}

    detected = detect_incidents(sources, day)

    incident_feed = incident_feed_items or []
    feed_incidents = []
    known_ids = set(existing_by_id) | {record["incident_id"] for record in detected}
    for raw in incident_feed:
        record = normalise_incident_feed_item(raw, day, known_ids=known_ids)
        if record is None:
            continue
        feed_incidents.append(record)
        known_ids.add(record["incident_id"])

    combined = list(existing_incidents)
    for record in detected + feed_incidents:
        current = next((item for item in combined if item["incident_id"] == record["incident_id"]), None)
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise IncidentConflict(
                    f"incident {record['incident_id']} already exists with different content — nothing written"
                )
            continue
        combined.append(record)

    attach_recurrence(combined, set(existing_by_id))

    new_incidents = [record for record in combined if record["incident_id"] not in existing_by_id]
    new_incidents.sort(key=lambda record: (str(record.get("detected_at")), str(record.get("incident_id"))))

    visible_incident_ids = {
        record["incident_id"] for record in combined if within_as_of(record.get("detected_at"), day)
    }

    postmortem_feed = postmortem_feed_items or []
    new_postmortems = []
    existing_pm_ids = {record["incident_id"] for record in existing_postmortems}
    existing_pm_by_id = {record["incident_id"]: record for record in existing_postmortems}
    for raw in postmortem_feed:
        record = normalise_postmortem_feed_item(raw, day)
        if record is None:
            continue
        incident = next((item for item in combined if item["incident_id"] == record["incident_id"]), None)
        if incident is None:
            raise IncidentFeedError(f"postmortem references unknown incident {record['incident_id']}")
        if parse_ts(record.get("reviewed_at")) < parse_ts(incident.get("detected_at")):
            raise IncidentFeedError("postmortem reviewed_at is before the incident detected_at")
        current = existing_pm_by_id.get(record["incident_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise IncidentConflict(
                    f"postmortem for {record['incident_id']} already exists with different content — nothing written"
                )
            continue
        clash = next(
            (item for item in new_postmortems if item["incident_id"] == record["incident_id"]), None
        )
        if clash is not None:
            if canonical_json(clash) != canonical_json(record):
                raise IncidentConflict(
                    f"postmortem for {record['incident_id']} appears twice with different content — nothing written"
                )
            continue
        new_postmortems.append(record)

    all_postmortems = list(existing_postmortems) + new_postmortems
    runbooks = scan_runbooks(out)
    extra = {
        "incident_feed": len(incident_feed),
        "postmortem_feed": len(postmortem_feed),
    }
    index = build_index(day, combined, all_postmortems, sources, runbooks, extra)

    for record in new_incidents:
        check_conflict(incident_path(incidents_dir, record["incident_id"]), record)
    for record in new_postmortems:
        check_conflict(postmortem_path(incidents_dir, record["incident_id"]), record)

    written_incidents = 0
    duplicate_incidents = 0
    written_postmortems = 0
    duplicate_postmortems = 0
    if write:
        for record in new_incidents:
            outcome = write_immutable(incident_path(incidents_dir, record["incident_id"]), record)
            if outcome == "written":
                written_incidents += 1
            else:
                duplicate_incidents += 1
        for record in new_postmortems:
            outcome = write_immutable(postmortem_path(incidents_dir, record["incident_id"]), record)
            if outcome == "written":
                written_postmortems += 1
            else:
                duplicate_postmortems += 1
        write_index(incidents_dir / "index.json", index)

    return {
        "as_of": day,
        "incidents": combined,
        "new_incidents": new_incidents,
        "postmortems": all_postmortems,
        "new_postmortems": new_postmortems,
        "index": index,
        "written_incidents": written_incidents,
        "duplicate_incidents": duplicate_incidents,
        "written_postmortems": written_postmortems,
        "duplicate_postmortems": duplicate_postmortems,
        "index_path": str(incidents_dir / "index.json") if write else None,
        "sources": sources,
    }
