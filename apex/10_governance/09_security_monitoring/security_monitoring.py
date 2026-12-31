"""Security monitoring (10.09).

Contract: apex/10_governance/09_security_monitoring/CONTEXT.md

Pure Python, stdlib only, deterministic. Cyber/security monitoring over the
records Layer 10 already keeps. It answers one question:

    "kya kisi ne scope se bahar kaam kiya, chain toota, ya credential leak
     hua?"

Rules that never bend:

    observe-and-alert     this module raises alerts and remediation tasks; it
                          never places an order, trips the kill switch, changes
                          mode or edits the audit ledger
    default-deny          a missing source is `unavailable` (check not run),
                          never `pass`; a failed check always names its evidence
    no invented alerts    an alert exists only when a named check fails or an
                          explicit finding is fed in
    deterministic         alert_id = sec-<sha256(kind|source_ref|evidence)[:16]>;
                          same input -> same alert, duplicate skipped
    append-only alerts    security/alerts/<date>.jsonl only appends; task files
                          are create-only
    human closes critical a critical alert task can only be closed by a human
                          actor; llm/agent/service are refused
    no look-ahead         only inputs dated <= as_of are read; the wall clock
                          never enters a check or a timestamp
    no secrets            leak findings are referenced by finding id / path /
                          rule only; the matched value never enters an alert
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date as _date
from datetime import datetime, timedelta, timezone
from pathlib import Path

from records import SECURITY_ALERT, SECURITY_REPORT, SECURITY_TASK, stamp, validate

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import AuditError, read_events, verify_ledger  # noqa: E402

UTC = timezone.utc

AUDIT_DIR = "08_risk_execution/10_audit/audit"
ACCESS_DIR = "10_governance/02_access_control/access"
SECRETS_DIR = "10_governance/03_secrets_governance/secrets"
REGISTRY_DIR = "10_governance/01_model_registry/registry"
CHANGES_DIR = "10_governance/08_change_management/changes"
RECON_DIR = "08_risk_execution/07_position_reconciliation/recon"
COMPONENT_DIR = "10_governance/09_security_monitoring"

ALERT_KINDS = (
    "audit_chain_break",
    "out_of_scope_actor",
    "non_human_privileged",
    "secret_leak",
    "credential_overdue",
    "unexpected_broker_activity",
    "recon_mismatch",
    "unapproved_change",
    "vulnerability",
)

SEVERITIES = ("critical", "high", "medium", "low")
SEVERITY_ORDER = {"critical": 1, "high": 2, "medium": 3, "low": 4}

ALERT_STATUSES = ("open", "triaged", "closed")
OPEN_STATUSES = ("open", "triaged")
TASK_STATUSES = ("open", "in_progress", "done")

CHECK_NAMES = (
    "audit_chain",
    "out_of_scope_actor",
    "non_human_privileged",
    "secret_leak",
    "credential_overdue",
    "recon_mismatch",
    "unexpected_broker_activity",
    "unapproved_change",
    "vulnerability_scan",
)

NON_HUMAN_ACTORS = (
    "llm",
    "agent",
    "service",
    "auto",
    "system",
    "bot",
    "strategy",
    "capy",
    "particle",
    "model",
)
LIVE_MODES = ("micro_live", "live")
# scopes the role catalogue marks human_only: governance:sign and live:order
PRIVILEGED_SCOPES = ("governance:sign", "live:order")
HUMAN_ONLY_AUDIT_TYPES = (
    "approval",
    "signoff",
    "governance_signoff",
    "grant_issued",
    "promotion_approved",
)

EXPECTED_DENY_REASONS = ("no_grant",)
DENY_SPIKE_THRESHOLD = 5
EQUITY_DELTA_ALERT_PCT = 10.0
VULN_CRITICAL_MAX_AGE_DAYS = 7
FILL_AUDIT_TYPES = ("fill_recorded",)
CHANGE_APPLIED_STATUSES = ("applied", "rolled_back")

OWNER_BY_KIND = {
    "audit_chain_break": "security",
    "out_of_scope_actor": "access_control",
    "non_human_privileged": "governance",
    "secret_leak": "secrets_owner",
    "credential_overdue": "secrets_owner",
    "unexpected_broker_activity": "operations",
    "recon_mismatch": "operations",
    "unapproved_change": "change_manager",
    "vulnerability": "security",
}

SLA_DAYS = {"critical": 1, "high": 3, "medium": 7, "low": 30}

DATE_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(\.json|\.jsonl)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

CHECK_RULES = {
    "audit_chain": "verify_ledger over 08.10: a hash mismatch, seq gap or unreadable ledger file -> critical audit_chain_break",
    "out_of_scope_actor": "access log denies: a deny outside a grant (reason != no_grant), an unknown actor, or >= 5 denies by one actor -> out_of_scope_actor",
    "non_human_privileged": "an allow entry in a human_only scope (governance:sign, live:order) by a non-human actor, a live mode_change, or a human-only audit event by a non-human actor -> non_human_privileged",
    "secret_leak": "10.03 secrets report leak_scan.findings non-empty -> critical secret_leak",
    "credential_overdue": "10.03 secrets report rotation_due non-empty or a reference status overdue -> credential_overdue; no rotation metadata -> unavailable",
    "recon_mismatch": "08.07 recon status=mismatch or mismatch_count > 0 -> recon_mismatch; clean / no_book pass; unavailable stays unavailable",
    "unexpected_broker_activity": "broker positions/orders with no internal open trade, or an equity move over 10% between snapshots with 0 recorded fills -> unexpected_broker_activity",
    "unapproved_change": "10.08 change record applied without a human approval, or a 10.01 allowlisted entry without a human approval -> unapproved_change",
    "vulnerability_scan": "a fed finding (--finding) with kind vulnerability, or critical age > 7 days -> vulnerability; no feed -> unavailable",
}

SPEC = {
    "component": "10.09_security_monitoring",
    "alert_kinds": list(ALERT_KINDS),
    "severities": list(SEVERITIES),
    "alert_statuses": list(ALERT_STATUSES),
    "task_statuses": list(TASK_STATUSES),
    "checks": list(CHECK_NAMES),
    "check_rules": dict(CHECK_RULES),
    "alert_id": "sec-<sha256(canonical {kind, source_ref, evidence_refs})[:16]>",
    "recurrence_id": "sec-<sha256(canonical {kind, source_ref, evidence_refs, recurrence_of})[:16]>",
    "task_id": "task-<sha256(alert_id)[:16]>",
    "owner_by_kind": dict(OWNER_BY_KIND),
    "sla_days": dict(SLA_DAYS),
    "deny_spike_threshold": DENY_SPIKE_THRESHOLD,
    "equity_delta_alert_pct": EQUITY_DELTA_ALERT_PCT,
    "vuln_critical_max_age_days": VULN_CRITICAL_MAX_AGE_DAYS,
    "report_statuses": ["no_alerts", "alerts_open", "unavailable"],
    "findings_feed": "json / jsonl of {kind, severity, title?, summary?, evidence_refs[], source_ref?, detected_at?}",
}

LIMITS = {
    "observe_and_alert_only": "this component raises alerts and tasks; it never places an order, trips the kill switch, changes mode or edits the audit ledger",
    "no_invented_alerts": "an alert exists only when a named check fails or an explicit finding is fed in; a missing source is unavailable, not pass",
    "unavailable_is_not_pass": "report status no_alerts only when at least one check ran and none failed; every source missing -> unavailable",
    "deterministic_alerts": "alert_id derives from kind + source_ref + evidence_refs; the same alert is skipped, never duplicated",
    "append_only_alerts": "security/alerts/<date>.jsonl only appends; security/tasks/<task_id>.json is create-only",
    "recurrence": "a closed alert that re-fires becomes a new alert with recurrence_of naming the closed one",
    "human_closes_critical": "a critical alert task can only be closed by a human actor; llm / agent / service are refused",
    "no_look_ahead": "only inputs dated <= as_of are read; timestamps are as-of day end, never the wall clock",
    "no_secrets": "leak findings are carried by finding_id, rule, path and line only; the matched value never enters an alert or task",
    "audit_chain_read_only": "the audit ledger is verified, never modified",
    "alert_carries_a_task": "every alert gets a remediation task with an owner and a severity-based due date",
}


class SecurityError(RuntimeError):
    """Raised when an input cannot be trusted or a rule would be broken."""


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
    if not DATE_RE.match(head):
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


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def within_as_of(value, as_of):
    day = date_part(value)
    return day is not None and day <= as_of


def day_end(as_of):
    return f"{as_of}T23:59:59Z"


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    out = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        out.append(item)
    return out


def is_non_human(actor):
    """An actor whose kind prefix is llm/agent/service/... is never a human."""
    if not isinstance(actor, str) or not actor.strip():
        return True
    head = actor.split(":", 1)[0].strip().lower()
    return head in NON_HUMAN_ACTORS


def is_human(actor):
    return not is_non_human(actor)


def dated_files(folder, as_of):
    """(day, path) for files named <date>.json|.jsonl with date <= as_of."""
    folder = Path(folder)
    if not folder.exists():
        return []
    out = []
    for path in sorted(folder.iterdir()):
        if not path.is_file():
            continue
        match = DATE_FILE_RE.match(path.name)
        if not match:
            continue
        if match.group(1) <= as_of:
            out.append((match.group(1), path))
    return out


def latest_dated(folder, suffix, as_of):
    """(day, path, doc) of the newest dated JSON file <= as_of, or None."""
    candidates = [
        (day, path)
        for day, path in dated_files(folder, as_of)
        if path.name.endswith(suffix)
    ]
    if not candidates:
        return None
    day, path = candidates[-1]
    doc = read_json(path)
    if not isinstance(doc, dict):
        return None
    return day, path, doc


def rel_path(apex_root, path):
    try:
        return Path(path).resolve().relative_to(Path(apex_root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


# --------------------------------------------------------------------- loaders


def load_audit(apex_root, as_of):
    """Verify the 08.10 ledger (read-only) and return its events + report."""
    folder = Path(apex_root) / AUDIT_DIR
    if not folder.exists():
        return [], {"available": False, "reason": "audit ledger directory not found"}
    try:
        events = read_events(folder)
    except AuditError as exc:
        return [], {"available": False, "reason": f"audit ledger unreadable: {exc}"}
    try:
        report = verify_ledger(folder)
    except AuditError as exc:
        report = {
            "ok": False,
            "problems": [{"file": None, "line": None, "code": "verify_error", "detail": str(exc)}],
        }
    report["available"] = True
    return [event for event in events if isinstance(event, dict)], report


def load_access(apex_root, as_of):
    """Access log entries (<= as_of, each tagged with its source file) + report."""
    folder = Path(apex_root) / ACCESS_DIR
    entries = []
    for day, path in dated_files(folder / "log", as_of):
        source = rel_path(apex_root, path)
        for item in read_jsonl(path):
            if not isinstance(item, dict):
                continue
            if not within_as_of(item.get("ts"), as_of):
                continue
            entry = dict(item)
            entry["_source"] = source
            entries.append(entry)
    report = latest_dated(folder / "report", ".json", as_of)
    return {"log": entries, "log_files": sorted({entry["_source"] for entry in entries}), "report": report}


def load_secrets(apex_root, as_of):
    return latest_dated(Path(apex_root) / SECRETS_DIR / "report", ".json", as_of)


def load_registry(apex_root, as_of):
    doc = read_json(Path(apex_root) / REGISTRY_DIR / "index.json")
    if not isinstance(doc, dict):
        return None
    day = date_part(doc.get("as_of"))
    if day is not None and day > as_of:
        return None
    return doc


def load_registry_entries(apex_root, as_of):
    folder = Path(apex_root) / REGISTRY_DIR / "entries"
    out = {}
    if not folder.exists():
        return out
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if isinstance(doc, dict) and doc.get("entry_id"):
            day = date_part(doc.get("created_as_of") or doc.get("as_of"))
            if day is not None and day > as_of:
                continue
            out[str(doc["entry_id"])] = doc
    return out


def load_changes(apex_root, as_of):
    """Change management records <= as_of, or None when none exist yet."""
    folder = Path(apex_root) / CHANGES_DIR
    if not folder.exists():
        return None
    index = read_json(folder / "index.json")
    records = []
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json":
            continue
        doc = read_json(path)
        if not isinstance(doc, dict):
            continue
        day = date_part(doc.get("requested_at") or doc.get("applied_at"))
        if day is not None and day > as_of:
            continue
        records.append((path, doc))
    if index is None and not records:
        return None
    return {"index": index, "records": records}


def latest_recon(apex_root, as_of):
    return latest_dated(Path(apex_root) / RECON_DIR, ".json", as_of)


def account_snapshots(apex_root, as_of):
    """Account snapshots <= as_of, oldest first: [(day, path, doc)]."""
    out = []
    for day, path in dated_files(Path(apex_root) / RECON_DIR / "account", as_of):
        doc = read_json(path)
        if isinstance(doc, dict):
            out.append((day, path, doc))
    return out


def load_alerts(apex_root, as_of):
    """Existing alert records from security/alerts/<date>.jsonl (<= as_of)."""
    alerts = []
    for _day, path in dated_files(Path(apex_root) / COMPONENT_DIR / "security" / "alerts", as_of):
        for item in read_jsonl(path):
            if isinstance(item, dict) and isinstance(item.get("alert_id"), str):
                alerts.append(item)
    return alerts


def load_tasks(apex_root):
    folder = Path(apex_root) / COMPONENT_DIR / "security" / "tasks"
    tasks = []
    if not folder.exists():
        return tasks
    for path in sorted(folder.glob("*.json")):
        doc = read_json(path)
        if isinstance(doc, dict) and isinstance(doc.get("task_id"), str):
            tasks.append(doc)
    return tasks


# ------------------------------------------------------------- alert identity


def alert_key(kind, source_ref, evidence_refs):
    return canonical_json(
        {"kind": kind, "source_ref": source_ref, "evidence_refs": sorted(set(evidence_refs or []))}
    )


def alert_digest(kind, source_ref, evidence_refs, recurrence_of=None):
    body = {"kind": kind, "source_ref": source_ref, "evidence_refs": sorted(set(evidence_refs or []))}
    if recurrence_of:
        body["recurrence_of"] = recurrence_of
    return "sec-" + digest16(canonical_json(body))


def task_digest(alert_id):
    return "task-" + digest16(alert_id)


def candidate(kind, severity, title, summary, evidence_refs, source_ref, details=None, detected_at=None):
    if kind not in ALERT_KINDS:
        raise SecurityError(f"alert kind {kind!r} not in {ALERT_KINDS}")
    if severity not in SEVERITIES:
        raise SecurityError(f"severity {severity!r} not in {SEVERITIES}")
    refs = [str(ref) for ref in (evidence_refs or []) if ref]
    if not refs:
        raise SecurityError(f"alert {kind} needs at least one evidence ref")
    return {
        "kind": kind,
        "severity": severity,
        "title": title,
        "summary": summary,
        "evidence_refs": refs,
        "source_ref": source_ref,
        "details": details or {},
        "detected_at": detected_at,
    }


def _check(name, status, reason, evidence_ref=None):
    return {"name": name, "status": status, "reason": reason, "evidence_ref": evidence_ref}


def audit_file(event):
    """The ledger file an audit event lives in (month prefix of its ts)."""
    month = str(event.get("ts") or "")[:7]
    return f"{month}.jsonl" if re.match(r"^\d{4}-\d{2}$", month) else "ledger"


# --------------------------------------------------------------------- checks


def check_audit_chain(apex_root, audit_events, audit_report, as_of):
    name = "audit_chain"
    ledger_dir_rel = AUDIT_DIR
    if not audit_report.get("available"):
        return _check(name, "unavailable", audit_report.get("reason") or "audit ledger unavailable"), []

    problems = []
    for problem in audit_report.get("problems") or []:
        fname = problem.get("file")
        if isinstance(fname, str) and len(fname) >= 7 and fname[:7] > as_of[:7]:
            continue
        problems.append(problem)

    scoped_events = [event for event in audit_events if within_as_of(event.get("ts"), as_of)]
    files = [fname for fname in (audit_report.get("files") or []) if len(fname) >= 7 and fname[:7] <= as_of[:7]]
    evidence_ref = f"{ledger_dir_rel}/{files[-1]}" if files else ledger_dir_rel

    if not problems:
        detail = (
            f"{len(scoped_events)} event(s) <= as_of, seq {audit_report.get('first_seq')}.."
            f"{audit_report.get('last_seq')}, head {str(audit_report.get('head_hash') or '')[:12]}"
        )
        return _check(name, "pass", detail, evidence_ref), []

    refs = []
    for problem in problems[:5]:
        fname = problem.get("file") or ""
        line = problem.get("line")
        base = f"{ledger_dir_rel}/{fname}" if fname else ledger_dir_rel
        refs.append(f"{base}#line={line}" if line else base)
    first = problems[0]
    check = _check(
        name,
        "fail",
        f"{len(problems)} problem(s); first {first.get('code')} at {first.get('file')}:{first.get('line')}",
        refs[0],
    )
    cand = candidate(
        kind="audit_chain_break",
        severity="critical",
        title="Audit ledger hash chain broken",
        summary=(
            f"{len(problems)} ledger problem(s); first {first.get('code')} "
            f"({first.get('detail')}) at {first.get('file')}:{first.get('line')}"
        ),
        evidence_refs=refs,
        source_ref=ledger_dir_rel,
        details={"problems": problems[:10]},
    )
    return check, [cand]


def check_out_of_scope_actor(access, as_of):
    name = "out_of_scope_actor"
    entries = access["log"]
    if not entries:
        return _check(name, "unavailable", "no access log entry <= as_of"), []

    report = access["report"]
    known = set()
    if report is not None:
        for actor in report[2].get("actors") or []:
            if isinstance(actor, dict) and actor.get("actor_id"):
                known.add(actor["actor_id"])

    denies = [entry for entry in entries if entry.get("decision") == "deny"]
    allows = [entry for entry in entries if entry.get("decision") == "allow"]
    by_actor = {}
    for entry in denies:
        by_actor.setdefault(entry.get("actor"), []).append(entry)

    findings = {}
    for actor, rows in sorted(by_actor.items(), key=lambda item: str(item[0])):
        categories = []
        if any(row.get("reason") not in EXPECTED_DENY_REASONS for row in rows):
            categories.append("deny_outside_grant")
        if known and actor not in known:
            categories.append("unknown_actor")
        if len(rows) >= DENY_SPIKE_THRESHOLD:
            categories.append("deny_spike")
        if not categories:
            continue
        severity = "high" if "deny_outside_grant" in categories else "medium"
        findings[actor] = {"categories": categories, "severity": severity, "rows": rows}

    evidence_ref = access["log_files"][-1] if access["log_files"] else None
    if not findings:
        reasons = sorted({str(entry.get("reason")) for entry in denies})
        detail = (
            f"{len(denies)} deny line(s) ({', '.join(reasons) or 'none'}) across {len(by_actor)} actor(s), "
            f"max {max((len(rows) for rows in by_actor.values()), default=0)} per actor; "
            f"{len(allows)} allow line(s); 0 actor(s) outside scope"
        )
        return _check(name, "pass", detail, evidence_ref), []

    candidates = []
    for actor, info in findings.items():
        refs = []
        for row in info["rows"][:5]:
            entry_id = row.get("entry_id")
            source = row.get("_source") or evidence_ref or ""
            refs.append(f"{source}#{entry_id}" if entry_id else source)
        candidates.append(
            candidate(
                kind="out_of_scope_actor",
                severity=info["severity"],
                title=f"Out-of-scope access attempt by {actor}",
                summary=(
                    f"{len(info['rows'])} deny line(s) for {actor}: {', '.join(info['categories'])}"
                ),
                evidence_refs=refs,
                source_ref=f"access:{actor}",
                details={
                    "actor": actor,
                    "categories": info["categories"],
                    "denies": len(info["rows"]),
                    "actions": sorted({str(row.get("action")) for row in info["rows"]}),
                    "scopes": sorted({str(row.get("scope")) for row in info["rows"]}),
                },
            )
        )
    check = _check(
        name,
        "fail",
        f"{len(findings)} actor(s) outside scope: " + ", ".join(sorted(str(actor) for actor in findings)),
        candidates[0]["evidence_refs"][0],
    )
    return check, candidates


def check_non_human_privileged(access, audit_events, as_of):
    name = "non_human_privileged"
    entries = access["log"]
    scoped_events = [event for event in audit_events if within_as_of(event.get("ts"), as_of)]
    allows = [entry for entry in entries if entry.get("decision") == "allow"]

    candidates = []
    for entry in allows:
        if entry.get("scope") not in PRIVILEGED_SCOPES:
            continue
        if not is_non_human(entry.get("actor")):
            continue
        source = entry.get("_source") or ""
        ref = f"{source}#{entry.get('entry_id')}" if entry.get("entry_id") else source
        candidates.append(
            candidate(
                kind="non_human_privileged",
                severity="critical",
                title=f"Non-human actor {entry.get('actor')} allowed a privileged scope",
                summary=f"{entry.get('actor')} allowed {entry.get('scope')} for {entry.get('action')}",
                evidence_refs=[ref],
                source_ref=f"access:{entry.get('actor')}",
                details={
                    "actor": entry.get("actor"),
                    "scope": entry.get("scope"),
                    "action": entry.get("action"),
                    "ts": entry.get("ts"),
                },
            )
        )

    for event in scoped_events:
        actor = event.get("actor")
        if not is_non_human(actor):
            continue
        etype = event.get("type")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        ref = f"{AUDIT_DIR}/{audit_file(event)}#seq={event.get('seq')}"
        severity = None
        detail = None
        if etype in HUMAN_ONLY_AUDIT_TYPES:
            severity = "critical"
            detail = f"human-only audit event {etype} recorded by {actor}"
        elif etype == "mode_change" and payload.get("to") in LIVE_MODES:
            severity = "critical"
            detail = f"mode change to {payload.get('to')} recorded by {actor}"
        if severity is None:
            continue
        candidates.append(
            candidate(
                kind="non_human_privileged",
                severity=severity,
                title=f"Non-human actor {actor} performed a privileged action",
                summary=detail,
                evidence_refs=[ref],
                source_ref=f"audit:{actor}:{etype}",
                details={"actor": actor, "type": etype, "seq": event.get("seq"), "ts": event.get("ts")},
            )
        )

    if not entries and not scoped_events:
        return _check(name, "unavailable", "no access log entry and no audit event <= as_of"), []

    sources = []
    for entry in allows:
        sources.append(entry.get("_source"))
    for event in scoped_events:
        sources.append(f"{AUDIT_DIR}/{audit_file(event)}")
    sources = [source for source in sources if source]
    evidence_ref = sources[0] if sources else None

    if not candidates:
        detail = (
            f"{len(allows)} allow line(s) and {len(scoped_events)} audit event(s) checked; "
            f"0 privileged action by a non-human actor"
        )
        return _check(name, "pass", detail, evidence_ref), []
    check = _check(
        name,
        "fail",
        f"{len(candidates)} privileged action(s) by a non-human actor",
        candidates[0]["evidence_refs"][0],
    )
    return check, candidates


def check_secret_leak(secrets, as_of):
    name = "secret_leak"
    if secrets is None:
        return _check(name, "unavailable", "no secrets report <= as_of"), []
    day, _path, doc = secrets
    ref = f"{SECRETS_DIR}/report/{day}.json"
    leak = doc.get("leak_scan")
    if not isinstance(leak, dict):
        return _check(name, "unavailable", f"secrets report {day} has no leak_scan block", ref), []
    findings = leak.get("findings") if isinstance(leak.get("findings"), list) else []
    scanned = leak.get("scanned") or 0
    if not findings:
        return _check(name, "pass", f"0 finding(s) across {scanned} scanned file(s)", ref), []

    evidence = [f"{ref}#leak_scan.findings/{item.get('finding_id')}" for item in findings[:5]]
    details = {
        "count": len(findings),
        "scanned": scanned,
        "findings": [
            {
                "finding_id": item.get("finding_id"),
                "rule": item.get("rule"),
                "kind": item.get("kind"),
                "path": item.get("path"),
                "line": item.get("line"),
                "field": item.get("field"),
            }
            for item in findings[:10]
        ],
    }
    cand = candidate(
        kind="secret_leak",
        severity="critical",
        title="Secret-shaped value found in a stored record",
        summary=f"{len(findings)} leak finding(s) across {scanned} scanned file(s)",
        evidence_refs=evidence,
        source_ref="secrets:leak_scan",
        details=details,
    )
    return _check(name, "fail", f"{len(findings)} leak finding(s)", evidence[0]), [cand]


def check_credential_overdue(secrets, as_of):
    name = "credential_overdue"
    if secrets is None:
        return _check(name, "unavailable", "no secrets report <= as_of"), []
    day, _path, doc = secrets
    ref = f"{SECRETS_DIR}/report/{day}.json"
    due = doc.get("rotation_due") if isinstance(doc.get("rotation_due"), list) else []
    overdue_refs = []
    for item in doc.get("references") or []:
        if isinstance(item, dict) and item.get("status") == "overdue":
            overdue_refs.append(item)
    if not due and not overdue_refs:
        status = "unavailable"
        detail = "no rotation state in the secrets report"
        for check in doc.get("checks") or []:
            if isinstance(check, dict) and check.get("name") == "rotation_current":
                status = "unavailable" if check.get("status") == "unavailable" else str(check.get("status"))
                detail = str(check.get("detail") or detail)
        return _check(name, status, detail, ref), []

    names = []
    for item in due:
        if isinstance(item, dict):
            names.append(str(item.get("name") or item.get("secret_id") or "secret"))
        else:
            names.append(str(item))
    for item in overdue_refs:
        label = str(item.get("name") or item.get("secret_id") or "secret")
        if label not in names:
            names.append(label)
    names = sorted(set(names))
    cand = candidate(
        kind="credential_overdue",
        severity="high",
        title="Credential rotation overdue",
        summary=f"{len(names)} credential(s) past rotation due: {', '.join(names[:5])}",
        evidence_refs=[f"{ref}#rotation_due"],
        source_ref="secrets:rotation_due",
        details={"secrets": names},
    )
    return _check(name, "fail", f"{len(names)} credential(s) past rotation due", f"{ref}#rotation_due"), [cand]


def check_recon_mismatch(recon, as_of):
    name = "recon_mismatch"
    if recon is None:
        return _check(name, "unavailable", "no reconciliation record <= as_of"), []
    day, _path, doc = recon
    ref = f"{RECON_DIR}/{day}.json"
    status = doc.get("status")
    mismatch_count = doc.get("mismatch_count") or 0
    if status == "unavailable" or not doc.get("available", True):
        return _check(name, "unavailable", f"recon {day} status={status}", ref), []
    if status == "mismatch" or mismatch_count > 0:
        mismatches = doc.get("mismatches") if isinstance(doc.get("mismatches"), list) else []
        details = {
            "status": status,
            "mismatch_count": mismatch_count,
            "mismatches": mismatches[:10],
        }
        cand = candidate(
            kind="recon_mismatch",
            severity="high",
            title="Broker / internal book reconciliation mismatch",
            summary=f"recon {day}: status={status}, {mismatch_count} mismatch(es)",
            evidence_refs=[ref],
            source_ref=f"recon:{day}",
            details=details,
        )
        return _check(name, "fail", f"recon {day} status={status}, mismatches={mismatch_count}", ref), [cand]
    return _check(name, "pass", f"recon {day} status={status}, mismatches=0", ref), []


def check_unexpected_broker_activity(apex_root, as_of, recon, accounts, audit_events):
    name = "unexpected_broker_activity"
    if not accounts:
        return _check(name, "unavailable", "no account snapshot <= as_of"), []
    day, _path, doc = accounts[-1]
    ref = f"{RECON_DIR}/account/{day}.json"
    if not doc.get("available") or not doc.get("connected"):
        return _check(
            name,
            "unavailable",
            f"account snapshot {day} unavailable (connected={doc.get('connected')})",
            ref,
        ), []

    positions = doc.get("positions_count") or 0
    orders = doc.get("orders_count") or 0
    internal_open = None
    if recon is not None:
        internal = recon[2].get("internal") if isinstance(recon[2].get("internal"), dict) else {}
        if isinstance(internal.get("open_trades"), int):
            internal_open = internal["open_trades"]

    candidates = []
    if positions > 0 and internal_open == 0:
        candidates.append(
            candidate(
                kind="unexpected_broker_activity",
                severity="high",
                title="Broker reports open positions with no internal open trade",
                summary=f"account {day}: {positions} broker position(s), 0 internal open trades",
                evidence_refs=[ref],
                source_ref=f"account:{day}:positions",
                details={"positions_count": positions, "internal_open_trades": internal_open},
            )
        )
    elif positions > 0 and internal_open is None:
        candidates.append(
            candidate(
                kind="unexpected_broker_activity",
                severity="medium",
                title="Broker reports open positions and the internal book could not be read",
                summary=f"account {day}: {positions} broker position(s), no reconciliation record",
                evidence_refs=[ref],
                source_ref=f"account:{day}:positions",
                details={"positions_count": positions, "internal_open_trades": None},
            )
        )
    if orders > 0:
        open_orders = recon[2].get("internal_open_orders") if recon is not None else None
        if not open_orders:
            candidates.append(
                candidate(
                    kind="unexpected_broker_activity",
                    severity="high",
                    title="Broker reports open orders with no internal order",
                    summary=f"account {day}: {orders} broker order(s), 0 internal open order(s)",
                    evidence_refs=[ref],
                    source_ref=f"account:{day}:orders",
                    details={"orders_count": orders},
                )
            )

    if len(accounts) >= 2:
        prev_day, prev_path, prev = accounts[-2]
        prev_equity = prev.get("equity")
        equity = doc.get("equity")
        if is_number(prev_equity) and is_number(equity) and prev_equity != 0:
            delta_pct = abs(equity - prev_equity) / abs(prev_equity) * 100.0
            if delta_pct > EQUITY_DELTA_ALERT_PCT:
                fills = [
                    event
                    for event in audit_events
                    if event.get("type") in FILL_AUDIT_TYPES
                    and within_as_of(event.get("ts"), as_of)
                    and (date_part(event.get("ts")) or "") >= prev_day
                ]
                if not fills:
                    candidates.append(
                        candidate(
                            kind="unexpected_broker_activity",
                            severity="medium",
                            title="Account equity moved between snapshots with no recorded fill",
                            summary=(
                                f"equity {prev_equity} -> {equity} ({round(delta_pct, 2)}%) between "
                                f"{prev_day} and {day} with 0 recorded fill(s)"
                            ),
                            evidence_refs=[ref, f"{RECON_DIR}/account/{prev_day}.json"],
                            source_ref=f"account:{day}:equity",
                            details={
                                "previous_equity": prev_equity,
                                "equity": equity,
                                "delta_pct": round(delta_pct, 2),
                                "fills_seen": 0,
                            },
                        )
                    )

    if not candidates:
        detail = (
            f"account {day}: {positions} position(s), {orders} order(s), "
            f"internal open trades {internal_open if internal_open is not None else 'unknown'}"
        )
        return _check(name, "pass", detail, ref), []
    check = _check(
        name,
        "fail",
        f"{len(candidates)} unexpected broker activity finding(s) on account {day}",
        candidates[0]["evidence_refs"][0],
    )
    return check, candidates


def check_unapproved_change(changes, registry, registry_entries, as_of):
    name = "unapproved_change"
    if changes is None and registry is None:
        return _check(name, "unavailable", "no change records and no registry index"), []

    candidates = []
    allowlisted = 0
    if registry is not None:
        for row in registry.get("allowlist") or []:
            if not isinstance(row, dict):
                continue
            allowlisted += 1
            entry_id = row.get("entry_id")
            entry = registry_entries.get(str(entry_id)) if entry_id else None
            approval = entry.get("approval") if isinstance(entry, dict) and isinstance(entry.get("approval"), dict) else None
            if approval is None:
                continue
            approver = approval.get("approved_by")
            if is_non_human(approver):
                candidates.append(
                    candidate(
                        kind="unapproved_change",
                        severity="high",
                        title=f"Allowlisted version {entry_id} approved by a non-human actor",
                        summary=f"registry entry {entry_id} approved_by {approver}",
                        evidence_refs=[f"{REGISTRY_DIR}/entries/{entry_id}.json"],
                        source_ref=f"registry:{entry_id}",
                        details={"entry_id": entry_id, "approved_by": approver},
                    )
                )

    change_count = 0
    if changes is not None:
        for path, doc in changes["records"]:
            change_count += 1
            status = doc.get("status")
            if status not in CHANGE_APPLIED_STATUSES:
                continue
            approval = doc.get("approval") if isinstance(doc.get("approval"), dict) else None
            approver = approval.get("approved_by") if approval else None
            approved = bool(approval) and approval.get("decision") == "approved" and is_human(approver)
            if approved:
                continue
            change_id = doc.get("change_id") or path.stem
            candidates.append(
                candidate(
                    kind="unapproved_change",
                    severity="high",
                    title=f"Change {change_id} applied without a human approval",
                    summary=f"change {change_id} status={status}, approval={'none' if not approval else approval.get('decision')}",
                    evidence_refs=[f"{CHANGES_DIR}/{path.name}"],
                    source_ref=f"change:{change_id}",
                    details={
                        "change_id": change_id,
                        "status": status,
                        "approval": approval,
                    },
                )
            )

    evidence_ref = f"{CHANGES_DIR}" if changes is not None else f"{REGISTRY_DIR}/index.json"
    if not candidates:
        detail = (
            f"registry allowlisted {allowlisted}, change records {change_count}"
            + ("" if changes is not None else " (no_change_records)")
            + f"; 0 unapproved"
        )
        return _check(name, "pass", detail, evidence_ref), []
    check = _check(
        name,
        "fail",
        f"{len(candidates)} change(s) applied or allowlisted without a human approval",
        candidates[0]["evidence_refs"][0],
    )
    return check, candidates


def check_vulnerability_scan(findings, as_of):
    name = "vulnerability_scan"
    if findings is None:
        return _check(name, "unavailable", "no vulnerability scan artifact or --finding feed"), []
    vulns = [item for item in findings if item.get("kind") == "vulnerability"]
    if not vulns:
        return _check(name, "pass", f"{len(findings)} finding(s) supplied; 0 vulnerability", "finding_feed"), []

    candidates = []
    for item in vulns:
        age_days = None
        discovered = date_part(item.get("discovered_at") or item.get("detected_at"))
        if discovered is not None:
            age_days = (_date.fromisoformat(as_of) - _date.fromisoformat(discovered)).days
        details = dict(item.get("details") or {})
        if age_days is not None:
            details["age_days"] = age_days
            details["critical_max_age_days"] = VULN_CRITICAL_MAX_AGE_DAYS
        candidates.append(
            candidate(
                kind="vulnerability",
                severity=item["severity"],
                title=item.get("title") or "Security vulnerability finding",
                summary=item.get("summary"),
                evidence_refs=item["evidence_refs"],
                source_ref=item["source_ref"],
                details=details,
                detected_at=item.get("detected_at"),
            )
        )
    check = _check(
        name,
        "fail",
        f"{len(vulns)} vulnerability finding(s) supplied",
        vulns[0]["evidence_refs"][0],
    )
    return check, candidates


def collect_checks(apex_root, as_of, findings=None):
    audit_events, audit_report = load_audit(apex_root, as_of)
    access = load_access(apex_root, as_of)
    secrets = load_secrets(apex_root, as_of)
    registry = load_registry(apex_root, as_of)
    registry_entries = load_registry_entries(apex_root, as_of)
    changes = load_changes(apex_root, as_of)
    recon = latest_recon(apex_root, as_of)
    accounts = account_snapshots(apex_root, as_of)

    checks = []
    candidates = []

    def add(result):
        check, cands = result
        checks.append(check)
        candidates.extend(cands)

    add(check_audit_chain(apex_root, audit_events, audit_report, as_of))
    add(check_out_of_scope_actor(access, as_of))
    add(check_non_human_privileged(access, audit_events, as_of))
    add(check_secret_leak(secrets, as_of))
    add(check_credential_overdue(secrets, as_of))
    add(check_recon_mismatch(recon, as_of))
    add(check_unexpected_broker_activity(apex_root, as_of, recon, accounts, audit_events))
    add(check_unapproved_change(changes, registry, registry_entries, as_of))
    add(check_vulnerability_scan(findings, as_of))

    context = {
        "audit_events": audit_events,
        "audit_report": audit_report,
        "access": access,
        "secrets": secrets,
        "registry": registry,
        "changes": changes,
        "recon": recon,
        "accounts": accounts,
    }
    return checks, candidates, context


# ------------------------------------------------------------------- findings


def normalise_finding(raw, as_of, index=0):
    where = f"finding[{index}]"
    if not isinstance(raw, dict):
        raise SecurityError(f"{where}: must be an object")
    kind = raw.get("kind")
    if kind not in ALERT_KINDS:
        raise SecurityError(f"{where}: kind {kind!r} not in {list(ALERT_KINDS)}")
    severity = raw.get("severity")
    if severity not in SEVERITIES:
        raise SecurityError(f"{where}: severity {severity!r} not in {list(SEVERITIES)}")

    refs = raw.get("evidence_refs")
    if refs is None:
        refs = []
    if not isinstance(refs, list) or any(not isinstance(item, str) or not item for item in refs):
        raise SecurityError(f"{where}: evidence_refs must be a list of non-empty strings")

    source_ref = raw.get("source_ref")
    if not isinstance(source_ref, str) or not source_ref.strip():
        source_ref = f"finding:{kind}"
    if not refs:
        refs = [f"finding:{source_ref}"]

    detected_at = raw.get("detected_at")
    if detected_at is not None:
        day = date_part(detected_at)
        if day is None:
            raise SecurityError(f"{where}: detected_at {detected_at!r} is not a date")
        if day > as_of:
            raise SecurityError(f"{where}: detected_at {day} is after as_of {as_of}")
        detected_at = str(detected_at)
    discovered_at = raw.get("discovered_at")
    if discovered_at is not None:
        day = date_part(discovered_at)
        if day is None:
            raise SecurityError(f"{where}: discovered_at {discovered_at!r} is not a date")
        if day > as_of:
            raise SecurityError(f"{where}: discovered_at {day} is after as_of {as_of}")

    details = raw.get("details")
    if details is not None and not isinstance(details, dict):
        raise SecurityError(f"{where}: details must be an object")

    title = raw.get("title")
    summary = raw.get("summary")
    return {
        "kind": kind,
        "severity": severity,
        "title": title if isinstance(title, str) and title.strip() else None,
        "summary": summary if isinstance(summary, str) and summary.strip() else None,
        "evidence_refs": refs,
        "source_ref": source_ref.strip(),
        "detected_at": detected_at,
        "discovered_at": discovered_at,
        "details": details or {},
    }


def load_findings(path, as_of):
    """Read a findings feed (json object / list / jsonl). Raises SecurityError."""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise SecurityError(f"findings feed unreadable: {exc}") from exc
    items = []
    try:
        parsed = json.loads(text)
    except ValueError:
        for number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except ValueError as exc:
                raise SecurityError(f"findings feed line {number} is not JSON: {exc}") from exc
    else:
        if isinstance(parsed, list):
            items = parsed
        elif isinstance(parsed, dict):
            items = [parsed]
        else:
            raise SecurityError("findings feed must be an object, a list or jsonl")
    return [normalise_finding(item, as_of, index) for index, item in enumerate(items)]


# ------------------------------------------------------ alert + task building


def build_task(alert):
    severity = alert["severity"]
    detected_day = date_part(alert["detected_at"])
    if detected_day is None:
        raise SecurityError(f"alert {alert['alert_id']} has no date in detected_at")
    due = (_date.fromisoformat(detected_day) + timedelta(days=SLA_DAYS[severity])).isoformat()
    payload = {
        "task_id": task_digest(alert["alert_id"]),
        "alert_id": alert["alert_id"],
        "kind": alert["kind"],
        "severity": severity,
        "title": alert["title"],
        "owner": OWNER_BY_KIND[alert["kind"]],
        "due": due,
        "created_at": alert["detected_at"],
        "status": "open",
        "closed_by": None,
    }
    return validate(stamp(payload, SECURITY_TASK))


def build_alert(cand, alert_id, as_of_day, recurrence_of=None):
    detected_at = cand.get("detected_at") or day_end(as_of_day)
    payload = {
        "alert_id": alert_id,
        "kind": cand["kind"],
        "severity": cand["severity"],
        "detected_at": detected_at,
        "title": cand["title"],
        "summary": cand.get("summary"),
        "evidence_refs": list(cand["evidence_refs"]),
        "status": "open",
        "remediation": None,
        "source_ref": cand["source_ref"],
        "details": dict(cand.get("details") or {}),
    }
    if recurrence_of:
        payload["recurrence_of"] = recurrence_of
    alert = stamp(payload, SECURITY_ALERT)
    task = build_task(alert)
    alert["remediation"] = {
        "task_id": task["task_id"],
        "owner": task["owner"],
        "due": task["due"],
        "status": task["status"],
    }
    return validate(alert), task


def close_task(task, closed_by, status="done", closed_at=None):
    """Close or move a remediation task; a critical task needs a human closer."""
    if status not in TASK_STATUSES:
        raise SecurityError(f"task status {status!r} not in {list(TASK_STATUSES)}")
    if task.get("severity") == "critical" and not is_human(closed_by):
        raise SecurityError(
            f"critical task {task.get('task_id')} must be closed by a human actor, not {closed_by!r}"
        )
    updated = dict(task)
    updated["status"] = status
    updated["closed_by"] = closed_by if status != "open" else task.get("closed_by")
    if closed_at is not None:
        updated["closed_at"] = closed_at
    return validate(updated)


# ------------------------------------------------------------------ dedupe


def resolve_alerts(candidates, existing, as_of_day):
    """Turn candidates into new alert+task records, skipping duplicates."""
    existing_by_id = {alert["alert_id"]: alert for alert in existing}
    by_key = {}
    for alert in existing:
        key = alert_key(alert.get("kind"), alert.get("source_ref"), alert.get("evidence_refs") or [])
        by_key.setdefault(key, []).append(alert)

    new_alerts = []
    new_tasks = []
    duplicates = 0
    seen = set()
    for cand in candidates:
        base_key = alert_key(cand["kind"], cand["source_ref"], cand["evidence_refs"])
        prior = sorted(
            by_key.get(base_key, []),
            key=lambda alert: (alert.get("detected_at") or "", alert["alert_id"]),
        )
        if any(alert.get("status") in OPEN_STATUSES for alert in prior):
            duplicates += 1
            continue
        recurrence_of = prior[-1]["alert_id"] if prior else None
        alert_id = alert_digest(cand["kind"], cand["source_ref"], cand["evidence_refs"], recurrence_of)
        if alert_id in existing_by_id or alert_id in seen:
            duplicates += 1
            continue
        seen.add(alert_id)
        alert, task = build_alert(cand, alert_id, as_of_day, recurrence_of)
        new_alerts.append(alert)
        new_tasks.append(task)
    return new_alerts, new_tasks, duplicates


# -------------------------------------------------------------------- report


def build_report(as_of, checks, combined, new_alerts, tasks):
    counts = {
        "total": len(combined),
        "new": len(new_alerts),
        "open": sum(1 for alert in combined if alert.get("status") == "open"),
        "triaged": sum(1 for alert in combined if alert.get("status") == "triaged"),
        "closed": sum(1 for alert in combined if alert.get("status") == "closed"),
        "by_severity": {},
        "by_kind": {},
        "new_ids": [alert["alert_id"] for alert in new_alerts],
    }
    for alert in combined:
        severity = str(alert.get("severity"))
        kind = str(alert.get("kind"))
        counts["by_severity"][severity] = counts["by_severity"].get(severity, 0) + 1
        counts["by_kind"][kind] = counts["by_kind"].get(kind, 0) + 1
    counts["by_severity"] = dict(sorted(counts["by_severity"].items()))
    counts["by_kind"] = dict(sorted(counts["by_kind"].items()))

    open_alerts = sum(1 for alert in combined if alert.get("status") in OPEN_STATUSES)
    unavailable = [check["name"] for check in checks if check["status"] == "unavailable"]
    failing = [check["name"] for check in checks if check["status"] == "fail"]

    if open_alerts > 0:
        status = "alerts_open"
        reason = None
    elif len(unavailable) == len(checks):
        status = "unavailable"
        reason = "every security source is unavailable: " + ", ".join(unavailable)
    else:
        status = "no_alerts"
        reason = None

    task_rows = [
        {
            "task_id": task.get("task_id"),
            "alert_id": task.get("alert_id"),
            "kind": task.get("kind"),
            "severity": task.get("severity"),
            "owner": task.get("owner"),
            "due": task.get("due"),
            "status": task.get("status"),
        }
        for task in sorted(tasks, key=lambda item: str(item.get("task_id")))
    ]

    payload = {
        "as_of": as_of,
        "status": status,
        "checks": checks,
        "alerts": counts,
        "open_alerts": open_alerts,
        "tasks": task_rows,
        "reason": reason,
        "failing_checks": failing,
        "unavailable_checks": unavailable,
        "spec": SPEC,
        "limits": LIMITS,
    }
    return validate(stamp(payload, SECURITY_REPORT))


# -------------------------------------------------------------------- writing


def write_alerts(out_root, as_of, alerts):
    target = Path(out_root) / "security" / "alerts" / f"{as_of}.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with target.open("a", encoding="utf-8") as handle:
        for alert in alerts:
            validate(alert)
            handle.write(json.dumps(alert) + "\n")
            written += 1
    return target, written


def write_tasks(out_root, tasks):
    paths = []
    for task in tasks:
        target = Path(out_root) / "security" / "tasks" / f"{task['task_id']}.json"
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        validate(task)
        target.write_text(json.dumps(task, indent=2), encoding="utf-8")
        paths.append(str(target))
    return paths


def write_report(out_root, report):
    target = Path(out_root) / "security" / "report" / f"{report['as_of']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    validate(report)
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return target


# ------------------------------------------------------------------ as-of


def default_as_of(apex_root):
    """Latest date present in any input — deterministic, never wall clock."""
    apex_root = Path(apex_root)
    days = []
    try:
        for event in read_events(apex_root / AUDIT_DIR):
            day = date_part(event.get("ts"))
            if day:
                days.append(day)
    except AuditError:
        pass
    for relative in (ACCESS_DIR + "/report", SECRETS_DIR + "/report", RECON_DIR, RECON_DIR + "/account"):
        folder = apex_root / relative
        if folder.exists():
            for path in folder.iterdir():
                if path.is_file():
                    match = DATE_FILE_RE.match(path.name)
                    if match:
                        days.append(match.group(1))
    registry = read_json(apex_root / REGISTRY_DIR / "index.json")
    if isinstance(registry, dict):
        day = date_part(registry.get("as_of"))
        if day:
            days.append(day)
    return max(days) if days else None


# ---------------------------------------------------------------------- run


def run_monitoring(apex_root, as_of, write=True, out_root=None, findings=None):
    apex_root = Path(apex_root)
    as_of_day = date_part(as_of)
    if as_of_day is None:
        raise SecurityError(f"as_of must be YYYY-MM-DD or an ISO timestamp, got {as_of!r}")
    out = Path(out_root) if out_root else apex_root / COMPONENT_DIR

    checks, candidates, context = collect_checks(apex_root, as_of_day, findings=findings)

    existing = load_alerts(apex_root, as_of_day)
    new_alerts, new_tasks, duplicates = resolve_alerts(candidates, existing, as_of_day)

    existing_tasks = load_tasks(apex_root)
    task_by_id = {task["task_id"]: task for task in existing_tasks if task.get("task_id")}
    for task in new_tasks:
        task_by_id.setdefault(task["task_id"], task)
    tasks = list(task_by_id.values())

    combined = existing + new_alerts
    report = build_report(as_of_day, checks, combined, new_alerts, tasks)

    alerts_path = None
    report_path = None
    task_paths = []
    if write:
        if new_alerts:
            alerts_path, _written = write_alerts(out, as_of_day, new_alerts)
        else:
            alerts_path = out / "security" / "alerts" / f"{as_of_day}.jsonl"
        task_paths = write_tasks(out, new_tasks)
        report_path = write_report(out, report)

    return {
        "as_of": as_of_day,
        "checks": checks,
        "candidates": candidates,
        "new_alerts": new_alerts,
        "new_tasks": new_tasks,
        "report": report,
        "tasks": tasks,
        "duplicates": duplicates,
        "written": len(new_alerts),
        "alerts_path": str(alerts_path) if alerts_path else None,
        "report_path": str(report_path) if report_path else None,
        "task_paths": task_paths,
        "context": {
            "audit_events": len(context["audit_events"]),
            "access_entries": len(context["access"]["log"]),
            "registry_status": (context["registry"] or {}).get("status"),
        },
    }
