"""Change management (10.08).

Contract: apex/10_governance/08_change_management/CONTEXT.md

Pure Python, stdlib only, deterministic. This component records controlled
changes to the APEX system and answers one question:

    "what changed, when, on whose approval, on what evidence, and how do we
     roll it back?"

Rules that never bend:

    default-deny           a change without a valid human approval stays
                           requested (or blocked); it is never approved
    human approval only    approval.approved_by must be a human actor;
                           llm / agent / service / auto actors are rejected
    separation of duties   approved_by != requested_by
    immutable records      changes/<change_id>.json and
                           changes/verifications/<change_id>.json are
                           create-only; a correction is a new record and a
                           differing collision is refused (exit 1)
    rollback required      a high / live_affecting change without a rollback
                           plan is blocked
    live gate              a live_affecting change additionally needs a
                           compliance report with live_ready=true and a human
                           governance sign-off (10.10); missing either -> blocked
    freeze window          an active freeze window blocks every non-rejected
                           change
    emergency review       an emergency change without approval carries
                           review_due=true and appears in pending_approval
    advisory only          this component records and authorises evidence; it
                           never edits the strategy library, registry, mode gate
                           or any Layer 08 state
    no look-ahead          only inputs dated <= as_of are read; the wall clock
                           never enters a decision
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from records import CHANGE_INDEX, CHANGE_RECORD, CHANGE_VERIFICATION, stamp, validate

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import AuditError, read_events  # noqa: E402

UTC = timezone.utc

COMPONENT_DIR = "10_governance/08_change_management"
RETRAIN_DIR = "09_learning_eval/06_retraining_queue"
LIBRARY_INDEX = "07_strategy/04_strategy_library/library/index.json"
EXPERIMENTS_DIR = "09_learning_eval/01_experiment_registry/experiments"
MODE_PATH = "08_risk_execution/09_mode_gate/state/mode.json"
AUDIT_DIR = "08_risk_execution/10_audit/audit"
REGISTRY_INDEX = "10_governance/01_model_registry/registry/index.json"
COMPLIANCE_DIR = "10_governance/04_policy_compliance/policy/report"
SIGNOFF_DIR = "10_governance/10_governance_board/board/signoffs"

KINDS = ("model", "strategy", "config", "code", "policy", "mode")
RISK_LEVELS = ("low", "medium", "high", "live_affecting")
HIGH_RISK = ("high", "live_affecting")
STATUSES = ("requested", "approved", "rejected", "blocked", "applied", "rolled_back")
APPROVAL_DECISIONS = ("approve", "reject")
VERIFICATION_STATUSES = ("pass", "fail")
APPROVAL_DECISIONS_APPROVED = ("approve", "approved", "signed", "signoff")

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

SPEC = {
    "component": "10.08_change_management",
    "kinds": list(KINDS),
    "risk_levels": list(RISK_LEVELS),
    "statuses": list(STATUSES),
    "approval_decisions": list(APPROVAL_DECISIONS),
    "verification_statuses": list(VERIFICATION_STATUSES),
    "change_id": "chg-<sha256(kind|subject_ref|requested_at)[:16]>",
    "approval_id": "apv-<sha256(change_id|decision|approved_by|approved_at)[:16]>",
    "approval_rules": {
        "human_only": "approval.approved_by must be a human actor; llm/agent/service/auto ids are rejected",
        "separation_of_duties": "approved_by != requested_by",
        "not_future": "approved_at >= requested_at and approved_at <= as_of",
        "rollback_plan": "missing rollback_plan on a high/live_affecting change -> blocked (rollback_plan_missing)",
        "freeze_window": "freeze.active -> blocked (freeze_window_active)",
        "live_affecting": "requires compliance.live_ready=true and a human governance sign-off, else blocked",
        "emergency": "an emergency change without approval keeps review_due=true and stays in pending_approval",
    },
    "status_rules": {
        "rejected": "approval.decision == reject",
        "blocked": "freeze active, missing rollback plan (high/live_affecting), live gate unmet, or applied evidence without a valid approval",
        "approved": "human approval approve with every gate clear",
        "applied": "approved plus applied_at and linked_version supplied",
        "rolled_back": "applied plus rolled_back_at supplied",
        "requested": "no approval yet and no blocker",
    },
    "writes": {
        "change": "changes/<change_id>.json",
        "verification": "changes/verifications/<change_id>.json",
        "index": "changes/index.json",
    },
    "schemas": [CHANGE_RECORD, CHANGE_VERIFICATION, CHANGE_INDEX],
    "advisory_only": "records and authorises only; never edits the library, registry, mode gate or Layer 08 state",
}

LIMITS = {
    "no_change_invention": "no change record is created from source data alone; changes come only from an explicit --change feed",
    "human_approval_only": "approval.approved_by must be a human actor — an llm, agent, service or auto id is rejected",
    "separation_of_duties": "approved_by must differ from requested_by",
    "rollback_plan_required": "high and live_affecting changes without a rollback_plan are recorded as blocked",
    "live_affecting_gate": "a live_affecting change additionally requires compliance.live_ready=true and a human governance sign-off record; either missing -> blocked",
    "freeze_window": "an active freeze window (changes/freeze.json or --freeze) blocks every non-rejected change",
    "immutable_records": "change and verification files are create-only; a differing record for the same id is a conflict (exit 1)",
    "approval_with_request": "an approval is submitted with the change request (embedded or a --approval item for a change in the same run); a later approval is a new change record",
    "emergency_review": "an emergency change without approval carries review_due=true and stays in pending_approval",
    "verification_after_apply": "post-change verification requires an applied (or rolled_back) change; failed checks land in failed_verification[]",
    "advisory_only": "this component records and authorises only; the owner component performs the actual change",
    "no_look_ahead": "only inputs dated <= as_of are read; future feed items and sources are ignored",
    "no_wall_clock": "as_of comes from --date; no wall clock enters ids, status or the index",
    "dedupe": "same change_id with the same canonical content is a duplicate skip",
}


class ChangeError(RuntimeError):
    """Raised when a source cannot be trusted or an immutable record conflicts."""


class ChangeConflict(ChangeError):
    """Raised when an existing immutable record differs from the one being written."""


class ChangeFeedError(ChangeError):
    """Raised when a --change / --approval / --verification / --freeze feed is unusable."""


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


def change_id_for(kind, subject_ref, requested_at):
    key = "|".join((str(kind), str(subject_ref), str(requested_at)))
    return "chg-" + digest16(key)


def approval_id_for(change_id, decision, approved_by, approved_at):
    key = "|".join((str(change_id), str(decision), str(approved_by), str(approved_at)))
    return "apv-" + digest16(key)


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
        raise ChangeError(f"{label} unreadable: {target}")
    return doc


def _rel(apex_root, path):
    try:
        return Path(path).resolve().relative_to(Path(apex_root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _feed_error(message):
    raise ChangeFeedError(message)


# --------------------------------------------------------------- loading feeds


def load_feed_items(path, label):
    """Read a JSON / JSONL feed. Raises ChangeFeedError for unusable input."""
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise ChangeFeedError(f"--{label} feed not found: {source}")
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise ChangeFeedError(f"--{label} feed unreadable: {exc}") from exc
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
                for key in ("items", "changes", "approvals", "verifications"):
                    if isinstance(parsed.get(key), list):
                        return parsed[key]
            return [parsed]
        return [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        raise ChangeFeedError(f"--{label} feed unreadable: {exc}") from exc


# --------------------------------------------------------------- source loading


def _dated_le(doc, as_of, keys):
    for key in keys:
        if key in doc and doc.get(key) is not None:
            day = date_part(doc.get(key))
            if day is not None:
                return day <= as_of
    return True


def _retrain_docs(folder, as_of, keys):
    folder = Path(folder)
    if not folder.exists():
        return []
    docs = []
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise ChangeError(f"retraining record unreadable: {path.name}")
        if _dated_le(doc, as_of, keys):
            docs.append(doc)
    return docs


def _library_index(apex_root, as_of):
    doc = _require_json(Path(apex_root) / LIBRARY_INDEX, "strategy library index")
    if doc is None:
        return None
    if not _dated_le(doc, as_of, ("as_of",)):
        return None
    return doc


def _experiment_count(apex_root, as_of):
    folder = Path(apex_root) / EXPERIMENTS_DIR
    if not folder.exists():
        return 0
    count = 0
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json":
            continue
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise ChangeError(f"experiment record unreadable: {path.name}")
        if _dated_le(doc, as_of, ("created_as_of", "as_of")):
            count += 1
    return count


def _mode_doc(apex_root, as_of):
    doc = _require_json(Path(apex_root) / MODE_PATH, "mode state")
    if doc is None:
        return None
    day = date_part(doc.get("as_of"))
    if day is not None and day > as_of:
        return None
    return doc


def _audit_events(apex_root, as_of):
    audit_dir = Path(apex_root) / AUDIT_DIR
    if not audit_dir.exists():
        return []
    try:
        events = read_events(audit_dir)
    except AuditError as exc:
        raise ChangeError(f"audit ledger unreadable: {exc}") from exc
    return [event for event in events if isinstance(event, dict) and within_as_of(event.get("ts"), as_of)]


def _registry_index(apex_root, as_of):
    doc = _require_json(Path(apex_root) / REGISTRY_INDEX, "registry index")
    if doc is None:
        return None
    day = date_part(doc.get("as_of"))
    if day is not None and day > as_of:
        return None
    return doc


def _compliance_report(apex_root, as_of):
    folder = Path(apex_root) / COMPLIANCE_DIR
    if not folder.exists():
        return None
    candidates = []
    for path in sorted(folder.glob("????-??-??.json")):
        if not DATE_FILE_RE.match(path.name):
            continue
        day = date_part(path.stem)
        if day is None or day > as_of:
            continue
        candidates.append((day, path))
    if not candidates:
        return None
    day, path = candidates[-1]
    doc = read_json(path)
    if not isinstance(doc, dict):
        raise ChangeError(f"compliance report unreadable: {path.name}")
    return doc


def _signoffs(apex_root, as_of):
    folder = Path(apex_root) / SIGNOFF_DIR
    if not folder.exists():
        return []
    docs = []
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise ChangeError(f"governance sign-off unreadable: {path.name}")
        if not _dated_le(doc, as_of, ("signed_at", "as_of", "decided_at")):
            continue
        docs.append(doc)
    return docs


def load_sources(apex_root, as_of):
    apex_root = Path(apex_root)
    retrain_dir = apex_root / RETRAIN_DIR
    candidates = _retrain_docs(retrain_dir / "candidates", as_of, ("created_as_of", "as_of"))
    promotions = _retrain_docs(retrain_dir / "promotions", as_of, ("created_as_of", "as_of", "promoted_at"))
    return {
        "retrain_candidates": candidates,
        "retrain_promotions": promotions,
        "library": _library_index(apex_root, as_of),
        "experiments": _experiment_count(apex_root, as_of),
        "mode": _mode_doc(apex_root, as_of),
        "audit": _audit_events(apex_root, as_of),
        "registry": _registry_index(apex_root, as_of),
        "compliance": _compliance_report(apex_root, as_of),
        "signoffs": _signoffs(apex_root, as_of),
    }


def has_human_live_signoff(signoffs):
    for doc in signoffs or []:
        decision = str(doc.get("decision") or doc.get("status") or "").strip().lower()
        if decision not in APPROVAL_DECISIONS_APPROVED:
            continue
        actor = doc.get("signed_by") or doc.get("approved_by") or doc.get("actor")
        if isinstance(actor, str) and actor.strip() and is_human_actor(actor):
            return True
    return False


# ---------------------------------------------------------------- freeze window


def normalise_freeze(raw):
    if raw is None:
        return {"available": False, "active": False, "reason": None, "source": None}
    if not isinstance(raw, dict):
        raise ChangeFeedError("freeze config must be an object with a boolean active")
    active = raw.get("active")
    if not isinstance(active, bool):
        raise ChangeFeedError("freeze config missing boolean active")
    reason = raw.get("reason")
    if reason is not None and (not isinstance(reason, str) or not reason.strip()):
        raise ChangeFeedError("freeze reason must be a non-empty string or null")
    return {
        "available": True,
        "active": active,
        "reason": reason.strip() if isinstance(reason, str) else None,
        "source": str(raw.get("source") or "freeze_config"),
    }


def load_freeze(changes_dir, freeze_feed=None):
    if freeze_feed is not None:
        return normalise_freeze(freeze_feed)
    path = Path(changes_dir) / "freeze.json"
    if not path.exists():
        return normalise_freeze(None)
    doc = read_json(path)
    if not isinstance(doc, dict):
        raise ChangeError(f"freeze config unreadable: {path.name}")
    return normalise_freeze(doc)


# ------------------------------------------------------------- feed normalisers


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
            text = str(item).strip()
            if text:
                out.append(text)
    return sorted(set(out))


def _required_text(raw, key, label="change feed item"):
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        _feed_error(f"{label} missing {key}")
    return value.strip()


def _normalise_rollback_plan(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        _feed_error("rollback_plan must be an object with type and ref")
    plan_type = raw.get("type")
    if not isinstance(plan_type, str) or not plan_type.strip():
        _feed_error("rollback_plan missing type")
    ref = raw.get("ref")
    if ref is not None and (not isinstance(ref, str) or not ref.strip()):
        _feed_error("rollback_plan ref must be a non-empty string or null")
    return {
        "type": plan_type.strip(),
        "ref": ref.strip() if isinstance(ref, str) else None,
    }


def _normalise_approval(raw, change_id, requested_by, requested_at, as_of):
    if not isinstance(raw, dict):
        _feed_error("approval must be an object")
    decision = raw.get("decision")
    if decision not in APPROVAL_DECISIONS:
        _feed_error(f"approval decision must be one of {list(APPROVAL_DECISIONS)}")
    approved_by = raw.get("approved_by")
    if not isinstance(approved_by, str) or not approved_by.strip():
        _feed_error("approval missing approved_by")
    approved_by = approved_by.strip()
    if not is_human_actor(approved_by):
        _feed_error(f"approval approved_by must be a human actor, got {approved_by!r}")
    if approved_by == requested_by:
        _feed_error("approval approved_by must differ from requested_by (separation of duties)")
    approved_at = raw.get("approved_at")
    if parse_ts(approved_at) is None:
        _feed_error("approval has invalid approved_at")
    if not within_as_of(approved_at, as_of):
        _feed_error("approval approved_at is after as_of")
    if parse_ts(approved_at) < parse_ts(requested_at):
        _feed_error("approval approved_at is before requested_at")
    reason = raw.get("reason")
    if reason is not None and (not isinstance(reason, str) or not reason.strip()):
        _feed_error("approval reason must be a non-empty string or null")
    expected_id = approval_id_for(change_id, decision, approved_by, approved_at)
    approval_id = raw.get("approval_id") or expected_id
    if raw.get("approval_id") is not None and approval_id != expected_id:
        _feed_error("approval_id is derived from change_id|decision|approved_by|approved_at; leave it unset or pass the derived id")
    return {
        "approval_id": approval_id,
        "decision": decision,
        "approved_by": approved_by,
        "approved_at": approved_at,
        "reason": reason.strip() if isinstance(reason, str) else None,
    }


def _normalise_request(raw, as_of):
    """Validate the request half of a change feed item. Returns None when future."""
    if not isinstance(raw, dict):
        _feed_error("change feed item must be an object")
    kind = raw.get("kind")
    if kind not in KINDS:
        _feed_error(f"change kind must be one of {list(KINDS)}")
    summary = _required_text(raw, "summary")
    subject_ref = _required_text(raw, "subject_ref")
    requested_by = _required_text(raw, "requested_by")
    requested_at = raw.get("requested_at")
    if parse_ts(requested_at) is None:
        _feed_error("change feed item has invalid requested_at")
    if not within_as_of(requested_at, as_of):
        return None
    risk_level = raw.get("risk_level")
    if risk_level not in RISK_LEVELS:
        _feed_error(f"change risk_level must be one of {list(RISK_LEVELS)}")

    evidence_refs = _string_list(raw.get("evidence_refs"), "evidence_refs")
    tests = _string_list(raw.get("tests"), "tests")
    rollback_plan = _normalise_rollback_plan(raw.get("rollback_plan"))

    applied_at = raw.get("applied_at")
    linked_version = raw.get("linked_version")
    if applied_at is not None:
        if parse_ts(applied_at) is None:
            _feed_error("change feed item has invalid applied_at")
        if not within_as_of(applied_at, as_of):
            _feed_error("applied_at is after as_of")
        if parse_ts(applied_at) < parse_ts(requested_at):
            _feed_error("applied_at is before requested_at")
    if linked_version is not None:
        if not isinstance(linked_version, str) or not linked_version.strip():
            _feed_error("linked_version must be a non-empty string or null")
        linked_version = linked_version.strip()
    if (applied_at is None) != (linked_version is None):
        _feed_error("applied_at and linked_version must be supplied together")

    rolled_back_at = raw.get("rolled_back_at")
    if rolled_back_at is not None:
        if parse_ts(rolled_back_at) is None:
            _feed_error("change feed item has invalid rolled_back_at")
        if not within_as_of(rolled_back_at, as_of):
            _feed_error("rolled_back_at is after as_of")
        if applied_at is None:
            _feed_error("rolled_back_at requires applied_at and linked_version")
        if parse_ts(rolled_back_at) < parse_ts(applied_at):
            _feed_error("rolled_back_at is before applied_at")

    emergency = raw.get("emergency")
    if emergency is not None and not isinstance(emergency, bool):
        _feed_error("emergency must be a boolean")

    change_id = change_id_for(kind, subject_ref, requested_at)
    if raw.get("change_id") is not None and raw.get("change_id") != change_id:
        _feed_error("change_id is derived from kind|subject_ref|requested_at; leave it unset or pass the derived id")

    return {
        "change_id": change_id,
        "kind": kind,
        "summary": summary,
        "subject_ref": subject_ref,
        "requested_by": requested_by,
        "requested_at": requested_at,
        "risk_level": risk_level,
        "evidence_refs": evidence_refs,
        "tests": tests,
        "rollback_plan": rollback_plan,
        "applied_at": applied_at,
        "linked_version": linked_version,
        "rolled_back_at": rolled_back_at,
        "emergency": bool(emergency),
        "approval": raw.get("approval"),
    }


def _derive_status(request, approval, as_of, sources, freeze):
    blocked_reasons = []
    has_applied_evidence = request["applied_at"] is not None and request["linked_version"] is not None

    if approval is None:
        status = "requested"
    elif approval["decision"] == "reject":
        if has_applied_evidence:
            _feed_error("a rejected change cannot carry applied_at / linked_version")
        status = "rejected"
    else:
        status = "approved"

    if request["rollback_plan"] is None and request["risk_level"] in HIGH_RISK:
        blocked_reasons.append("rollback_plan_missing")
        if status != "rejected":
            status = "blocked"

    if freeze.get("active") and status != "rejected":
        blocked_reasons.append("freeze_window_active")
        status = "blocked"

    if status == "approved" and request["risk_level"] == "live_affecting":
        compliance = sources.get("compliance") or {}
        compliance_ok = compliance.get("live_ready") is True
        signoff_ok = has_human_live_signoff(sources.get("signoffs"))
        if not compliance_ok:
            blocked_reasons.append("compliance_not_live_ready")
        if not signoff_ok:
            blocked_reasons.append("governance_signoff_missing")
        if not compliance_ok or not signoff_ok:
            status = "blocked"

    if has_applied_evidence:
        if status == "approved":
            status = "rolled_back" if request["rolled_back_at"] else "applied"
        elif status != "rejected":
            blocked_reasons.append("applied_without_valid_approval")
            status = "blocked"
    elif request["rolled_back_at"] is not None:
        _feed_error("rolled_back_at requires an applied change")

    review_due = bool(request["emergency"] and approval is None)
    return status, sorted(set(blocked_reasons)), review_due


def build_change_record(request, approval_raw, as_of, sources, freeze):
    approval = None
    if approval_raw is not None:
        approval = _normalise_approval(
            approval_raw,
            request["change_id"],
            request["requested_by"],
            request["requested_at"],
            as_of,
        )
    status, blocked_reasons, review_due = _derive_status(request, approval, as_of, sources, freeze)
    freeze_active = bool(freeze.get("active"))
    payload = {
        "change_id": request["change_id"],
        "kind": request["kind"],
        "summary": request["summary"],
        "subject_ref": request["subject_ref"],
        "requested_by": request["requested_by"],
        "requested_at": request["requested_at"],
        "risk_level": request["risk_level"],
        "evidence_refs": request["evidence_refs"],
        "tests": request["tests"],
        "rollback_plan": request["rollback_plan"],
        "freeze_window": {
            "active": freeze_active,
            "reason": freeze.get("reason") if freeze_active else None,
        },
        "approval": approval,
        "status": status,
        "linked_version": request["linked_version"],
        "applied_at": request["applied_at"],
        "emergency": request["emergency"],
        "review_due": review_due,
        "blocked_reasons": blocked_reasons,
        "rolled_back_at": request["rolled_back_at"],
    }
    record = stamp(payload, CHANGE_RECORD)
    validate(record)
    return record


def normalise_approval_item(raw, as_of):
    """Validate a bare --approval feed item. Returns the raw approval plus target id."""
    if not isinstance(raw, dict):
        _feed_error("approval feed item must be an object")
    change_id = raw.get("change_id")
    if change_id is None:
        if all(raw.get(key) is not None for key in ("kind", "subject_ref", "requested_at")):
            if raw.get("kind") not in KINDS:
                _feed_error(f"approval target kind must be one of {list(KINDS)}")
            change_id = change_id_for(raw["kind"], raw["subject_ref"], raw["requested_at"])
        else:
            _feed_error("approval feed item missing change_id")
    if not isinstance(change_id, str) or not change_id.strip():
        _feed_error("approval change_id must be a non-empty string")
    return {
        "change_id": change_id.strip(),
        "raw": {key: raw.get(key) for key in ("decision", "approved_by", "approved_at", "reason", "approval_id") if key in raw},
    }


def normalise_verification_feed_item(raw, as_of, changes_by_id):
    if not isinstance(raw, dict):
        _feed_error("verification feed item must be an object")
    change_id = raw.get("change_id")
    if not isinstance(change_id, str) or not change_id.strip():
        _feed_error("verification missing change_id")
    change_id = change_id.strip()
    change = changes_by_id.get(change_id)
    if change is None:
        _feed_error(f"verification references unknown change {change_id}")
    if change.get("status") not in ("applied", "rolled_back"):
        _feed_error(
            f"verification requires an applied change, {change_id} is {change.get('status')}"
        )
    verified_at = raw.get("verified_at")
    if parse_ts(verified_at) is None:
        _feed_error("verification has invalid verified_at")
    if not within_as_of(verified_at, as_of):
        _feed_error("verification verified_at is after as_of")
    if parse_ts(verified_at) < parse_ts(change.get("requested_at")):
        _feed_error("verification verified_at is before the change requested_at")
    if change.get("applied_at") and parse_ts(verified_at) < parse_ts(change.get("applied_at")):
        _feed_error("verification verified_at is before the change applied_at")
    verified_by = _required_text(raw, "verified_by", "verification")

    raw_checks = raw.get("checks")
    if not isinstance(raw_checks, list) or not raw_checks:
        _feed_error("verification requires at least one check")
    checks = []
    for item in raw_checks:
        if not isinstance(item, dict):
            _feed_error("verification check must be an object")
        name = _required_text(item, "name", "verification check")
        passed = item.get("passed")
        if not isinstance(passed, bool):
            _feed_error(f"verification check {name!r} missing boolean passed")
        evidence_ref = item.get("evidence_ref")
        if evidence_ref is not None and (not isinstance(evidence_ref, str) or not evidence_ref.strip()):
            _feed_error(f"verification check {name!r} evidence_ref must be a non-empty string or null")
        reason = item.get("reason")
        if reason is not None and (not isinstance(reason, str) or not reason.strip()):
            _feed_error(f"verification check {name!r} reason must be a non-empty string or null")
        checks.append(
            {
                "name": name,
                "passed": passed,
                "evidence_ref": evidence_ref.strip() if isinstance(evidence_ref, str) else None,
                "reason": reason.strip() if isinstance(reason, str) else None,
            }
        )

    derived = "pass" if all(check["passed"] for check in checks) else "fail"
    provided = raw.get("status")
    if provided is not None:
        if provided not in VERIFICATION_STATUSES:
            _feed_error(f"verification status must be one of {list(VERIFICATION_STATUSES)}")
        if provided != derived:
            _feed_error(f"verification status {provided!r} contradicts checks ({derived})")

    payload = {
        "change_id": change_id,
        "verified_at": verified_at,
        "checks": checks,
        "status": derived,
        "verified_by": verified_by,
    }
    record = stamp(payload, CHANGE_VERIFICATION)
    validate(record)
    return record


# --------------------------------------------------------------- existing records


def _load_existing_changes(changes_dir):
    changes_dir = Path(changes_dir)
    if not changes_dir.exists():
        return []
    records = []
    for path in sorted(changes_dir.glob("*.json")):
        if path.name in ("index.json", "freeze.json"):
            continue
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise ChangeError(f"change record unreadable: {path.name}")
        if doc.get("schema") != CHANGE_RECORD:
            raise ChangeError(f"change record {path.name} has schema {doc.get('schema')!r}")
        if doc.get("change_id") != path.stem:
            raise ChangeError(f"change record {path.name} change_id mismatch")
        try:
            validate(doc)
        except ValueError as exc:
            raise ChangeError(f"change record {path.name}: {exc}") from exc
        records.append(doc)
    return records


def _load_existing_verifications(changes_dir):
    folder = Path(changes_dir) / "verifications"
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise ChangeError(f"verification record unreadable: {path.name}")
        if doc.get("schema") != CHANGE_VERIFICATION:
            raise ChangeError(f"verification record {path.name} has schema {doc.get('schema')!r}")
        if doc.get("change_id") != path.stem:
            raise ChangeError(f"verification record {path.name} change_id mismatch")
        try:
            validate(doc)
        except ValueError as exc:
            raise ChangeError(f"verification record {path.name}: {exc}") from exc
        records.append(doc)
    return records


# --------------------------------------------------------------- index


def _sources_checked(sources, changes, verifications, freeze, extra):
    candidates = sources.get("retrain_candidates") or []
    promotions = sources.get("retrain_promotions") or []
    by_status = {}
    for doc in candidates:
        key = str(doc.get("status") or "unknown")
        by_status[key] = by_status.get(key, 0) + 1
    retrain_row = {
        "name": "retraining_queue",
        "available": bool(candidates or promotions),
        "status": "available" if (candidates or promotions) else "empty",
        "detail": f"{len(candidates)} candidate(s) {by_status}, {len(promotions)} promotion(s) <= as_of",
    }
    library = sources.get("library")
    library_row = {
        "name": "strategy_library",
        "available": library is not None,
        "status": str(library.get("library_state")) if library else "unavailable",
        "detail": (
            f"library_state={library.get('library_state')} total={library.get('total')}"
            if library
            else "no library index"
        ),
    }
    experiments = sources.get("experiments") or 0
    experiment_row = {
        "name": "experiment_registry",
        "available": experiments > 0,
        "status": "available" if experiments else "empty",
        "detail": f"{experiments} experiment record(s) <= as_of",
    }
    mode = sources.get("mode")
    mode_row = {
        "name": "mode_gate",
        "available": mode is not None,
        "status": str(mode.get("mode") or "unknown") if mode else "unavailable",
        "detail": (
            f"mode={mode.get('mode')} live_allowed={mode.get('live_allowed')}"
            if mode
            else "no mode state"
        ),
    }
    events = sources.get("audit") or []
    mode_changes = sum(1 for event in events if event.get("type") == "mode_change")
    audit_row = {
        "name": "audit_ledger",
        "available": True,
        "status": "available",
        "detail": f"{len(events)} event(s) <= as_of; {mode_changes} mode_change",
    }
    registry = sources.get("registry")
    registry_row = {
        "name": "registry_index",
        "available": registry is not None,
        "status": str(registry.get("status")) if registry else "unavailable",
        "detail": (
            f"entries={len(registry.get('entries') or [])} allowlist={len(registry.get('allowlist') or [])}"
            if registry
            else "no registry index"
        ),
    }
    compliance = sources.get("compliance")
    compliance_row = {
        "name": "compliance_report",
        "available": compliance is not None,
        "status": str(compliance.get("status")) if compliance else "unavailable",
        "detail": (
            f"status={compliance.get('status')} live_ready={compliance.get('live_ready')}"
            if compliance
            else "no compliance report"
        ),
    }
    signoffs = sources.get("signoffs") or []
    signoff_row = {
        "name": "governance_signoffs",
        "available": bool(signoffs),
        "status": "available" if signoffs else "unavailable",
        "detail": f"{len(signoffs)} sign-off record(s) <= as_of",
    }
    freeze_row = {
        "name": "freeze_config",
        "available": bool(freeze.get("available")),
        "status": "active" if freeze.get("active") else ("clear" if freeze.get("available") else "unavailable"),
        "detail": (
            f"active={freeze.get('active')} reason={freeze.get('reason')}"
            if freeze.get("available")
            else "no freeze config"
        ),
    }
    return [
        retrain_row,
        library_row,
        experiment_row,
        mode_row,
        audit_row,
        registry_row,
        compliance_row,
        signoff_row,
        freeze_row,
        {
            "name": "existing_changes",
            "available": bool(changes),
            "status": "available" if changes else "empty",
            "detail": f"{len(changes)} existing change record(s)",
        },
        {
            "name": "existing_verifications",
            "available": bool(verifications),
            "status": "available" if verifications else "empty",
            "detail": f"{len(verifications)} existing verification record(s)",
        },
        {
            "name": "change_feed",
            "available": bool(extra.get("change_feed")),
            "status": "supplied" if extra.get("change_feed") else "unavailable",
            "detail": f"{extra.get('change_feed', 0)} feed item(s)",
        },
        {
            "name": "approval_feed",
            "available": bool(extra.get("approval_feed")),
            "status": "supplied" if extra.get("approval_feed") else "unavailable",
            "detail": f"{extra.get('approval_feed', 0)} feed item(s)",
        },
        {
            "name": "verification_feed",
            "available": bool(extra.get("verification_feed")),
            "status": "supplied" if extra.get("verification_feed") else "unavailable",
            "detail": f"{extra.get('verification_feed', 0)} feed item(s)",
        },
    ]


def build_index(as_of, changes, verifications, sources, freeze, extra):
    visible = [record for record in changes if within_as_of(record.get("requested_at"), as_of)]
    visible.sort(key=lambda record: (str(record.get("requested_at")), str(record.get("change_id"))))
    visible_verifications = [
        record for record in verifications if within_as_of(record.get("verified_at"), as_of)
    ]
    ver_by_change = {record.get("change_id"): record for record in visible_verifications}

    counts = {status: 0 for status in STATUSES}
    rows = []
    pending_approval = []
    failed_verification = []
    for record in visible:
        status = record.get("status")
        if status in counts:
            counts[status] += 1
        approval = record.get("approval") if isinstance(record.get("approval"), dict) else None
        verification = ver_by_change.get(record.get("change_id"))
        if approval is None and status in ("requested", "blocked"):
            pending_approval.append(record.get("change_id"))
        if verification is not None and verification.get("status") == "fail":
            failed_verification.append(record.get("change_id"))
        rows.append(
            {
                "change_id": record.get("change_id"),
                "kind": record.get("kind"),
                "summary": record.get("summary"),
                "subject_ref": record.get("subject_ref"),
                "requested_by": record.get("requested_by"),
                "requested_at": record.get("requested_at"),
                "risk_level": record.get("risk_level"),
                "status": status,
                "approval_decision": approval.get("decision") if approval else None,
                "approved_by": approval.get("approved_by") if approval else None,
                "rollback_plan": record.get("rollback_plan"),
                "linked_version": record.get("linked_version"),
                "applied_at": record.get("applied_at"),
                "emergency": bool(record.get("emergency")),
                "review_due": bool(record.get("review_due")),
                "blocked_reasons": list(record.get("blocked_reasons") or []),
                "has_verification": verification is not None,
                "verification_status": verification.get("status") if verification else None,
            }
        )

    total = len(visible)
    freeze_summary = {
        "status": "active" if freeze.get("active") else ("clear" if freeze.get("available") else "unavailable"),
        "available": bool(freeze.get("available")),
        "active": bool(freeze.get("active")),
        "reason": freeze.get("reason"),
        "source": freeze.get("source"),
    }
    payload = {
        "as_of": as_of,
        "status": "available" if total else "no_changes",
        "counts": {"total": total, **counts},
        "changes": rows,
        "pending_approval": sorted(pending_approval),
        "failed_verification": sorted(failed_verification),
        "freeze": freeze_summary,
        "sources_checked": _sources_checked(sources, changes, verifications, freeze, extra),
        "spec": SPEC,
        "limits": LIMITS,
    }
    record = stamp(payload, CHANGE_INDEX)
    validate(record)
    return record


# ------------------------------------------------------------------- writing


def change_path(changes_dir, change_id):
    return Path(changes_dir) / f"{change_id}.json"


def verification_path(changes_dir, change_id):
    return Path(changes_dir) / "verifications" / f"{change_id}.json"


def write_immutable(path, record):
    """Create-only write. Returns 'written' or 'duplicate'; conflict raises."""
    path = Path(path)
    validate(record)
    if path.exists():
        existing = read_json(path)
        if existing is None:
            raise ChangeConflict(f"existing record unreadable: {path.name}")
        if canonical_json(existing) == canonical_json(record):
            return "duplicate"
        raise ChangeConflict(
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
        raise ChangeConflict(f"existing record unreadable: {path.name}")
    if canonical_json(existing) != canonical_json(record):
        raise ChangeConflict(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )


def write_index(path, record):
    validate(record)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


# -------------------------------------------------------------------- runner


def run_change_management(
    apex_root,
    as_of,
    *,
    write=True,
    out_root=None,
    change_feed_items=None,
    approval_feed_items=None,
    verification_feed_items=None,
    freeze_feed=None,
):
    apex_root = Path(apex_root)
    day = date_part(as_of)
    if day is None:
        raise ChangeFeedError(f"as_of must be YYYY-MM-DD, got {as_of!r}")
    out = Path(out_root) if out_root else apex_root / COMPONENT_DIR
    changes_dir = out / "changes"

    sources = load_sources(apex_root, day)
    freeze = load_freeze(changes_dir, freeze_feed=freeze_feed)
    existing_changes = _load_existing_changes(changes_dir)
    existing_verifications = _load_existing_verifications(changes_dir)
    existing_by_id = {record["change_id"]: record for record in existing_changes}

    change_feed = change_feed_items or []
    approval_feed = approval_feed_items or []
    verification_feed = verification_feed_items or []

    requests = []
    by_id = {}
    for raw in change_feed:
        request = _normalise_request(raw, day)
        if request is None:
            continue
        current = by_id.get(request["change_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(request):
                raise ChangeConflict(
                    f"change {request['change_id']} appears twice in the feed with different content — nothing written"
                )
            continue
        requests.append(request)
        by_id[request["change_id"]] = request

    for raw in approval_feed:
        item = normalise_approval_item(raw, day)
        target = by_id.get(item["change_id"])
        if target is None:
            existing = existing_by_id.get(item["change_id"])
            if existing is not None:
                request = {key: existing.get(key) for key in (
                    "change_id",
                    "requested_by",
                    "requested_at",
                )}
                approval = _normalise_approval(
                    item["raw"],
                    existing["change_id"],
                    existing["requested_by"],
                    existing["requested_at"],
                    day,
                )
                if existing.get("approval") is not None and canonical_json(existing["approval"]) == canonical_json(approval):
                    continue
                raise ChangeConflict(
                    f"change {item['change_id']} is already recorded and immutable — an approval must be supplied "
                    "with the change request; file a new change record for a later approval"
                )
            raise ChangeFeedError(f"approval references unknown change {item['change_id']}")
        if target.get("approval") is not None:
            current = _normalise_approval(
                target["approval"],
                target["change_id"],
                target["requested_by"],
                target["requested_at"],
                day,
            )
            candidate = _normalise_approval(
                item["raw"],
                target["change_id"],
                target["requested_by"],
                target["requested_at"],
                day,
            )
            if canonical_json(current) != canonical_json(candidate):
                raise ChangeFeedError(
                    f"change {target['change_id']} has two differing approvals"
                )
            continue
        target["approval"] = item["raw"]

    new_changes = []
    for request in requests:
        record = build_change_record(request, request.get("approval"), day, sources, freeze)
        current = existing_by_id.get(record["change_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise ChangeConflict(
                    f"change {record['change_id']} already exists with different content — nothing written"
                )
            continue
        clash = next((item for item in new_changes if item["change_id"] == record["change_id"]), None)
        if clash is not None:
            if canonical_json(clash) != canonical_json(record):
                raise ChangeConflict(
                    f"change {record['change_id']} appears twice with different content — nothing written"
                )
            continue
        new_changes.append(record)

    combined = list(existing_changes) + list(new_changes)
    combined_by_id = {record["change_id"]: record for record in combined}

    new_verifications = []
    existing_ver_by_id = {record["change_id"]: record for record in existing_verifications}
    for raw in verification_feed:
        record = normalise_verification_feed_item(raw, day, combined_by_id)
        current = existing_ver_by_id.get(record["change_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise ChangeConflict(
                    f"verification for {record['change_id']} already exists with different content — nothing written"
                )
            continue
        clash = next(
            (item for item in new_verifications if item["change_id"] == record["change_id"]), None
        )
        if clash is not None:
            if canonical_json(clash) != canonical_json(record):
                raise ChangeConflict(
                    f"verification for {record['change_id']} appears twice with different content — nothing written"
                )
            continue
        new_verifications.append(record)

    all_verifications = list(existing_verifications) + new_verifications
    extra = {
        "change_feed": len(change_feed),
        "approval_feed": len(approval_feed),
        "verification_feed": len(verification_feed),
    }
    index = build_index(day, combined, all_verifications, sources, freeze, extra)

    for record in new_changes:
        check_conflict(change_path(changes_dir, record["change_id"]), record)
    for record in new_verifications:
        check_conflict(verification_path(changes_dir, record["change_id"]), record)

    written_changes = 0
    duplicate_changes = 0
    written_verifications = 0
    duplicate_verifications = 0
    if write:
        for record in new_changes:
            outcome = write_immutable(change_path(changes_dir, record["change_id"]), record)
            if outcome == "written":
                written_changes += 1
            else:
                duplicate_changes += 1
        for record in new_verifications:
            outcome = write_immutable(verification_path(changes_dir, record["change_id"]), record)
            if outcome == "written":
                written_verifications += 1
            else:
                duplicate_verifications += 1
        write_index(changes_dir / "index.json", index)

    return {
        "as_of": day,
        "changes": combined,
        "new_changes": new_changes,
        "verifications": all_verifications,
        "new_verifications": new_verifications,
        "index": index,
        "written_changes": written_changes,
        "duplicate_changes": duplicate_changes,
        "written_verifications": written_verifications,
        "duplicate_verifications": duplicate_verifications,
        "index_path": str(changes_dir / "index.json") if write else None,
        "freeze": freeze,
        "sources": sources,
    }
