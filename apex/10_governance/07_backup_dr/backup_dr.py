"""Backup and disaster recovery (10.07).

Contract: apex/10_governance/07_backup_dr/CONTEXT.md

Pure Python, stdlib only, deterministic. This component owns the records, not the
copying: it verifies backup manifests, checks restore tests, keeps the recovery
plan and answers one question:

    "if today's state were lost, what backup exists, when was it last restored,
     and what must be true before the system may restart?"

Rules that never bend:

    authorize only         this component never copies, restores, restarts or
                           mutates Layer 08/09 state; it emits evidence
    no invented claims     no manifest -> status no_backups; no restore test ->
                           pass rate null; no plan -> rpo/rto null
    verify, do not trust  every manifest digest is recomputed from the files on
                           disk; a missing file or a changed digest fails it
    fail-closed restart    restart is authorized only when every precondition
                           passes; one miss -> blocked with reason codes
    human signs            a restart approval is a human actor; llm / agent /
                           service actors are rejected
    immutable records      manifests, restore tests and plans are create-only;
                           a differing collision is refused (exit 1)
    no look-ahead         only inputs dated <= as_of are read; the wall clock
                           never enters a decision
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
    BACKUP_MANIFEST,
    BACKUP_RESTORE_TEST,
    DR_PLAN,
    DR_RESTART_AUTH,
    stamp,
    validate,
)

_AUDIT_MODULE_DIR = Path(__file__).resolve().parent.parent.parent / "08_risk_execution" / "10_audit"
if str(_AUDIT_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_AUDIT_MODULE_DIR))

from audit_ledger import AuditError, event_hash, read_events  # noqa: E402

UTC = timezone.utc
GENESIS = "genesis"

AUDIT_DIR = "08_risk_execution/10_audit/audit"
MODE_PATH = "08_risk_execution/09_mode_gate/state/mode.json"
KILL_PATH = "08_risk_execution/08_kill_switch/state/kill_switch.json"
RECON_DIR = "08_risk_execution/07_position_reconciliation/recon"
COMPONENT_DIR = "10_governance/07_backup_dr"

# State surfaces a backup is expected to cover. The inventory is computed live so
# a manifest can be checked against real files, and so the report can say how
# much state exists that currently has no backup.
STATE_SOURCES = (
    "08_risk_execution/10_audit/audit",
    "08_risk_execution/09_mode_gate/state",
    "08_risk_execution/08_kill_switch/state",
    "08_risk_execution/07_position_reconciliation/recon",
    "07_strategy/04_strategy_library/library",
    "07_strategy/10_decision_gate/decision",
    "09_learning_eval/01_experiment_registry",
    "09_learning_eval/02_evaluation_harness/evals",
    "09_learning_eval/04_drift_detection/alerts",
    "09_learning_eval/06_retraining_queue",
    "09_learning_eval/07_track_record",
    "09_learning_eval/08_cost_mistake_ledger",
    "09_learning_eval/09_knowledge_base",
    "09_learning_eval/10_research_question_queue",
    "10_governance/01_model_registry/registry",
    "10_governance/02_access_control/access",
    "10_governance/03_secrets_governance/secrets",
    "10_governance/04_policy_compliance/policy",
    "10_governance/05_incident_log/incidents",
    "10_governance/06_observability_tracing/tracing",
    "agents/records",
)

BACKUP_STATUSES = ("verified", "integrity_failed")
RESTORE_STATUSES = ("pass", "fail")
AUTH_STATUSES = ("authorized", "blocked", "unavailable")
RECON_OK_STATUSES = ("clean", "no_book")
KILL_OK_STATUSES = ("clear", "armed")
MAX_RECON_AGE_DAYS = 7

# Fixed precondition order for a safe restart.
PRECONDITIONS = (
    "backup_verified",
    "restore_test_pass",
    "recovery_plan_present",
    "audit_chain_ok",
    "broker_reconciled",
    "kill_switch_readable",
    "mode_default_paper",
    "human_restart_approval",
)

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

BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{1,63}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

SPEC = {
    "component": "10.07_backup_dr",
    "backup_statuses": list(BACKUP_STATUSES),
    "restore_statuses": list(RESTORE_STATUSES),
    "restart_statuses": list(AUTH_STATUSES),
    "preconditions": list(PRECONDITIONS),
    "backup_id": "bk-<sha256(created_at|path:sha256,...)[:16]> (or supplied, must match id pattern)",
    "restore_test_id": "rt-<sha256(backup_id|tested_at|performed_by)[:16]>",
    "plan_id": "plan-<sha256(owner|rpo_target|rto_target|updated_at)[:16]>",
    "manifest_feed": "{backup_id?, created_at, sources:[{path, sha256, bytes, rows?}], chain_head?}",
    "restore_feed": "{backup_id, tested_at, performed_by, restored:[{path, sha256}]}",
    "plan_feed": "{owner, rpo_target?, rto_target?, updated_at?, plan_id?}",
    "approval_feed": "{approved_by, approved_at, backup_id, note?}",
    "recon_ok_statuses": list(RECON_OK_STATUSES),
    "max_recon_age_days": MAX_RECON_AGE_DAYS,
    "owns": "records + verification only; never copies, restores or restarts",
}

LIMITS = {
    "authorize_only": "emits evidence for a restart; never copies, restores, restarts or mutates Layer 08/09 state",
    "no_invented_targets": "rpo_target / rto_target stay null unless a recovery plan defines them",
    "no_invented_metrics": "last_restore_test and restore_test_pass_rate stay null when there are no restore tests",
    "verify_not_trust": "manifest digests are recomputed from files on disk; a missing file, changed digest or chain head mismatch fails integrity",
    "fail_closed_restart": "one failed precondition blocks restart; every failure carries a reason code",
    "human_signs": "restart approval and restore tests require a human actor; llm / agent / service actors are rejected",
    "immutable_records": "manifests, restore tests and plans are create-only; a differing collision is refused (exit 1)",
    "no_look_ahead": "only inputs dated <= as_of are read; the wall clock never enters a decision",
    "existing_manifest_is_authoritative": "an existing manifest file is never re-verified or overwritten; a repeated feed for the same backup_id is a no-op",
    "restart_defaults_paper": "an authorized restart still starts in paper; live needs 08.09 human arm and 10.10 sign-off",
    "not_execution": "restart authorisation is a record; Layer 08 owns starting the process and its gates",
}


class BackupError(RuntimeError):
    """Raised when an input cannot be trusted or would break immutability."""


class BackupConflict(BackupError):
    """Raised when an existing record differs from the one being written."""


class BackupFeedError(BackupError):
    """Raised when a feed item is unusable (exit 2)."""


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


def within_as_of(value, as_of):
    day = date_part(value)
    return day is not None and day <= as_of


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_human_actor(actor):
    if not isinstance(actor, str):
        return False
    text = actor.strip().lower()
    if not text:
        return False
    if text.startswith("human:") and not text[len("human:"):].strip():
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


def _rel(apex_root, path):
    try:
        return Path(path).resolve().relative_to(Path(apex_root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def digest_file(path):
    """(sha256 hex, bytes) of a file on disk."""
    hasher = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
            size += len(chunk)
    return hasher.hexdigest(), size


def file_rows(path):
    """Records in a state file: jsonl -> non-empty lines; json -> 1 when parseable."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0
    if path.suffix == ".jsonl":
        return sum(1 for line in text.splitlines() if line.strip())
    if path.suffix == ".json":
        try:
            json.loads(text)
        except ValueError:
            return 0
        return 1
    return 0


def load_feed_items(path, label):
    """Read a JSON / JSONL feed. Raises BackupFeedError for unusable input."""
    if not path:
        return []
    source = Path(path)
    if not source.exists():
        raise BackupFeedError(f"--{label} feed not found: {source}")
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise BackupFeedError(f"--{label} feed unreadable: {exc}") from exc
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
                for key in ("items", "backups", "restores", "plans"):
                    if isinstance(parsed.get(key), list):
                        return parsed[key]
            return [parsed]
        return [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        raise BackupFeedError(f"--{label} feed unreadable: {exc}") from exc


# ----------------------------------------------------------------- identities


def backup_id_for(created_at, sources):
    parts = ",".join(f"{source['path']}:{source['sha256']}" for source in sources)
    return "bk-" + digest16(f"{created_at}|{parts}")


def restore_test_id_for(backup_id, tested_at, performed_by):
    return "rt-" + digest16(f"{backup_id}|{tested_at}|{performed_by}")


def plan_id_for(owner, rpo_target, rto_target, updated_at):
    return "plan-" + digest16(f"{owner}|{rpo_target}|{rto_target}|{updated_at}")


# ------------------------------------------------------------- state inventory


def state_inventory(apex_root):
    """Every json/jsonl state file a backup should cover, digest-recomputed."""
    apex_root = Path(apex_root)
    files = []
    for relative in STATE_SOURCES:
        base = apex_root / relative
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in (".json", ".jsonl"):
                continue
            rel = _rel(apex_root, path)
            if rel.startswith(COMPONENT_DIR + "/") or "__pycache__" in path.parts:
                continue
            sha, size = digest_file(path)
            files.append({"path": rel, "sha256": sha, "bytes": size, "rows": file_rows(path)})
    files.sort(key=lambda item: item["path"])
    return files


# ----------------------------------------------------------------- feed items


def _check_relative_path(value, where):
    if not isinstance(value, str) or not value.strip():
        raise BackupFeedError(f"{where}: path must be a non-empty relative path")
    path = value.strip().replace("\\", "/")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
        raise BackupFeedError(f"{where}: path must stay inside the apex workspace: {value!r}")
    if not any(path.endswith(suffix) for suffix in (".json", ".jsonl")):
        raise BackupFeedError(f"{where}: only .json / .jsonl state files are backed up: {value!r}")
    return path


def _normalise_manifest_source(raw, index):
    where = f"manifest.sources[{index}]"
    if not isinstance(raw, dict):
        raise BackupFeedError(f"{where}: source must be an object")
    path = _check_relative_path(raw.get("path"), where)
    sha = raw.get("sha256")
    if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha.strip().lower()):
        raise BackupFeedError(f"{where}: sha256 must be 64 hex characters")
    size = raw.get("bytes")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise BackupFeedError(f"{where}: bytes must be a non-negative integer")
    source = {"path": path, "sha256": sha.strip().lower(), "bytes": size}
    if raw.get("rows") is not None:
        rows = raw["rows"]
        if not isinstance(rows, int) or isinstance(rows, bool) or rows < 0:
            raise BackupFeedError(f"{where}: rows must be a non-negative integer")
        source["rows"] = rows
    return source


def normalise_manifest_candidate(raw, as_of):
    """Feed manifest -> candidate. Returns None when dated after as_of."""
    if not isinstance(raw, dict):
        raise BackupFeedError("manifest feed item must be an object")
    created_at = raw.get("created_at")
    if parse_ts(created_at) is None:
        raise BackupFeedError("manifest needs an ISO created_at timestamp")
    if not within_as_of(created_at, as_of):
        return None
    sources_raw = raw.get("sources")
    if not isinstance(sources_raw, list) or not sources_raw:
        raise BackupFeedError("manifest needs a non-empty sources list")
    sources = [_normalise_manifest_source(item, index) for index, item in enumerate(sources_raw)]
    paths = [source["path"] for source in sources]
    if len(set(paths)) != len(paths):
        raise BackupFeedError("manifest sources repeat a path")
    declared_head = raw.get("chain_head")
    if declared_head is not None and (not isinstance(declared_head, str) or not declared_head.strip()):
        raise BackupFeedError("manifest chain_head must be a non-empty string when supplied")
    backup_id = raw.get("backup_id")
    if backup_id is None:
        backup_id = backup_id_for(created_at, sources)
    elif not isinstance(backup_id, str) or not BACKUP_ID_RE.fullmatch(backup_id):
        raise BackupFeedError(f"backup_id {backup_id!r} does not match {BACKUP_ID_RE.pattern}")
    return {
        "backup_id": backup_id,
        "created_at": created_at,
        "sources": sources,
        "declared_chain_head": declared_head.strip() if declared_head else None,
    }


def verify_manifest(candidate, apex_root, chain_head):
    """Recompute every source digest from disk and build the manifest record."""
    apex_root = Path(apex_root)
    sources = []
    missing = []
    mismatched = []
    total_bytes = 0
    for declared in candidate["sources"]:
        total_bytes += declared["bytes"]
        path = apex_root / declared["path"]
        if not path.is_file():
            missing.append(declared["path"])
            sources.append(
                {
                    "path": declared["path"],
                    "sha256": declared["sha256"],
                    "bytes": declared["bytes"],
                    "rows": declared.get("rows", 0),
                    "present": False,
                }
            )
            continue
        sha, size = digest_file(path)
        sources.append(
            {
                "path": declared["path"],
                "sha256": sha,
                "bytes": size,
                "rows": file_rows(path),
                "present": True,
            }
        )
        if sha != declared["sha256"] or size != declared["bytes"]:
            mismatched.append(
                {
                    "path": declared["path"],
                    "expected_sha256": declared["sha256"],
                    "got_sha256": sha,
                    "expected_bytes": declared["bytes"],
                    "got_bytes": size,
                }
            )
    declared_head = candidate["declared_chain_head"]
    chain_head_ok = declared_head is None or declared_head == chain_head
    integrity_ok = not missing and not mismatched and chain_head_ok
    payload = {
        "backup_id": candidate["backup_id"],
        "created_at": candidate["created_at"],
        "sources": sources,
        "source_count": len(sources),
        "total_bytes": total_bytes,
        "chain_head": chain_head,
        "declared_chain_head": declared_head,
        "chain_head_ok": chain_head_ok,
        "integrity_ok": integrity_ok,
        "status": "verified" if integrity_ok else "integrity_failed",
        "missing": missing,
        "mismatched": mismatched,
        "spec": {
            "integrity": "sha256 + bytes recomputed from every source path on disk; chain_head must equal the audit ledger head at verification",
            "statuses": list(BACKUP_STATUSES),
        },
        "limits": {
            "record_not_copy": "the manifest describes a backup; this component does not copy or store the files",
            "immutable": "written once; a differing record for the same backup_id is a conflict",
            "head_is_as_of": "chain_head is the audit ledger head visible at as_of",
        },
    }
    return validate(stamp(payload, BACKUP_MANIFEST))


def normalise_restore_candidate(raw, as_of):
    """Restore test feed -> candidate. Returns None when dated after as_of."""
    if not isinstance(raw, dict):
        raise BackupFeedError("restore feed item must be an object")
    backup_id = raw.get("backup_id")
    if not isinstance(backup_id, str) or not backup_id.strip():
        raise BackupFeedError("restore test needs a backup_id")
    tested_at = raw.get("tested_at")
    if parse_ts(tested_at) is None:
        raise BackupFeedError("restore test needs an ISO tested_at timestamp")
    if not within_as_of(tested_at, as_of):
        return None
    performed_by = raw.get("performed_by")
    if not is_human_actor(performed_by):
        raise BackupFeedError(
            "restore test performed_by must be a human actor (human:<id>); llm / agent / service rejected"
        )
    restored_raw = raw.get("restored")
    if not isinstance(restored_raw, list):
        raise BackupFeedError("restore test needs a restored list of {path, sha256} entries")
    restored = []
    seen = set()
    for index, item in enumerate(restored_raw):
        where = f"restore.restored[{index}]"
        if not isinstance(item, dict):
            raise BackupFeedError(f"{where}: restored entry must be an object")
        path = _check_relative_path(item.get("path"), where)
        if path in seen:
            raise BackupFeedError(f"{where}: restored path repeated: {path}")
        seen.add(path)
        sha = item.get("sha256")
        if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha.strip().lower()):
            raise BackupFeedError(f"{where}: sha256 must be 64 hex characters")
        restored.append({"path": path, "sha256": sha.strip().lower()})
    note = raw.get("note")
    if note is not None and not isinstance(note, str):
        raise BackupFeedError("restore test note must be a string")
    return {
        "backup_id": backup_id.strip(),
        "tested_at": tested_at,
        "performed_by": performed_by.strip(),
        "restored": restored,
        "note": note,
    }


def build_restore_test(candidate, manifest):
    """Compare restored digests with the manifest; any difference is a fail."""
    expected = {source["path"]: source for source in manifest["sources"]}
    got = {item["path"]: item["sha256"] for item in candidate["restored"]}
    mismatches = []
    for path in sorted(expected):
        if path not in got:
            mismatches.append(
                {"path": path, "expected": expected[path]["sha256"], "got": None, "reason": "missing"}
            )
        elif got[path] != expected[path]["sha256"]:
            mismatches.append(
                {
                    "path": path,
                    "expected": expected[path]["sha256"],
                    "got": got[path],
                    "reason": "digest_mismatch",
                }
            )
    for path in sorted(got):
        if path not in expected:
            mismatches.append(
                {"path": path, "expected": None, "got": got[path], "reason": "unexpected"}
            )
    matched = not mismatches
    payload = {
        "test_id": restore_test_id_for(
            candidate["backup_id"], candidate["tested_at"], candidate["performed_by"]
        ),
        "backup_id": candidate["backup_id"],
        "tested_at": candidate["tested_at"],
        "status": "pass" if matched else "fail",
        "matched": matched,
        "mismatches": mismatches,
        "performed_by": candidate["performed_by"],
        "source_count": len(expected),
        "restored_count": len(got),
        "note": candidate.get("note"),
        "spec": {
            "comparison": "every manifest source path must be restored with the same sha256; missing, changed or unexpected paths fail the test",
            "statuses": list(RESTORE_STATUSES),
        },
    }
    return validate(stamp(payload, BACKUP_RESTORE_TEST))


def _target_minutes(value, name):
    if value is None:
        return None
    if not is_number(value) or value <= 0:
        raise BackupFeedError(f"{name} must be a positive number of minutes or null")
    return value


def normalise_plan_candidate(raw, as_of):
    """Recovery plan feed -> candidate. Returns None when dated after as_of."""
    if not isinstance(raw, dict):
        raise BackupFeedError("plan feed item must be an object")
    owner = raw.get("owner")
    if not isinstance(owner, str) or not owner.strip():
        raise BackupFeedError("recovery plan needs an owner")
    updated_at = raw.get("updated_at")
    if updated_at is None:
        updated_at = f"{as_of}T00:00:00Z"
    if parse_ts(updated_at) is None:
        raise BackupFeedError("recovery plan updated_at must be an ISO timestamp")
    if not within_as_of(updated_at, as_of):
        return None
    rpo = _target_minutes(raw.get("rpo_target"), "rpo_target")
    rto = _target_minutes(raw.get("rto_target"), "rto_target")
    plan_id = raw.get("plan_id")
    if plan_id is None:
        plan_id = plan_id_for(owner.strip(), rpo, rto, updated_at)
    elif not isinstance(plan_id, str) or not BACKUP_ID_RE.fullmatch(plan_id):
        raise BackupFeedError(f"plan_id {plan_id!r} is not a valid id")
    return {
        "plan_id": plan_id,
        "owner": owner.strip(),
        "rpo_target": rpo,
        "rto_target": rto,
        "updated_at": updated_at,
    }


def build_plan(candidate):
    payload = {
        "plan_id": candidate["plan_id"],
        "rpo_target": candidate["rpo_target"],
        "rto_target": candidate["rto_target"],
        "restart_preconditions": list(PRECONDITIONS),
        "updated_at": candidate["updated_at"],
        "owner": candidate["owner"],
        "targets_defined": candidate["rpo_target"] is not None or candidate["rto_target"] is not None,
        "spec": {
            "rpo_target": "maximum acceptable data loss in minutes, measured back from the failure; null when undefined",
            "rto_target": "maximum acceptable downtime in minutes, measured forward from the failure; null when undefined",
            "preconditions": list(PRECONDITIONS),
        },
        "limits": {
            "no_invented_targets": "targets stay null unless the plan defines them; this component never picks a number",
            "safe_order": "restore -> verify chain -> reconcile broker -> paper mode -> human review -> (then) live arm",
            "targets_are_commitments": "rpo/rto are owner commitments; the restore test rate is the evidence they hold",
        },
    }
    return validate(stamp(payload, DR_PLAN))


def normalise_approval(raw, as_of):
    """Restart approval feed -> record fields. None when not supplied."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise BackupFeedError("restart approval must be an object")
    approved_by = raw.get("approved_by")
    if not is_human_actor(approved_by):
        raise BackupFeedError("restart approval must be signed by a human actor (human:<id>)")
    approved_at = raw.get("approved_at")
    if parse_ts(approved_at) is None:
        raise BackupFeedError("restart approval needs an ISO approved_at timestamp")
    if not within_as_of(approved_at, as_of):
        raise BackupFeedError("restart approval approved_at is after as_of")
    backup_id = raw.get("backup_id")
    if not isinstance(backup_id, str) or not backup_id.strip():
        raise BackupFeedError("restart approval must name the backup_id it approves")
    note = raw.get("note")
    if note is not None and not isinstance(note, str):
        raise BackupFeedError("restart approval note must be a string")
    return {
        "approved_by": approved_by.strip(),
        "approved_at": approved_at,
        "backup_id": backup_id.strip(),
        "note": note,
    }


# ----------------------------------------------------------------- state reads


def audit_state(apex_root, as_of):
    """Hash-chain verification of the audit ledger prefix visible at as_of."""
    folder = Path(apex_root) / AUDIT_DIR
    files = sorted(path.name for path in folder.glob("*.jsonl")) if folder.is_dir() else []
    if not files:
        return {
            "ok": False,
            "reason": "audit_ledger_missing",
            "events": 0,
            "ledger_events": 0,
            "head_hash": None,
            "problems": [],
            "files": [],
        }
    try:
        events = read_events(folder)
    except AuditError as exc:
        return {
            "ok": False,
            "reason": "audit_ledger_unreadable",
            "events": 0,
            "ledger_events": 0,
            "head_hash": None,
            "problems": [{"code": "file_unreadable", "detail": str(exc)}],
            "files": files,
        }
    visible = [record for record in events if within_as_of(record.get("ts"), as_of)]
    problems = []
    prev = GENESIS
    expected_seq = 0
    for position, record in enumerate(visible, start=1):
        if record.get("prev_hash") != prev:
            problems.append(
                {"line": position, "code": "prev_hash_mismatch", "detail": f"prev_hash {record.get('prev_hash')!r} != {prev!r}"}
            )
        body = {key: value for key, value in record.items() if key != "hash"}
        if record.get("hash") != event_hash(record.get("prev_hash"), body):
            problems.append({"line": position, "code": "hash_mismatch", "detail": "line content does not match its hash"})
        if record.get("seq") != expected_seq + 1:
            problems.append(
                {"line": position, "code": "seq_gap", "detail": f"seq {record.get('seq')!r}, expected {expected_seq + 1}"}
            )
        if isinstance(record.get("seq"), int):
            expected_seq = record["seq"]
        else:
            expected_seq += 1
        prev = record.get("hash")
    head_hash = visible[-1].get("hash") if visible else None
    ok = not problems and bool(visible)
    reason = None if ok else ("audit_ledger_empty" if not visible else "audit_chain_broken")
    return {
        "ok": ok,
        "reason": reason,
        "events": len(visible),
        "ledger_events": len(events),
        "head_hash": head_hash,
        "problems": problems,
        "files": files,
    }


def latest_recon(apex_root, as_of):
    """(day, rel_path, doc) of the newest recon dated <= as_of; None when absent."""
    folder = Path(apex_root) / RECON_DIR
    if not folder.is_dir():
        return None
    dated = []
    for path in folder.glob("*.json"):
        day = date_part(path.stem)
        if day is None or day > as_of:
            continue
        dated.append((day, path))
    if not dated:
        return None
    day, path = sorted(dated)[-1]
    return day, _rel(apex_root, path), read_json(path)


def age_days(day, as_of):
    return (_date.fromisoformat(as_of) - _date.fromisoformat(day)).days


# -------------------------------------------------------------- restart auth


def _latest_backup(manifests, as_of):
    visible = [record for record in manifests if within_as_of(record.get("created_at"), as_of)]
    if not visible:
        return None
    return max(visible, key=lambda record: (str(parse_ts(record.get("created_at"))), record["backup_id"]))


def _latest_restore(restore_tests, backup_id, as_of):
    visible = [
        record
        for record in restore_tests
        if record.get("backup_id") == backup_id and within_as_of(record.get("tested_at"), as_of)
    ]
    if not visible:
        return None
    return max(visible, key=lambda record: (str(parse_ts(record.get("tested_at"))), record["test_id"]))


def _latest_plan(plans, as_of):
    visible = [record for record in plans if within_as_of(record.get("updated_at"), as_of)]
    if not visible:
        return None
    return max(visible, key=lambda record: (str(parse_ts(record.get("updated_at"))), record["plan_id"]))


def build_restart_auth(
    apex_root,
    as_of,
    *,
    manifests,
    restore_tests,
    plans,
    approval,
    audit,
    recon,
    kill,
    mode,
    inventory,
):
    apex_root = Path(apex_root)
    checks = []

    def add(name, passed, reason, evidence_ref):
        checks.append({"name": name, "passed": bool(passed), "reason": reason, "evidence_ref": evidence_ref})

    backup = _latest_backup(manifests, as_of)
    if backup is None:
        add("backup_verified", False, "no_backup", None)
    else:
        ref = f"{COMPONENT_DIR}/backup/manifests/{backup['backup_id']}.json"
        if backup.get("integrity_ok") is True and backup.get("status") == "verified":
            add("backup_verified", True, None, ref)
        else:
            add("backup_verified", False, "backup_integrity_failed", ref)

    restore = None
    if backup is not None:
        restore = _latest_restore(restore_tests, backup["backup_id"], as_of)
    if restore is None:
        add("restore_test_pass", False, "restore_not_tested", None)
    else:
        ref = f"{COMPONENT_DIR}/backup/restore_tests/{restore['test_id']}.json"
        if restore.get("status") == "pass" and restore.get("matched") is True:
            add("restore_test_pass", True, None, ref)
        else:
            add("restore_test_pass", False, "restore_test_failed", ref)

    plan = _latest_plan(plans, as_of)
    if plan is None:
        add("recovery_plan_present", False, "recovery_plan_missing", None)
    else:
        add("recovery_plan_present", True, None, f"{COMPONENT_DIR}/dr/plans/{plan['plan_id']}.json")

    audit_ref = f"{AUDIT_DIR}/{audit['files'][-1]}" if audit.get("files") else None
    if audit.get("ok"):
        add("audit_chain_ok", True, None, audit_ref)
    else:
        add("audit_chain_ok", False, audit.get("reason") or "audit_chain_broken", audit_ref)

    if recon is None:
        add("broker_reconciled", False, "recon_missing", None)
    else:
        recon_day, recon_ref, doc = recon
        if not isinstance(doc, dict):
            add("broker_reconciled", False, "recon_unreadable", recon_ref)
        elif age_days(recon_day, as_of) > MAX_RECON_AGE_DAYS:
            add("broker_reconciled", False, "recon_stale", recon_ref)
        elif doc.get("status") not in RECON_OK_STATUSES or doc.get("mismatch_count") not in (0, None):
            add("broker_reconciled", False, "recon_mismatch", recon_ref)
        elif doc.get("internal_open_orders"):
            add("broker_reconciled", False, "open_orders_present", recon_ref)
        else:
            add("broker_reconciled", True, None, recon_ref)

    if isinstance(kill, dict) and kill.get("available") is True and kill.get("status") in KILL_OK_STATUSES:
        add("kill_switch_readable", True, None, KILL_PATH)
    else:
        add("kill_switch_readable", False, "kill_switch_unreadable", KILL_PATH if kill is not None else None)

    if isinstance(mode, dict) and mode.get("mode") == "paper" and mode.get("live_allowed") is False:
        add("mode_default_paper", True, None, MODE_PATH)
    elif isinstance(mode, dict) and mode.get("mode") != "paper":
        add("mode_default_paper", False, "mode_not_paper", MODE_PATH)
    else:
        add("mode_default_paper", False, "mode_unavailable", MODE_PATH if mode is not None else None)

    if approval is None:
        add("human_restart_approval", False, "human_approval_missing", None)
    elif backup is not None and approval.get("backup_id") != backup["backup_id"]:
        add("human_restart_approval", False, "approval_backup_mismatch", None)
    else:
        add(
            "human_restart_approval",
            True,
            None,
            f"approval:{digest16(approval['approved_by'] + '|' + approval['approved_at'] + '|' + approval['backup_id'])}",
        )

    passed = all(check["passed"] for check in checks)
    failed_checks = [check["name"] for check in checks if not check["passed"]]
    blocked_by = [check["reason"] if check["reason"] else check["name"] for check in checks if not check["passed"]]

    state_readable = any(
        (
            audit.get("files"),
            recon is not None,
            isinstance(kill, dict),
            isinstance(mode, dict),
        )
    )
    if passed:
        status = "authorized"
    elif state_readable:
        status = "blocked"
    else:
        status = "unavailable"

    payload = {
        "as_of": as_of,
        "status": status,
        "passed": passed,
        "passed_count": sum(1 for check in checks if check["passed"]),
        "check_count": len(checks),
        "checks": checks,
        "failed_checks": failed_checks,
        "blocked_by": blocked_by,
        "authorized_by": approval["approved_by"] if passed and approval else None,
        "approval": approval,
        "backup_id": backup["backup_id"] if backup else None,
        "restore_test_id": restore["test_id"] if restore else None,
        "plan_id": plan["plan_id"] if plan else None,
        "sources_checked": {
            "audit_chain": {
                "ok": bool(audit.get("ok")),
                "events": audit.get("events", 0),
                "head_hash": audit.get("head_hash"),
                "ledger_events": audit.get("ledger_events", 0),
            },
            "recon": {
                "available": recon is not None and isinstance(recon[2], dict),
                "date": recon[0] if recon else None,
                "status": recon[2].get("status") if recon and isinstance(recon[2], dict) else None,
            },
            "kill_switch": {
                "available": isinstance(kill, dict),
                "status": kill.get("status") if isinstance(kill, dict) else None,
                "armed": kill.get("armed") if isinstance(kill, dict) else None,
            },
            "mode": {
                "available": isinstance(mode, dict),
                "mode": mode.get("mode") if isinstance(mode, dict) else None,
                "live_allowed": mode.get("live_allowed") if isinstance(mode, dict) else None,
            },
            "manifests": len(manifests),
            "restore_tests": len(restore_tests),
            "plans": len(plans),
            "state_inventory": {
                "files": len(inventory),
                "bytes": sum(item["bytes"] for item in inventory),
            },
        },
        "spec": {
            "component": SPEC["component"],
            "preconditions": list(PRECONDITIONS),
            "recon_ok_statuses": list(RECON_OK_STATUSES),
            "max_recon_age_days": MAX_RECON_AGE_DAYS,
        },
        "limits": {
            "authorize_only": "this record authorizes; it does not restart anything",
            "fail_closed": "every precondition must pass; any miss blocks the restart",
            "default_paper": "an authorized restart still starts in paper; live needs 08.09 human arm and 10.10 sign-off",
            "human_only": "authorized_by is a human actor; llm / agent / service cannot approve",
        },
    }
    return validate(stamp(payload, DR_RESTART_AUTH))


# -------------------------------------------------------------------- writing


def _load_records(directory):
    records = []
    folder = Path(directory)
    if not folder.is_dir():
        return records
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json":
            continue
        doc = read_json(path)
        if isinstance(doc, dict) and doc.get("schema"):
            records.append(doc)
    return records


def write_immutable(path, record):
    """Create-only write. Returns 'written' or 'duplicate'; conflict raises."""
    path = Path(path)
    validate(record)
    if path.exists():
        existing = read_json(path)
        if existing is None:
            raise BackupConflict(f"existing record unreadable: {path.name}")
        if canonical_json(existing) == canonical_json(record):
            return "duplicate"
        raise BackupConflict(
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
        raise BackupConflict(f"existing record unreadable: {path.name}")
    if canonical_json(existing) != canonical_json(record):
        raise BackupConflict(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )


def write_json(path, record):
    path = Path(path)
    validate(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


# ----------------------------------------------------------------------- run


def default_as_of(apex_root):
    """Latest dated input on disk (recon, audit month, mode as_of) — no wall clock."""
    apex_root = Path(apex_root)
    days = []
    recon_dir = apex_root / RECON_DIR
    if recon_dir.is_dir():
        days.extend(date_part(path.stem) for path in recon_dir.glob("*.json"))
    audit_dir = apex_root / AUDIT_DIR
    if audit_dir.is_dir():
        for path in audit_dir.glob("*.jsonl"):
            month = date_part(path.stem + "-01")
            if month is None:
                continue
            try:
                events = read_events(audit_dir)
            except AuditError:
                events = []
            for record in events:
                day = date_part(record.get("ts"))
                if day:
                    days.append(day)
            break
    mode = read_json(apex_root / MODE_PATH)
    if isinstance(mode, dict):
        days.append(date_part(mode.get("as_of")))
    valid = [day for day in days if day]
    return max(valid) if valid else None


def run_backup_dr(
    apex_root,
    as_of,
    *,
    write=True,
    out_root=None,
    backup_feed_items=None,
    restore_feed_items=None,
    plan_feed_items=None,
    approval=None,
):
    apex_root = Path(apex_root)
    day = date_part(as_of)
    if day is None:
        raise BackupFeedError(f"as_of must be YYYY-MM-DD, got {as_of!r}")
    out = Path(out_root) if out_root else apex_root / COMPONENT_DIR
    manifests_dir = out / "backup" / "manifests"
    restore_dir = out / "backup" / "restore_tests"
    plans_dir = out / "dr" / "plans"
    auth_dir = out / "dr" / "restart_auth"

    audit = audit_state(apex_root, day)
    chain_head = audit.get("head_hash")

    existing_manifests = _load_records(manifests_dir)
    existing_restores = _load_records(restore_dir)
    existing_plans = _load_records(plans_dir)

    manifests_by_id = {record["backup_id"]: record for record in existing_manifests}
    new_manifests = []
    duplicate_manifests = 0
    for raw in backup_feed_items or []:
        candidate = normalise_manifest_candidate(raw, day)
        if candidate is None:
            continue
        backup_id = candidate["backup_id"]
        if backup_id in manifests_by_id:
            duplicate_manifests += 1
            continue
        record = verify_manifest(candidate, apex_root, chain_head)
        clash = next((item for item in new_manifests if item["backup_id"] == backup_id), None)
        if clash is not None:
            if canonical_json(clash) != canonical_json(record):
                raise BackupConflict(f"manifest {backup_id} appears twice with different content — nothing written")
            duplicate_manifests += 1
            continue
        new_manifests.append(record)
        manifests_by_id[backup_id] = record

    manifests = list(existing_manifests) + new_manifests

    restore_ids = {record["test_id"] for record in existing_restores}
    new_restores = []
    duplicate_restores = 0
    for raw in restore_feed_items or []:
        candidate = normalise_restore_candidate(raw, day)
        if candidate is None:
            continue
        manifest = manifests_by_id.get(candidate["backup_id"])
        if manifest is None:
            raise BackupFeedError(f"restore test references unknown backup {candidate['backup_id']}")
        record = build_restore_test(candidate, manifest)
        test_id = record["test_id"]
        if test_id in restore_ids:
            current = next(
                (item for item in existing_restores + new_restores if item["test_id"] == test_id), None
            )
            if current is not None and canonical_json(current) != canonical_json(record):
                raise BackupConflict(
                    f"restore test {test_id} already exists with different content — nothing written"
                )
            duplicate_restores += 1
            continue
        new_restores.append(record)
        restore_ids.add(test_id)
    restore_tests = list(existing_restores) + new_restores

    plans_by_id = {record["plan_id"]: record for record in existing_plans}
    new_plans = []
    duplicate_plans = 0
    for raw in plan_feed_items or []:
        candidate = normalise_plan_candidate(raw, day)
        if candidate is None:
            continue
        record = build_plan(candidate)
        plan_id = record["plan_id"]
        if plan_id in plans_by_id:
            current = plans_by_id[plan_id]
            if canonical_json(current) != canonical_json(record):
                raise BackupConflict(
                    f"recovery plan {plan_id} already exists with different content — nothing written"
                )
            duplicate_plans += 1
            continue
        candidate_plan = next((item for item in new_plans if item["plan_id"] == plan_id), None)
        if candidate_plan is not None:
            if canonical_json(candidate_plan) != canonical_json(record):
                raise BackupConflict(
                    f"recovery plan {plan_id} appears twice with different content — nothing written"
                )
            duplicate_plans += 1
            continue
        new_plans.append(record)
        plans_by_id[plan_id] = record
    plans = list(existing_plans) + new_plans

    approval_record = normalise_approval(approval, day)

    recon = latest_recon(apex_root, day)
    kill = read_json(apex_root / KILL_PATH)
    mode = read_json(apex_root / MODE_PATH)
    inventory = state_inventory(apex_root)

    restart_auth = build_restart_auth(
        apex_root,
        day,
        manifests=manifests,
        restore_tests=restore_tests,
        plans=plans,
        approval=approval_record,
        audit=audit,
        recon=recon,
        kill=kill,
        mode=mode,
        inventory=inventory,
    )

    for record in new_manifests:
        check_conflict(manifests_dir / f"{record['backup_id']}.json", record)
    for record in new_restores:
        check_conflict(restore_dir / f"{record['test_id']}.json", record)
    for record in new_plans:
        check_conflict(plans_dir / f"{record['plan_id']}.json", record)

    written_manifests = 0
    written_restores = 0
    written_plans = 0
    if write:
        for record in new_manifests:
            if write_immutable(manifests_dir / f"{record['backup_id']}.json", record) == "written":
                written_manifests += 1
        for record in new_restores:
            if write_immutable(restore_dir / f"{record['test_id']}.json", record) == "written":
                written_restores += 1
        for record in new_plans:
            if write_immutable(plans_dir / f"{record['plan_id']}.json", record) == "written":
                written_plans += 1
        write_json(auth_dir / f"{day}.json", restart_auth)

    latest_restore = None
    for record in restore_tests:
        if not within_as_of(record.get("tested_at"), day):
            continue
        if latest_restore is None or str(parse_ts(record.get("tested_at"))) > str(
            parse_ts(latest_restore.get("tested_at"))
        ):
            latest_restore = record
    visible_tests = [
        record for record in restore_tests if within_as_of(record.get("tested_at"), day)
    ]
    pass_rate = (
        round(sum(1 for record in visible_tests if record.get("status") == "pass") / len(visible_tests), 4)
        if visible_tests
        else None
    )
    active_plan = _latest_plan(plans, day)

    return {
        "as_of": day,
        "manifests": manifests,
        "restore_tests": restore_tests,
        "plans": plans,
        "restart_auth": restart_auth,
        "approval": approval_record,
        "audit": audit,
        "inventory": inventory,
        "summary": {
            "backups": len(manifests),
            "backups_verified": sum(1 for record in manifests if record.get("status") == "verified"),
            "backups_failed": sum(1 for record in manifests if record.get("status") != "verified"),
            "status": "no_backups" if not manifests else (
                "verified" if any(record.get("status") == "verified" for record in manifests) else "integrity_failed"
            ),
            "restore_tests": len(visible_tests),
            "last_restore_test": latest_restore["tested_at"] if latest_restore else None,
            "restore_test_pass_rate": pass_rate,
            "plan": active_plan["plan_id"] if active_plan else None,
            "rpo_target": active_plan["rpo_target"] if active_plan else None,
            "rto_target": active_plan["rto_target"] if active_plan else None,
            "state_inventory": {
                "files": len(inventory),
                "bytes": sum(item["bytes"] for item in inventory),
            },
        },
        "written": {
            "manifests": written_manifests,
            "restore_tests": written_restores,
            "plans": written_plans,
            "restart_auth": 1 if write else 0,
        },
        "duplicates": {
            "manifests": duplicate_manifests,
            "restore_tests": duplicate_restores,
            "plans": duplicate_plans,
        },
        "paths": {
            "restart_auth": str(auth_dir / f"{day}.json"),
        },
    }
