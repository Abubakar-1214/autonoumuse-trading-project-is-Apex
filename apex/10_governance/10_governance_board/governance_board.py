"""Governance board, sign-off and autonomy level (10.10).

Contract: apex/10_governance/10_governance_board/CONTEXT.md

Pure Python, stdlib only, deterministic. This is the governance layer's last door:
it answers one question with evidence:

    "is the system ready to go live, who signed, at what autonomy level is it,
     and why was a decision taken?"

Rules that never bend:

    human signs only      signed_by / authorized_by must be a human actor; llm,
                          agent, service, broker and model ids are rejected
    separation of duties  the signer is never the requester; the board never
                          rubber-stamps its own request
    append-only           sign-offs, autonomy transitions and reconstructions are
                          create-only; a differing collision is refused (exit 1)
    default deny          a check that is missing is unavailable, never pass;
                          ready_for_live needs every check to pass
    no execution          the board authorizes and records only; mode arm is
                          08.09, orders 08.04, kill switch 08.08
    no look-ahead         every source is sliced to <= as_of; no wall clock enters
                          a verdict, an id or an expiry
    no invented evidence  a missing report is unavailable with a named reason; a
                          number is never made up
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date as _date
from datetime import datetime, timezone
from pathlib import Path

from records import (
    GOVERNANCE_AUTONOMY,
    GOVERNANCE_RECONSTRUCTION,
    GOVERNANCE_REVIEW,
    GOVERNANCE_SIGNOFF,
    stamp,
    validate,
)

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import AuditError, read_events  # noqa: E402

UTC = timezone.utc

COMPONENT_DIR = "10_governance/10_governance_board"
BOARD_SUBDIR = "board"
SIGNOFFS_DIR = "board/signoffs"
AUTONOMY_DIR = "board/autonomy"
REVIEWS_DIR = "board/reviews"
RECONSTRUCTIONS_DIR = "board/reconstructions"

REGISTRY_INDEX = "10_governance/01_model_registry/registry/index.json"
ACCESS_REPORT_DIR = "10_governance/02_access_control/access/report"
SECRETS_REPORT_DIR = "10_governance/03_secrets_governance/secrets/report"
COMPLIANCE_REPORT_DIR = "10_governance/04_policy_compliance/policy/report"
INCIDENT_INDEX = "10_governance/05_incident_log/incidents/index.json"
TRACE_INDEX = "10_governance/06_observability_tracing/tracing/index.json"
HEALTH_DIR = "10_governance/06_observability_tracing/observability/health"
RESTART_AUTH_DIR = "10_governance/07_backup_dr/dr/restart_auth"
BACKUP_MANIFEST_DIR = "10_governance/07_backup_dr/backup/manifests"
CHANGE_INDEX = "10_governance/08_change_management/changes/index.json"
SECURITY_REPORT_DIR = "10_governance/09_security_monitoring/security/report"
MODE_PATH = "08_risk_execution/09_mode_gate/state/mode.json"
KILL_PATH = "08_risk_execution/08_kill_switch/state/kill_switch.json"
AUDIT_DIR = "08_risk_execution/10_audit/audit"
CONFIRMATION_DIR = "08_risk_execution/04_order_routing/confirmations"
LIBRARY_INDEX = "07_strategy/04_strategy_library/library/index.json"
DECISION_DIR = "07_strategy/10_decision_gate/decision"
EPISODE_DIR = "09_learning_eval/01_experiment_registry/episodes"
PROMOTION_DIR = "09_learning_eval/06_retraining_queue/promotions"

LEVELS = ("observe", "analyse", "recommend", "paper", "micro_live", "live")
LEVEL_INDEX = {level: index for index, level in enumerate(LEVELS)}
LIVE_LEVELS = ("micro_live", "live")
MODE_LEVELS = ("paper", "micro_live", "live")

SIGNOFF_KINDS = ("promotion", "go_live", "periodic_review", "incident_closure", "policy_exception")
SIGNOFF_DECISIONS = ("approve", "reject", "abstain")
SIGNOFF_STATUSES = ("active", "expired", "rejected", "abstained")
TRANSITION_STATUSES = ("allowed", "blocked")
VERDICTS = ("ready_for_live", "ready_for_paper", "not_ready_for_live")

CHECK_NAMES = (
    "mode_paper_default",
    "kill_switch_clear",
    "open_incidents",
    "security",
    "model_registry",
    "strategy_library",
    "live_access_grant",
    "compliance_signoff",
    "secrets_governance",
    "backup_dr",
    "change_control",
    "observability",
    "human_signoff",
)
PAPER_CHECKS = ("mode_paper_default", "kill_switch_clear", "open_incidents", "security")
LIVE_CHECKS = tuple(name for name in CHECK_NAMES if name not in PAPER_CHECKS)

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
    "component": "10.10_governance_board",
    "levels": list(LEVELS),
    "live_levels": list(LIVE_LEVELS),
    "mode_levels": list(MODE_LEVELS),
    "signoff_kinds": list(SIGNOFF_KINDS),
    "signoff_decisions": list(SIGNOFF_DECISIONS),
    "signoff_statuses": list(SIGNOFF_STATUSES),
    "transition_statuses": list(TRANSITION_STATUSES),
    "verdicts": list(VERDICTS),
    "check_order": list(CHECK_NAMES),
    "paper_checks": list(PAPER_CHECKS),
    "live_checks": list(LIVE_CHECKS),
    "verdict_rule": {
        "ready_for_live": "every check passes",
        "ready_for_paper": "paper checks pass and no live check is fail (live gates only unavailable)",
        "not_ready_for_live": "a live check is fail or a paper safety check is not pass",
    },
    "signoff_id": "so-<sha256(kind|subject_ref|signed_at)[:16]>",
    "transition_id": "tr-<sha256(from|to|authorized_by|authorized_at)[:16]>",
    "autonomy_level": "latest allowed transition (authorized_at <= as_of) wins; else mode gate mode; else paper",
    "autonomy_rules": {
        "step": "escalation is exactly one level up; any step down is a de-escalation and always allowed",
        "human": "authorized_by must be a human actor; llm/agent/service/broker ids are rejected",
        "from_must_match": "from must equal the current autonomy level",
        "live_escalation": "into micro_live or live needs readiness verdict ready_for_live and an active human go_live sign-off",
        "blocked_is_recorded": "a refused escalation is still recorded (status blocked) with the failed checks",
    },
    "signoff_rules": {
        "human_signer": "signed_by must be a human actor (llm/agent/service/broker/model rejected)",
        "separation_of_duties": "signed_by != requested_by",
        "not_future": "requested_at <= signed_at <= as_of",
        "evidence": "an approve sign-off needs at least one evidence_ref",
        "expiry": "expires_at (optional) must be after signed_at; expired when expires_at date <= as_of",
        "immutable": "approve and reject are both immutable records",
    },
    "reconstruction_parts": [
        "decision_record",
        "pre_trade_snapshot",
        "registry_version",
        "audit_slice",
        "mode_at_decision",
        "approvals",
    ],
    "reconstruction_gaps": {
        "decision_record": "decision_record_missing",
        "pre_trade_snapshot": "pre_trade_snapshot_missing",
        "registry_version": "model_version_not_registered",
        "audit_slice": "audit_slice_missing",
        "mode_at_decision": "mode_at_decision_missing",
        "approvals": "approval_missing",
    },
    "writes": {
        "review": "board/reviews/<date>.json",
        "signoff": "board/signoffs/<signoff_id>.json",
        "autonomy": "board/autonomy/<transition_id>.json",
        "reconstruction": "board/reconstructions/<decision_id>.json",
    },
    "schemas": [
        GOVERNANCE_SIGNOFF,
        GOVERNANCE_REVIEW,
        GOVERNANCE_AUTONOMY,
        GOVERNANCE_RECONSTRUCTION,
    ],
    "no_execution": "the board authorizes and records only; it never arms a mode, sends an order or trips the kill switch",
}

LIMITS = {
    "human_signs_only": "signed_by and authorized_by must be a human actor — an llm, agent, service or broker id is rejected with exit 2 and nothing written",
    "separation_of_duties": "signed_by must differ from requested_by; the requester never approves its own request",
    "default_deny": "a missing source is unavailable, never pass; ready_for_live requires every check to pass; no override",
    "no_execution": "this component authorizes and records only; mode arm is 08.09, order routing 08.04, kill switch 08.08, promotion gate 09.06",
    "immutable_records": "sign-offs, autonomy transitions and reconstructions are create-only; a differing collision is a conflict (exit 1) and nothing is written",
    "append_only": "a correction is a new record; an existing record is never edited or deleted",
    "no_look_ahead": "only inputs dated <= as_of are read; sign-offs, transitions and expiries are measured against as_of; the wall clock never enters a verdict",
    "no_invented_evidence": "missing reports stay unavailable with a named reason; a number is never made up",
    "autonomy_explicit": "escalation is a single step up with human authorization; skip-ahead is blocked; de-escalation is always allowed",
    "blocked_is_recorded": "a refused escalation is recorded with status blocked and the failed checks as evidence",
    "reconstruction_from_snapshot": "explanation is rebuilt from the decision-time records only; each missing part becomes a named gap and completeness partial",
    "review_day_file": "board/reviews/<date>.json is re-derived from sources on every run; board records are never rewritten",
}

COMPLIANCE_REPORT_LIVE_READY = True


class GovernanceError(RuntimeError):
    """Raised when a source cannot be trusted or an immutable record conflicts."""


class GovernanceConflict(GovernanceError):
    """Raised when an existing immutable record differs from the one being written."""


class GovernanceFeedError(GovernanceError):
    """Raised when a --signoff / --autonomy feed is unusable."""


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
        raise GovernanceError(f"{label} unreadable: {target}")
    return doc


def _rel(apex_root, path):
    try:
        return Path(path).resolve().relative_to(Path(apex_root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _visible(doc, as_of):
    """None when the document is dated after as_of (or absent)."""
    if not isinstance(doc, dict):
        return None
    day = date_part(doc.get("as_of"))
    if day is not None and day > as_of:
        return None
    return doc


def _latest_dated(apex_root, folder_rel, as_of, label):
    folder = Path(apex_root) / folder_rel
    if not folder.exists():
        return None
    latest = None
    for path in sorted(folder.glob("????-??-??.json")):
        if not DATE_FILE_RE.match(path.name):
            continue
        day = date_part(path.stem)
        if day is None or day > as_of:
            continue
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise GovernanceError(f"{label} unreadable: {path.name}")
        latest = (f"{folder_rel}/{path.name}", doc)
    return latest


def _dated_docs(apex_root, folder_rel, as_of, label):
    folder = Path(apex_root) / folder_rel
    if not folder.exists():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise GovernanceError(f"{label} unreadable: {path.name}")
        day = date_part(doc.get("as_of"))
        if day is not None and day > as_of:
            continue
        out.append((f"{folder_rel}/{path.name}", doc))
    return out


def _audit_events(apex_root, as_of):
    audit_dir = Path(apex_root) / AUDIT_DIR
    if not audit_dir.exists():
        return []
    try:
        events = read_events(audit_dir)
    except AuditError as exc:
        raise GovernanceError(f"audit ledger unreadable: {exc}") from exc
    return [event for event in events if isinstance(event, dict) and within_as_of(event.get("ts"), as_of)]


# --------------------------------------------------------------- source loading


def load_state(apex_root, as_of):
    root = Path(apex_root)
    mode = _visible(_require_json(root / MODE_PATH, "mode state"), as_of)
    kill = _visible(_require_json(root / KILL_PATH, "kill switch state"), as_of)
    registry = _visible(_require_json(root / REGISTRY_INDEX, "registry index"), as_of)
    incident = _visible(_require_json(root / INCIDENT_INDEX, "incident index"), as_of)
    change_index = _visible(_require_json(root / CHANGE_INDEX, "change index"), as_of)
    library = _visible(_require_json(root / LIBRARY_INDEX, "strategy library index"), as_of)
    return {
        "mode": mode,
        "kill": kill,
        "registry": registry,
        "access": _latest_dated(root, ACCESS_REPORT_DIR, as_of, "access report"),
        "secrets": _latest_dated(root, SECRETS_REPORT_DIR, as_of, "secrets report"),
        "compliance": _latest_dated(root, COMPLIANCE_REPORT_DIR, as_of, "compliance report"),
        "incident": incident,
        "health": _latest_dated(root, HEALTH_DIR, as_of, "observability health"),
        "restart_auth": _latest_dated(root, RESTART_AUTH_DIR, as_of, "restart authorization"),
        "backup_manifests": _dated_docs(root, BACKUP_MANIFEST_DIR, as_of, "backup manifest"),
        "change_index": change_index,
        "security": _latest_dated(root, SECURITY_REPORT_DIR, as_of, "security report"),
        "library": library,
        "audit_events": _audit_events(root, as_of),
        "episodes": _dated_docs(root, EPISODE_DIR, as_of, "decision episode"),
        "promotions": _dated_docs(root, PROMOTION_DIR, as_of, "promotion record"),
    }


def _decision_records(apex_root, as_of):
    root = Path(apex_root) / DECISION_DIR
    if not root.exists():
        return {}
    out = {}
    for path in sorted(root.glob("*/*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            continue
        day = date_part(doc.get("as_of"))
        if day is None or day > as_of:
            continue
        instrument = doc.get("instrument") or path.parent.name
        out[(str(instrument), day)] = (_rel(apex_root, path), doc)
    return out


def _confirmations(apex_root, as_of):
    folder = Path(apex_root) / CONFIRMATION_DIR
    if not folder.exists():
        return []
    out = []
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            continue
        out.append((_rel(apex_root, path), doc))
    return out


# --------------------------------------------------------------- check helpers


def _check(name, status, ref, reason, detail=None):
    return {
        "name": name,
        "status": status,
        "ref": ref,
        "reason": reason,
        "detail": detail,
    }


def _check_mode(state):
    mode = state.get("mode")
    if mode is None:
        return _check(
            "mode_paper_default",
            "pass",
            MODE_PATH,
            None,
            "mode state missing or unreadable -> default paper (fail-closed)",
        )
    current = mode.get("mode")
    live_allowed = bool(mode.get("live_allowed"))
    if current in LIVE_LEVELS or live_allowed:
        return _check(
            "mode_paper_default",
            "fail",
            MODE_PATH,
            "mode_not_paper",
            f"mode={current} live_allowed={live_allowed}",
        )
    return _check(
        "mode_paper_default",
        "pass",
        MODE_PATH,
        None,
        f"mode={current} live_allowed={live_allowed}",
    )


def _check_kill_switch(state):
    kill = state.get("kill")
    if kill is None:
        return _check("kill_switch_clear", "unavailable", KILL_PATH, "kill_switch_state_missing", None)
    armed = bool(kill.get("armed")) or kill.get("status") == "armed" or bool(kill.get("trigger"))
    status = str(kill.get("status") or "unknown")
    if armed:
        return _check(
            "kill_switch_clear",
            "fail",
            KILL_PATH,
            "kill_switch_armed",
            f"status={status} armed={bool(kill.get('armed'))}",
        )
    if status == "clear":
        return _check(
            "kill_switch_clear",
            "pass",
            KILL_PATH,
            None,
            f"status={status} armed=False sequence={kill.get('sequence')}",
        )
    return _check("kill_switch_clear", "unavailable", KILL_PATH, f"kill_switch_{status}", None)


def _open_incident_count(index):
    if not isinstance(index, dict):
        return None
    rows = index.get("incidents")
    if not isinstance(rows, list):
        return None
    count = 0
    for row in rows:
        if isinstance(row, dict) and row.get("status") in ("open", "contained"):
            count += 1
    return count


def _check_incidents(state):
    index = state.get("incident")
    if index is None:
        return _check("open_incidents", "unavailable", INCIDENT_INDEX, "incident_index_missing", None)
    count = _open_incident_count(index)
    if count is None:
        return _check("open_incidents", "unavailable", INCIDENT_INDEX, "incident_index_unreadable", None)
    if count > 0:
        return _check("open_incidents", "fail", INCIDENT_INDEX, f"open_incidents:{count}", None)
    return _check("open_incidents", "pass", INCIDENT_INDEX, None, "0 open incidents")


def _check_security(state):
    doc = state.get("security")
    if doc is None:
        return _check("security", "unavailable", SECURITY_REPORT_DIR, "security_report_unavailable", None)
    ref, report = doc
    status = report.get("status")
    if status == "no_alerts":
        return _check("security", "pass", ref, None, "0 alerts")
    if status == "alerts_open":
        return _check("security", "fail", ref, "security_alerts_open", f"open_alerts={report.get('open_alerts')}")
    return _check("security", "unavailable", ref, f"security_{status or 'unavailable'}", None)


def _check_registry(state):
    registry = state.get("registry")
    if registry is None:
        return _check("model_registry", "unavailable", REGISTRY_INDEX, "registry_index_missing", None)
    status = registry.get("status")
    allowlist = registry.get("allowlist") if isinstance(registry.get("allowlist"), list) else []
    if status == "available" and allowlist:
        return _check(
            "model_registry",
            "pass",
            REGISTRY_INDEX,
            None,
            f"allowlist={len(allowlist)}",
        )
    return _check(
        "model_registry",
        "fail",
        REGISTRY_INDEX,
        "model_registry_empty",
        f"status={status} allowlist={len(allowlist)}",
    )


def _check_library(state):
    library = state.get("library")
    if library is None:
        return _check("strategy_library", "unavailable", LIBRARY_INDEX, "strategy_library_unavailable", None)
    state_label = library.get("library_state")
    total = library.get("total")
    validated = (library.get("validation") or {}).get("validated_ids") if isinstance(library.get("validation"), dict) else None
    validated_count = len(validated) if isinstance(validated, list) else 0
    if state_label == "empty" or not total or validated_count == 0:
        return _check(
            "strategy_library",
            "fail",
            LIBRARY_INDEX,
            "strategy_library_empty",
            f"library_state={state_label} total={total} validated={validated_count}",
        )
    return _check("strategy_library", "pass", LIBRARY_INDEX, None, f"total={total} validated={validated_count}")


def _check_access(state):
    doc = state.get("access")
    if doc is None:
        return _check("live_access_grant", "unavailable", ACCESS_REPORT_DIR, "access_report_missing", None)
    ref, report = doc
    live_grants = report.get("live_grants")
    try:
        live_grants = int(live_grants)
    except (TypeError, ValueError):
        live_grants = 0
    if live_grants > 0:
        return _check("live_access_grant", "pass", ref, None, f"live_grants={live_grants}")
    return _check(
        "live_access_grant",
        "fail",
        ref,
        "live_access_grant_missing",
        f"live_grants={live_grants}",
    )


def _check_compliance(state):
    doc = state.get("compliance")
    if doc is None:
        return _check("compliance_signoff", "unavailable", COMPLIANCE_REPORT_DIR, "compliance_report_missing", None)
    ref, report = doc
    if report.get("live_ready") is True:
        return _check("compliance_signoff", "pass", ref, None, f"status={report.get('status')} live_ready=True")
    return _check(
        "compliance_signoff",
        "fail",
        ref,
        "compliance_not_live_ready",
        f"status={report.get('status')} live_ready=false",
    )


def _check_secrets(state):
    doc = state.get("secrets")
    if doc is None:
        return _check("secrets_governance", "unavailable", SECRETS_REPORT_DIR, "secrets_report_missing", None)
    ref, report = doc
    status = report.get("status")
    leak = report.get("leak_scan") if isinstance(report.get("leak_scan"), dict) else {}
    findings = leak.get("findings") if isinstance(leak.get("findings"), list) else []
    if findings:
        return _check(
            "secrets_governance",
            "fail",
            ref,
            "secret_leak_findings",
            f"findings={len(findings)}",
        )
    if status in ("ok", "active", "available"):
        return _check("secrets_governance", "pass", ref, None, f"status={status}")
    return _check(
        "secrets_governance",
        "unavailable",
        ref,
        f"secrets_governance_{status or 'unavailable'}",
        f"status={status}",
    )


def _check_backup(state):
    doc = state.get("restart_auth")
    manifests = state.get("backup_manifests") or []
    if doc is None:
        if manifests:
            return _check(
                "backup_dr",
                "unavailable",
                RESTART_AUTH_DIR,
                "restart_auth_missing",
                f"backups={len(manifests)} but no restart authorization record",
            )
        return _check(
            "backup_dr",
            "unavailable",
            RESTART_AUTH_DIR,
            "backup_unavailable",
            "0 backups, 0 restore tests, no restart authorization",
        )
    ref, auth = doc
    status = auth.get("status")
    if status == "authorized" and auth.get("passed") is True:
        return _check("backup_dr", "pass", ref, None, "restart authorized")
    if status == "blocked":
        blocked = auth.get("blocked_by") if isinstance(auth.get("blocked_by"), list) else []
        return _check("backup_dr", "fail", ref, "restart_blocked", f"blocked_by={blocked}")
    return _check("backup_dr", "unavailable", ref, "backup_unavailable", f"restart_auth status={status}")


def _check_change(state):
    index = state.get("change_index")
    if index is None:
        return _check("change_control", "unavailable", CHANGE_INDEX, "change_control_unavailable", None)
    status = index.get("status")
    if status != "available":
        return _check("change_control", "unavailable", CHANGE_INDEX, "change_control_unavailable", f"status={status}")
    pending = index.get("pending_approval") if isinstance(index.get("pending_approval"), list) else []
    failed = index.get("failed_verification") if isinstance(index.get("failed_verification"), list) else []
    if pending:
        return _check("change_control", "fail", CHANGE_INDEX, "unapproved_changes_pending", f"pending={len(pending)}")
    if failed:
        return _check("change_control", "fail", CHANGE_INDEX, "failed_change_verification", f"failed={len(failed)}")
    return _check("change_control", "pass", CHANGE_INDEX, None, "no pending or failed change")


def _check_observability(state):
    doc = state.get("health")
    if doc is None:
        return _check("observability", "unavailable", HEALTH_DIR, "observability_unavailable", None)
    ref, health = doc
    status = health.get("status")
    if status in ("pass", "ok"):
        return _check("observability", "pass", ref, None, f"status={status}")
    return _check("observability", "unavailable", ref, f"observability_{status or 'unavailable'}", f"status={status}")


def effective_signoff_status(doc, as_of):
    decision = doc.get("decision")
    if decision == "reject":
        return "rejected"
    if decision == "abstain":
        return "abstained"
    expires_at = doc.get("expires_at")
    if expires_at is not None:
        day = date_part(expires_at)
        if day is not None and day <= as_of:
            return "expired"
    return "active"


def _check_human_signoff(signoffs, as_of):
    go_live = [
        doc
        for doc in signoffs
        if doc.get("kind") == "go_live" and within_as_of(doc.get("signed_at"), as_of)
    ]
    active = [doc for doc in go_live if effective_signoff_status(doc, as_of) == "active"]
    if active:
        latest = sorted(active, key=lambda doc: (str(doc.get("signed_at")), str(doc.get("signoff_id"))))[-1]
        return _check(
            "human_signoff",
            "pass",
            f"{SIGNOFFS_DIR}/{latest.get('signoff_id')}.json",
            None,
            f"active go_live sign-off by {latest.get('signed_by')} at {latest.get('signed_at')}",
        )
    expired = [doc for doc in go_live if effective_signoff_status(doc, as_of) == "expired"]
    rejected = [doc for doc in go_live if effective_signoff_status(doc, as_of) == "rejected"]
    if rejected:
        latest = sorted(rejected, key=lambda doc: (str(doc.get("signed_at")), str(doc.get("signoff_id"))))[-1]
        return _check(
            "human_signoff",
            "fail",
            f"{SIGNOFFS_DIR}/{latest.get('signoff_id')}.json",
            "human_signoff_rejected",
            f"latest go_live sign-off rejected by {latest.get('signed_by')}",
        )
    if expired:
        latest = sorted(expired, key=lambda doc: (str(doc.get("signed_at")), str(doc.get("signoff_id"))))[-1]
        return _check(
            "human_signoff",
            "fail",
            f"{SIGNOFFS_DIR}/{latest.get('signoff_id')}.json",
            "human_signoff_expired",
            f"go_live sign-off expired at {latest.get('expires_at')}",
        )
    return _check("human_signoff", "unavailable", SIGNOFFS_DIR, "human_signoff_missing", "0 go_live sign-offs")


def build_checks(state, signoffs, as_of):
    checks = [
        _check_mode(state),
        _check_kill_switch(state),
        _check_incidents(state),
        _check_security(state),
        _check_registry(state),
        _check_library(state),
        _check_access(state),
        _check_compliance(state),
        _check_secrets(state),
        _check_backup(state),
        _check_change(state),
        _check_observability(state),
        _check_human_signoff(signoffs, as_of),
    ]
    return checks


def compute_verdict(checks):
    by_name = {check["name"]: check["status"] for check in checks}
    if all(status == "pass" for status in by_name.values()):
        return "ready_for_live"
    paper_blocked = any(by_name.get(name) != "pass" for name in PAPER_CHECKS)
    live_failed = any(by_name.get(name) == "fail" for name in LIVE_CHECKS)
    if not paper_blocked and not live_failed:
        return "ready_for_paper"
    return "not_ready_for_live"


# --------------------------------------------------------------------- autonomy


def derive_autonomy(state, transitions, as_of):
    mode = state.get("mode")
    observed = "paper"
    if isinstance(mode, dict) and mode.get("mode") in MODE_LEVELS:
        observed = mode.get("mode")
    allowed = [
        doc
        for doc in transitions
        if doc.get("status") == "allowed" and within_as_of(doc.get("authorized_at"), as_of)
    ]
    if allowed:
        latest = sorted(allowed, key=lambda doc: (str(doc.get("authorized_at")), str(doc.get("transition_id"))))[-1]
        return {
            "level": latest.get("to"),
            "source": "transition",
            "ref": f"{AUTONOMY_DIR}/{latest.get('transition_id')}.json",
            "observed_mode": observed,
        }
    return {
        "level": observed,
        "source": "mode_state",
        "ref": MODE_PATH if mode is not None else None,
        "observed_mode": observed,
    }


def next_level(level):
    index = LEVEL_INDEX.get(level)
    if index is None or index + 1 >= len(LEVELS):
        return None
    return LEVELS[index + 1]


# ----------------------------------------------------------------- feed parsers


def load_feed_items(path, label):
    """Read a JSON / JSONL feed. Raises GovernanceFeedError for unusable input."""
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise GovernanceFeedError(f"--{label} feed not found: {source}")
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise GovernanceFeedError(f"--{label} feed unreadable: {exc}") from exc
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
                for key in ("items", "signoffs", "transitions"):
                    if isinstance(parsed.get(key), list):
                        return parsed[key]
            return [parsed]
        return [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        raise GovernanceFeedError(f"--{label} feed unreadable: {exc}") from exc


def _string_list(value, label):
    if value is None:
        return []
    if not isinstance(value, list):
        raise GovernanceFeedError(f"{label} must be a list")
    out = []
    for item in value:
        if isinstance(item, (dict, list)):
            out.append(canonical_json(item))
        elif item is not None:
            out.append(str(item).strip())
    return [item for item in out if item]


def signoff_id_for(kind, subject_ref, signed_at):
    return "so-" + digest16("|".join((str(kind), str(subject_ref), str(signed_at))))


def normalise_signoff_feed_item(raw, as_of):
    """Validate one --signoff feed item into an immutable sign-off record."""
    if not isinstance(raw, dict):
        raise GovernanceFeedError("signoff feed item must be an object")
    kind = raw.get("kind")
    if kind not in SIGNOFF_KINDS:
        raise GovernanceFeedError(f"signoff kind must be one of {list(SIGNOFF_KINDS)}")
    subject_ref = raw.get("subject_ref")
    if not isinstance(subject_ref, str) or not subject_ref.strip():
        raise GovernanceFeedError("signoff missing subject_ref")
    subject_ref = subject_ref.strip()

    requested_by = raw.get("requested_by")
    if not isinstance(requested_by, str) or not requested_by.strip():
        raise GovernanceFeedError("signoff missing requested_by")
    requested_by = requested_by.strip()
    requested_at = raw.get("requested_at")
    if parse_ts(requested_at) is None:
        raise GovernanceFeedError("signoff has invalid requested_at")
    if not within_as_of(requested_at, as_of):
        raise GovernanceFeedError("signoff requested_at is after as_of")

    signed_by = raw.get("signed_by")
    if not isinstance(signed_by, str) or not signed_by.strip():
        raise GovernanceFeedError("signoff missing signed_by")
    signed_by = signed_by.strip()
    if not is_human_actor(signed_by):
        raise GovernanceFeedError(f"signoff signed_by must be a human actor, got {signed_by!r}")
    if signed_by.lower() == requested_by.lower():
        raise GovernanceFeedError("separation of duties: signed_by must differ from requested_by")

    signed_at = raw.get("signed_at")
    if parse_ts(signed_at) is None:
        raise GovernanceFeedError("signoff has invalid signed_at")
    if not within_as_of(signed_at, as_of):
        raise GovernanceFeedError("signoff signed_at is after as_of")
    if parse_ts(signed_at) < parse_ts(requested_at):
        raise GovernanceFeedError("signoff signed_at is before requested_at")

    decision = raw.get("decision")
    if decision not in SIGNOFF_DECISIONS:
        raise GovernanceFeedError(f"signoff decision must be one of {list(SIGNOFF_DECISIONS)}")

    conditions = _string_list(raw.get("conditions"), "conditions")
    evidence_refs = _string_list(raw.get("evidence_refs"), "evidence_refs")
    if decision == "approve" and not evidence_refs:
        raise GovernanceFeedError("an approve sign-off requires at least one evidence ref")

    expires_at = raw.get("expires_at")
    if expires_at is not None:
        if parse_ts(expires_at) is None:
            raise GovernanceFeedError("signoff expires_at is not a valid timestamp")
        if parse_ts(expires_at) <= parse_ts(signed_at):
            raise GovernanceFeedError("signoff expires_at must be after signed_at")

    expected_id = signoff_id_for(kind, subject_ref, signed_at)
    signoff_id = raw.get("signoff_id") or expected_id
    if raw.get("signoff_id") is not None and signoff_id != expected_id:
        raise GovernanceFeedError(
            "signoff_id is derived from kind|subject_ref|signed_at; leave it unset or pass the derived id"
        )

    payload = {
        "signoff_id": signoff_id,
        "kind": kind,
        "subject_ref": subject_ref,
        "requested_by": requested_by,
        "requested_at": requested_at,
        "signed_by": signed_by,
        "signed_at": signed_at,
        "decision": decision,
        "conditions": conditions,
        "evidence_refs": evidence_refs,
        "status": None,
        "expires_at": expires_at,
    }
    payload["status"] = effective_signoff_status(payload, as_of)
    record = stamp(payload, GOVERNANCE_SIGNOFF)
    validate(record)
    return record


def transition_id_for(source, target, authorized_by, authorized_at):
    return "tr-" + digest16("|".join((str(source), str(target), str(authorized_by), str(authorized_at))))


def _transition_check(name, passed, reason, evidence_ref=None):
    return {"name": name, "passed": bool(passed), "reason": reason, "evidence_ref": evidence_ref}


def evaluate_transition(raw, as_of, current_level, review_verdict, signoffs):
    """Turn one --autonomy feed item into an allowed / blocked transition record."""
    if not isinstance(raw, dict):
        raise GovernanceFeedError("autonomy feed item must be an object")
    source = raw.get("from")
    target = raw.get("to")
    if source not in LEVELS:
        raise GovernanceFeedError(f"autonomy from must be one of {list(LEVELS)}")
    if target not in LEVELS:
        raise GovernanceFeedError(f"autonomy to must be one of {list(LEVELS)}")
    authorized_by = raw.get("authorized_by")
    if not isinstance(authorized_by, str) or not authorized_by.strip():
        raise GovernanceFeedError("autonomy transition missing authorized_by")
    authorized_by = authorized_by.strip()
    if not is_human_actor(authorized_by):
        raise GovernanceFeedError(f"autonomy authorized_by must be a human actor, got {authorized_by!r}")
    authorized_at = raw.get("authorized_at")
    if parse_ts(authorized_at) is None:
        raise GovernanceFeedError("autonomy transition has invalid authorized_at")
    if not within_as_of(authorized_at, as_of):
        raise GovernanceFeedError("autonomy transition authorized_at is after as_of")
    reason_text = raw.get("reason")
    if reason_text is not None and (not isinstance(reason_text, str) or not reason_text.strip()):
        raise GovernanceFeedError("autonomy reason must be a non-empty string or null")

    source_index = LEVEL_INDEX[source]
    target_index = LEVEL_INDEX[target]
    checks = []
    checks.append(
        _transition_check(
            "from_matches_state",
            source == current_level,
            None if source == current_level else f"state_is_{current_level}",
            "autonomy_state",
        )
    )
    checks.append(_transition_check("human_authorization", True, None, f"human:{authorized_by}"))

    if target_index < source_index:
        direction = "de_escalation"
        checks.append(_transition_check("step_rule", True, None, "de_escalation_always_allowed"))
    elif target_index == source_index:
        direction = "no_change"
        checks.append(_transition_check("step_rule", False, "same_level", None))
    else:
        direction = "escalation"
        single_step = target_index == source_index + 1
        checks.append(_transition_check("step_rule", single_step, None if single_step else "step_size_must_be_one", None))
        if target in LIVE_LEVELS:
            readiness_ok = review_verdict == "ready_for_live"
            checks.append(
                _transition_check(
                    "readiness_review",
                    readiness_ok,
                    None if readiness_ok else f"review_verdict_{review_verdict}",
                    "board/reviews",
                )
            )
            active = [
                doc
                for doc in signoffs
                if doc.get("kind") == "go_live"
                and doc.get("decision") == "approve"
                and within_as_of(doc.get("signed_at"), as_of)
                and effective_signoff_status(doc, as_of) == "active"
            ]
            checks.append(
                _transition_check(
                    "human_signoff",
                    bool(active),
                    None if active else "go_live_signoff_missing",
                    f"{SIGNOFFS_DIR}/{active[0]['signoff_id']}.json" if active else None,
                )
            )

    failed = [check for check in checks if not check["passed"]]
    status = "allowed" if not failed else "blocked"
    reason = None if status == "allowed" else failed[0]["reason"]

    payload = {
        "transition_id": transition_id_for(source, target, authorized_by, authorized_at),
        "from": source,
        "to": target,
        "authorized_by": authorized_by,
        "authorized_at": authorized_at,
        "checks": checks,
        "status": status,
        "reason": reason,
        "direction": direction,
        "requested_reason": reason_text.strip() if isinstance(reason_text, str) else None,
    }
    record = stamp(payload, GOVERNANCE_AUTONOMY)
    validate(record)
    return record


# --------------------------------------------------------------- reconstruction


def _decision_day_part(episode):
    return date_part(episode.get("as_of"))


def _audit_ref(event):
    month = (date_part(event.get("ts")) or "")[:7]
    return f"{AUDIT_DIR}/{month}.jsonl#{event.get('event_id')}"


def build_reconstruction(apex_root, state, episode, as_of, decisions, confirmations):
    decision_id = episode.get("decision_id")
    instrument = episode.get("instrument")
    decision_day = _decision_day_part(episode)
    parts = []
    gaps = []

    source_record = episode.get("source_record") if isinstance(episode.get("source_record"), dict) else {}
    decision_path = source_record.get("path")
    decision_hit = None
    if isinstance(decision_path, str):
        doc = read_json(Path(apex_root) / decision_path)
        if isinstance(doc, dict):
            decision_hit = (decision_path, doc)
    if decision_hit is None and instrument and decision_day:
        decision_hit = decisions.get((str(instrument), decision_day))

    if decision_hit is not None:
        ref, doc = decision_hit
        parts.append(
            {
                "name": "decision_record",
                "available": True,
                "ref": ref,
                "digest": digest16(canonical_json(doc)),
                "detail": f"decision={doc.get('decision')} reason={doc.get('reason')}",
            }
        )
    else:
        parts.append({"name": "decision_record", "available": False, "ref": None, "digest": None, "detail": None})
        gaps.append("decision_record_missing")

    snapshot = episode.get("pre_snapshot")
    episode_ref = None
    if instrument and decision_day:
        episode_path = Path(apex_root) / EPISODE_DIR / f"{episode.get('episode_id')}.json"
        if episode_path.exists():
            episode_ref = _rel(apex_root, episode_path)
    if isinstance(snapshot, dict) and snapshot.get("available") is not False:
        parts.append(
            {
                "name": "pre_trade_snapshot",
                "available": True,
                "ref": episode_ref,
                "digest": episode.get("pre_snapshot_digest"),
                "detail": f"decision={snapshot.get('decision')} reason={snapshot.get('reason')}",
            }
        )
    else:
        parts.append({"name": "pre_trade_snapshot", "available": False, "ref": episode_ref, "digest": None, "detail": None})
        gaps.append("pre_trade_snapshot_missing")

    registry = state.get("registry")
    allowlist = registry.get("allowlist") if isinstance(registry, dict) and isinstance(registry.get("allowlist"), list) else []
    if registry is not None and allowlist:
        parts.append(
            {
                "name": "registry_version",
                "available": True,
                "ref": REGISTRY_INDEX,
                "digest": digest16(canonical_json(allowlist)),
                "detail": f"allowlist={len(allowlist)}",
            }
        )
    else:
        parts.append(
            {
                "name": "registry_version",
                "available": False,
                "ref": REGISTRY_INDEX if registry is not None else None,
                "digest": None,
                "detail": "registry_empty: no allowlisted model/strategy version",
            }
        )
        gaps.append("model_version_not_registered")

    audit_slice = []
    for event in state.get("audit_events") or []:
        if date_part(event.get("ts")) != decision_day:
            continue
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if payload.get("instrument") == instrument or (
            payload.get("instrument") is None and payload.get("as_of") == episode.get("as_of")
        ):
            audit_slice.append(event)
    if audit_slice:
        parts.append(
            {
                "name": "audit_slice",
                "available": True,
                "ref": [_audit_ref(event) for event in audit_slice],
                "digest": None,
                "detail": f"{len(audit_slice)} audit event(s) on {decision_day}",
            }
        )
        mode_value = audit_slice[0].get("mode")
        parts.append(
            {
                "name": "mode_at_decision",
                "available": True,
                "ref": _audit_ref(audit_slice[0]),
                "digest": None,
                "detail": f"mode={mode_value}",
            }
        )
    else:
        parts.append({"name": "audit_slice", "available": False, "ref": None, "digest": None, "detail": None})
        gaps.append("audit_slice_missing")
        parts.append({"name": "mode_at_decision", "available": False, "ref": None, "digest": None, "detail": None})
        gaps.append("mode_at_decision_missing")

    decision_doc = decision_hit[1] if decision_hit is not None else {}
    decision_kind = decision_doc.get("decision")
    matched_confirmations = []
    for ref, doc in confirmations:
        if instrument and (doc.get("instrument") == instrument or doc.get("broker_symbol") == instrument):
            matched_confirmations.append((ref, doc))
    if decision_kind == "no_trade":
        parts.append(
            {
                "name": "approvals",
                "available": True,
                "ref": None,
                "digest": None,
                "detail": "not_applicable: no_trade decision — no order approval required",
            }
        )
    elif matched_confirmations:
        parts.append(
            {
                "name": "approvals",
                "available": True,
                "ref": [ref for ref, _ in matched_confirmations],
                "digest": None,
                "detail": f"{len(matched_confirmations)} human confirmation(s)",
            }
        )
    else:
        parts.append({"name": "approvals", "available": False, "ref": None, "digest": None, "detail": None})
        gaps.append("approval_missing")

    completeness = "complete" if not gaps else "partial"
    payload = {
        "decision_id": decision_id,
        "trade_id": None,
        "instrument": instrument,
        "decision_as_of": episode.get("as_of"),
        "reconstructed_at": as_of,
        "completeness": completeness,
        "parts": parts,
        "gaps": gaps,
        "episode_ref": episode_ref,
    }
    record = stamp(payload, GOVERNANCE_RECONSTRUCTION)
    validate(record)
    return record


# ------------------------------------------------------------------- existing


def _load_board_records(board_dir, subdir, schema, id_key):
    folder = Path(board_dir) / subdir
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if not isinstance(doc, dict):
            raise GovernanceError(f"{subdir} record unreadable: {path.name}")
        if doc.get("schema") != schema:
            raise GovernanceError(f"{subdir} record {path.name} has schema {doc.get('schema')!r}")
        if doc.get(id_key) != path.stem:
            raise GovernanceError(f"{subdir} record {path.name} {id_key} mismatch")
        try:
            validate(doc)
        except ValueError as exc:
            raise GovernanceError(f"{subdir} record {path.name}: {exc}") from exc
        records.append(doc)
    return records


# -------------------------------------------------------------------- review


def _sources_checked(state, signoffs, transitions, episodes):
    def row(name, path, available, detail):
        return {"name": name, "path": path, "available": bool(available), "detail": detail}

    mode = state.get("mode")
    kill = state.get("kill")
    registry = state.get("registry")
    access = state.get("access")
    secrets = state.get("secrets")
    compliance = state.get("compliance")
    incident = state.get("incident")
    health = state.get("health")
    restart = state.get("restart_auth")
    change = state.get("change_index")
    security = state.get("security")
    library = state.get("library")
    audit = state.get("audit_events") or []
    return [
        row(
            "mode_gate",
            MODE_PATH,
            mode is not None,
            f"mode={mode.get('mode')} live_allowed={mode.get('live_allowed')}" if mode else "no mode state <= as_of",
        ),
        row(
            "kill_switch",
            KILL_PATH,
            kill is not None,
            f"status={kill.get('status')} armed={bool(kill.get('armed'))}" if kill else "no kill switch state",
        ),
        row(
            "model_registry",
            REGISTRY_INDEX,
            registry is not None,
            f"status={registry.get('status')} allowlist={len(registry.get('allowlist') or [])}" if registry else "no registry index",
        ),
        row("access_report", ACCESS_REPORT_DIR, access is not None, access[0] if access else "no report <= as_of"),
        row("secrets_report", SECRETS_REPORT_DIR, secrets is not None, secrets[0] if secrets else "no report <= as_of"),
        row("compliance_report", COMPLIANCE_REPORT_DIR, compliance is not None, compliance[0] if compliance else "no report <= as_of"),
        row(
            "incident_index",
            INCIDENT_INDEX,
            incident is not None,
            f"status={incident.get('status')} open={_open_incident_count(incident)}" if incident else "no incident index",
        ),
        row("observability_health", HEALTH_DIR, health is not None, health[0] if health else "no health report <= as_of"),
        row(
            "backup_dr",
            RESTART_AUTH_DIR,
            restart is not None or bool(state.get("backup_manifests")),
            (restart[0] + f" status={restart[1].get('status')}") if restart else "0 backups, 0 restart authorizations",
        ),
        row("change_index", CHANGE_INDEX, change is not None, f"status={change.get('status')}" if change else "no change index"),
        row("security_report", SECURITY_REPORT_DIR, security is not None, security[0] if security else "no security report <= as_of"),
        row(
            "strategy_library",
            LIBRARY_INDEX,
            library is not None,
            f"library_state={library.get('library_state')} total={library.get('total')}" if library else "no library index",
        ),
        row("audit_ledger", AUDIT_DIR, True, f"{len(audit)} event(s) <= as_of"),
        row("decision_episodes", EPISODE_DIR, bool(episodes), f"{len(episodes)} episode(s) <= as_of"),
        row("promotions", PROMOTION_DIR, bool(state.get("promotions")), f"{len(state.get('promotions') or [])} promotion(s)"),
        row("board_signoffs", SIGNOFFS_DIR, bool(signoffs), f"{len(signoffs)} sign-off record(s)"),
        row("board_transitions", AUTONOMY_DIR, bool(transitions), f"{len(transitions)} transition record(s)"),
    ]


def _signoff_summary(doc, as_of):
    return {
        "signoff_id": doc.get("signoff_id"),
        "kind": doc.get("kind"),
        "subject_ref": doc.get("subject_ref"),
        "signed_by": doc.get("signed_by"),
        "signed_at": doc.get("signed_at"),
        "decision": doc.get("decision"),
        "status": effective_signoff_status(doc, as_of),
        "expires_at": doc.get("expires_at"),
    }


def build_review(as_of, state, signoffs, transitions, autonomy, episodes):
    checks = build_checks(state, signoffs, as_of)
    verdict = compute_verdict(checks)
    open_conditions = [check["reason"] or check["name"] for check in checks if check["status"] != "pass"]
    digest_source = [
        {"name": check["name"], "status": check["status"], "reason": check["reason"]} for check in checks
    ]
    evidence_digest = digest16(canonical_json(digest_source))

    visible_signoffs = [doc for doc in signoffs if within_as_of(doc.get("signed_at"), as_of)]
    visible_signoffs.sort(key=lambda doc: (str(doc.get("signed_at")), str(doc.get("signoff_id"))))
    by_kind = {kind: 0 for kind in SIGNOFF_KINDS}
    by_status = {status: 0 for status in SIGNOFF_STATUSES}
    for doc in visible_signoffs:
        if doc.get("kind") in by_kind:
            by_kind[doc["kind"]] += 1
        status = effective_signoff_status(doc, as_of)
        by_status[status] = by_status.get(status, 0) + 1

    payload = {
        "as_of": as_of,
        "autonomy_level": autonomy["level"],
        "autonomy": {
            "level": autonomy["level"],
            "source": autonomy["source"],
            "ref": autonomy["ref"],
            "observed_mode": autonomy["observed_mode"],
            "next_stage": next_level(autonomy["level"]),
        },
        "verdict": verdict,
        "checks": checks,
        "open_conditions": open_conditions,
        "signoffs": [_signoff_summary(doc, as_of) for doc in visible_signoffs],
        "counts": {
            "signoffs": len(visible_signoffs),
            "by_kind": by_kind,
            "by_status": by_status,
            "transitions": len([doc for doc in transitions if within_as_of(doc.get("authorized_at"), as_of)]),
            "reconstructions_possible": len(episodes),
        },
        "evidence_digest": evidence_digest,
        "sources_checked": _sources_checked(state, signoffs, transitions, episodes),
        "spec": SPEC,
        "limits": LIMITS,
    }
    record = stamp(payload, GOVERNANCE_REVIEW)
    validate(record)
    return record


# ------------------------------------------------------------------- writing


def write_immutable(path, record):
    """Create-only write. Returns 'written' or 'duplicate'; conflict raises."""
    path = Path(path)
    validate(record)
    if path.exists():
        existing = read_json(path)
        if existing is None:
            raise GovernanceConflict(f"existing record unreadable: {path.name}")
        if canonical_json(existing) == canonical_json(record):
            return "duplicate"
        raise GovernanceConflict(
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
        raise GovernanceConflict(f"existing record unreadable: {path.name}")
    if canonical_json(existing) != canonical_json(record):
        raise GovernanceConflict(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )


def write_day_file(path, record):
    validate(record)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


# -------------------------------------------------------------------- runner


def _dedupe_key(record, id_key):
    return record.get(id_key)


def run_governance_board(
    apex_root,
    as_of,
    *,
    write=True,
    out_root=None,
    signoff_feed_items=None,
    autonomy_feed_items=None,
    reconstruct_ids=None,
):
    apex_root = Path(apex_root)
    day = date_part(as_of)
    if day is None:
        raise GovernanceFeedError(f"as_of must be YYYY-MM-DD, got {as_of!r}")
    out = Path(out_root) if out_root else apex_root / COMPONENT_DIR
    board_dir = out / BOARD_SUBDIR

    state = load_state(apex_root, day)
    existing_signoffs = _load_board_records(board_dir, "signoffs", GOVERNANCE_SIGNOFF, "signoff_id")
    existing_transitions = _load_board_records(board_dir, "autonomy", GOVERNANCE_AUTONOMY, "transition_id")
    existing_reconstructions = _load_board_records(
        board_dir, "reconstructions", GOVERNANCE_RECONSTRUCTION, "decision_id"
    )

    # 1. sign-off feed
    new_signoffs = []
    signoffs_by_id = {doc["signoff_id"]: doc for doc in existing_signoffs}
    for raw in signoff_feed_items or []:
        record = normalise_signoff_feed_item(raw, day)
        current = signoffs_by_id.get(record["signoff_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise GovernanceConflict(
                    f"signoff {record['signoff_id']} already exists with different content — nothing written"
                )
            continue
        clash = next((item for item in new_signoffs if item["signoff_id"] == record["signoff_id"]), None)
        if clash is not None:
            if canonical_json(clash) != canonical_json(record):
                raise GovernanceConflict(
                    f"signoff {record['signoff_id']} appears twice with different content — nothing written"
                )
            continue
        new_signoffs.append(record)
        signoffs_by_id[record["signoff_id"]] = record
    all_signoffs = list(existing_signoffs) + new_signoffs

    # 2. autonomy transitions, applied in feed order
    autonomy = derive_autonomy(state, existing_transitions, day)
    new_transitions = []
    transitions_by_id = {doc["transition_id"]: doc for doc in existing_transitions}
    preview_checks = build_checks(state, all_signoffs, day)
    preview_verdict = compute_verdict(preview_checks)
    for raw in autonomy_feed_items or []:
        record = evaluate_transition(raw, day, autonomy["level"], preview_verdict, all_signoffs)
        current = transitions_by_id.get(record["transition_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise GovernanceConflict(
                    f"transition {record['transition_id']} already exists with different content — nothing written"
                )
            continue
        clash = next((item for item in new_transitions if item["transition_id"] == record["transition_id"]), None)
        if clash is not None:
            if canonical_json(clash) != canonical_json(record):
                raise GovernanceConflict(
                    f"transition {record['transition_id']} appears twice with different content — nothing written"
                )
            continue
        new_transitions.append(record)
        transitions_by_id[record["transition_id"]] = record
        if record["status"] == "allowed":
            autonomy = {
                "level": record["to"],
                "source": "transition",
                "ref": f"{AUTONOMY_DIR}/{record['transition_id']}.json",
                "observed_mode": autonomy["observed_mode"],
            }
            preview_checks = build_checks(state, all_signoffs, day)
            preview_verdict = compute_verdict(preview_checks)
    all_transitions = list(existing_transitions) + new_transitions

    # 3. reconstruction per decision episode <= as_of
    episodes = [episode for _, episode in (state.get("episodes") or [])]
    episodes.sort(key=lambda ep: (str(ep.get("as_of")), str(ep.get("decision_id"))))
    if reconstruct_ids:
        wanted = {str(item) for item in reconstruct_ids}
        episodes = [ep for ep in episodes if str(ep.get("decision_id")) in wanted]
    decisions = _decision_records(apex_root, day)
    confirmations = _confirmations(apex_root, day)
    existing_rec_by_id = {doc["decision_id"]: doc for doc in existing_reconstructions}
    new_reconstructions = []
    for episode in episodes:
        record = build_reconstruction(apex_root, state, episode, day, decisions, confirmations)
        current = existing_rec_by_id.get(record["decision_id"])
        if current is not None:
            if canonical_json(current) != canonical_json(record):
                raise GovernanceConflict(
                    f"reconstruction {record['decision_id']} already exists with different content — nothing written"
                )
            continue
        new_reconstructions.append(record)
        existing_rec_by_id[record["decision_id"]] = record

    # 4. review + conflict pre-check, then write everything
    review = build_review(day, state, all_signoffs, all_transitions, autonomy, episodes)

    for record in new_signoffs:
        check_conflict(board_dir / "signoffs" / f"{record['signoff_id']}.json", record)
    for record in new_transitions:
        check_conflict(board_dir / "autonomy" / f"{record['transition_id']}.json", record)
    for record in new_reconstructions:
        check_conflict(board_dir / "reconstructions" / f"{record['decision_id']}.json", record)

    written_signoffs = 0
    duplicate_signoffs = 0
    written_transitions = 0
    duplicate_transitions = 0
    written_reconstructions = 0
    duplicate_reconstructions = 0
    review_path = board_dir / "reviews" / f"{day}.json"
    if write:
        for record in new_signoffs:
            outcome = write_immutable(board_dir / "signoffs" / f"{record['signoff_id']}.json", record)
            if outcome == "written":
                written_signoffs += 1
            else:
                duplicate_signoffs += 1
        for record in new_transitions:
            outcome = write_immutable(board_dir / "autonomy" / f"{record['transition_id']}.json", record)
            if outcome == "written":
                written_transitions += 1
            else:
                duplicate_transitions += 1
        for record in new_reconstructions:
            outcome = write_immutable(board_dir / "reconstructions" / f"{record['decision_id']}.json", record)
            if outcome == "written":
                written_reconstructions += 1
            else:
                duplicate_reconstructions += 1
        write_day_file(review_path, review)

    return {
        "as_of": day,
        "review": review,
        "signoffs": all_signoffs,
        "new_signoffs": new_signoffs,
        "transitions": all_transitions,
        "new_transitions": new_transitions,
        "reconstructions": list(existing_rec_by_id.values()),
        "new_reconstructions": new_reconstructions,
        "written_signoffs": written_signoffs,
        "duplicate_signoffs": duplicate_signoffs,
        "written_transitions": written_transitions,
        "duplicate_transitions": duplicate_transitions,
        "written_reconstructions": written_reconstructions,
        "duplicate_reconstructions": duplicate_reconstructions,
        "review_path": str(review_path) if write else None,
    }
