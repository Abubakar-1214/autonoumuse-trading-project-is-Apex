"""Secrets and credential governance (10.03).

Contract: apex/10_governance/03_secrets_governance/CONTEXT.md

Credentials, API keys aur tokens ka inventory aur governance — sirf references
(`vault://…`, `env:NAME`), kabhi value nahi. Har ref ka owner, purpose, scope,
rotation status aur due date; record/log/trace par leak scan (pattern + entropy)
bina value print kiye; rotation overdue par alert ref. Fail-closed: value-shaped
key feed mein aaye to reject.

Rules that never bend:

    reference only       a secret is a reference, never a value; vault:// or env:
                         shape only; value-shaped keys are refused before any write
    no value ever        report/inventory/log carry name, reference, masked preview
                         and sha256 digests only; the report is self-scanned before
                         it is written
    append-only          secrets/refs/<secret_id>.json and secrets/rotations/<id>.json
                         are create-only; a differing collision is refused, never
                         overwritten; inventory.json is a deterministic snapshot
    no look-ahead        last_rotated and rotation events must be <= as_of; scan
                         skips records dated after as_of; no wall clock
    honest unavailable   no secret store on disk -> status unavailable with a named
                         reason; observed config refs are listed but unverified
    no execution         Layer 10 authorizes/governs, it never executes or reads a
                         secret value

Today on disk (2026-12-30): no vault/secret store, 4 config-observed references
(2 vault refs in ops control plane secrets.yaml, 2 env auth refs in source
approvals), 0 feed refs, 0 rotation records -> status `unavailable`.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from records import SECRET_REF, SECRET_REPORT, stamp, validate

UTC = timezone.utc

VAULT_REF = re.compile(r"^vault://[A-Za-z0-9][A-Za-z0-9_./-]*$")
ENV_REF = re.compile(r"^env:[A-Z][A-Z0-9_]*$")

FORBIDDEN_KEYS = {
    "value",
    "secret",
    "secret_value",
    "token",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "key",
    "credential",
    "credentials",
    "client_secret",
}

CONFIG_SECRETS = "00_acquisition/10_ops_control_plane/secrets.yaml"
SOURCE_REGISTRY_DIR = "00_acquisition/01_source_registry/sources"
EGRESS_CONFIG = "00_acquisition/10_ops_control_plane/egress_allowlist.json"

SCAN_GLOBS = (
    "08_risk_execution/10_audit/audit/*.jsonl",
    "08_risk_execution/09_mode_gate/state/*.json",
    "08_risk_execution/08_kill_switch/state/*.json",
    "08_risk_execution/07_position_reconciliation/recon/**/*.json",
    "08_risk_execution/04_order_routing/confirmations/*.json",
    "08_risk_execution/05_fill_tracking/**/*.json",
    "08_risk_execution/06_trade_lifecycle/**/*.json",
    "09_learning_eval/**/*.json",
    "09_learning_eval/**/*.jsonl",
    "07_strategy/10_decision_gate/decision/**/*.json",
    "07_strategy/04_strategy_library/library/**/*.json",
    "10_governance/**/*.json",
    "10_governance/**/*.jsonl",
    "agents/records/**/*.json",
)

# Value-shaped patterns: a match is a leaked secret value, never a reference.
SECRET_VALUE_PATTERNS = (
    ("private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"), 0),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), 0),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+([A-Za-z0-9\-._~+/]{12,}=*)"), 1),
    ("provider_key", re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{16,}\b"), 0),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), 0),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), 0),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), 0),
    (
        "assigned_secret",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*[\"']?([A-Za-z0-9_\-./+]{8,})"
        ),
        1,
    ),
)

ENTROPY_MIN_LEN = 28
ENTROPY_MIN_BITS = 3.8

# Fields that carry identifiers, paths or digests — pattern rules still apply, but
# the entropy rule skips them so record ids are not reported as secrets.
ENTROPY_SKIP_FIELDS = {
    "id",
    "context",
    "path",
    "source",
    "source_ref",
    "source_refs",
    "ref",
    "schema",
    "name",
    "digest",
    "hash",
    "sha256",
    "schema_id",
}

LIMITS = {
    "reference_only": "a secret is a reference (vault://… or env:NAME), never a value; any other shape is refused",
    "no_value_ever": "records, inventory and report carry name/reference/masked preview/sha256 only; the report is self-scanned before writing",
    "value_key_rejected": "value-shaped keys (value, secret, token, password, api_key, key, credential, client_secret) in any feed item -> exit 2, nothing written",
    "immutable_records": "secrets/refs/<secret_id>.json and secrets/rotations/<rotation_id>.json are create-only; a differing collision is refused, never overwritten",
    "no_look_ahead": "last_rotated and rotation events must be <= as_of; scan skips records dated after as_of; no wall clock",
    "honest_unavailable": "no secret store on disk -> status unavailable with a named reason; observed config refs stay unverified",
    "egress_default_block": "no egress allowlist config -> unavailable, which is a block, not a pass",
    "no_execution": "Layer 10 governs secrets; this module never reads, sends or injects a secret value",
}


class SecretError(RuntimeError):
    """Raised when a reference, rotation or record cannot be trusted."""


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def digest16(obj):
    return sha256_hex(canonical_json(obj))[:16]


def parse_ts(value):
    """Parse an ISO-8601 date or timestamp into an aware UTC datetime; None if invalid."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)
        else:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        return None


def as_of_instant(value):
    """The instant an --date (or timestamp) covers. A bare date means end of that day."""
    dt = parse_ts(value)
    if dt is None:
        raise SecretError(f"invalid as_of date/timestamp: {value!r}")
    if isinstance(value, str) and len(value.strip()) == 10:
        dt = dt.replace(hour=23, minute=59, second=59)
    return dt


def fmt_ts(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_reference(text):
    return isinstance(text, str) and bool(VAULT_REF.match(text) or ENV_REF.match(text))


def reference_kind(text):
    if not isinstance(text, str):
        return "invalid"
    if VAULT_REF.match(text):
        return "vault"
    if ENV_REF.match(text):
        return "env"
    return "invalid"


def secret_id_for(name, reference):
    return "sec-" + digest16({"name": name, "reference": reference})


def rotation_id_for(secret_id, rotated_at, actor):
    return "rot-" + digest16({"secret_id": secret_id, "rotated_at": rotated_at, "actor": actor})


def forbidden_keys_in(obj, pointer=""):
    """Return dotted paths of value-shaped keys anywhere inside a feed item."""
    found = []
    if isinstance(obj, dict):
        for key, item in obj.items():
            path = f"{pointer}.{key}" if pointer else str(key)
            if str(key).strip().lower() in FORBIDDEN_KEYS:
                found.append(path)
            found.extend(forbidden_keys_in(item, path))
    elif isinstance(obj, list):
        for index, item in enumerate(obj):
            found.extend(forbidden_keys_in(item, f"{pointer}[{index}]"))
    return found


def mask_value(text):
    """Masked preview safe to store: first 3 + last 2 characters, never the value."""
    text = str(text)
    if len(text) <= 8:
        return "*" * len(text)
    return text[:3] + "…" + text[-2:]


def shannon_entropy(text):
    if not text:
        return 0.0
    counts = {}
    for char in text:
        counts[char] = counts.get(char, 0) + 1
    length = len(text)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def looks_high_entropy(text):
    if not isinstance(text, str):
        return False
    if len(text) < ENTROPY_MIN_LEN or len(text) > 200:
        return False
    if any(char.isspace() for char in text):
        return False
    if any(char in text for char in "._/\\"):
        return False
    if is_reference(text):
        return False
    stripped = text.replace("-", "")
    if stripped and all(char in "0123456789abcdefABCDEF" for char in stripped):
        return False
    has_lower = any(char.islower() for char in text)
    has_upper = any(char.isupper() for char in text)
    has_digit = any(char.isdigit() for char in text)
    if not (has_lower and has_upper and has_digit):
        return False
    return shannon_entropy(text) >= ENTROPY_MIN_BITS


# ------------------------------------------------------------ reference records


def build_ref(item, as_of, origin="feed"):
    """Build one apex.secret.ref/v1 from a feed item; refuse values and future dates."""
    if not isinstance(item, dict):
        raise SecretError("secret feed item must be an object")
    bad_keys = forbidden_keys_in(item)
    if bad_keys:
        raise SecretError(
            f"value-shaped key(s) refused: {bad_keys} — references only, never a value"
        )
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        raise SecretError("secret feed item needs a non-empty name")
    name = name.strip()
    reference = item.get("reference")
    if not is_reference(reference):
        raise SecretError(
            f"secret {name!r} reference must be vault://… or env:NAME, got {reference!r}"
        )
    owner = item.get("owner")
    if owner is not None and (not isinstance(owner, str) or not owner.strip()):
        raise SecretError(f"secret {name!r} owner must be a non-empty string or null")
    purpose = item.get("purpose", "")
    if not isinstance(purpose, str):
        raise SecretError(f"secret {name!r} purpose must be a string")
    scope = item.get("scope", [])
    if isinstance(scope, str):
        scope = [scope]
    if not isinstance(scope, list) or any(not isinstance(s, str) or not s.strip() for s in scope):
        raise SecretError(f"secret {name!r} scope must be a list of non-empty strings")
    rotation_days = item.get("rotation_days")
    if rotation_days is not None:
        if not isinstance(rotation_days, int) or isinstance(rotation_days, bool) or rotation_days <= 0:
            raise SecretError(f"secret {name!r} rotation_days must be a positive integer or null")
    last_rotated = item.get("last_rotated")
    if last_rotated is not None:
        dt = parse_ts(last_rotated)
        if dt is None:
            raise SecretError(f"secret {name!r} last_rotated is not a valid timestamp")
        if dt > as_of_instant(as_of):
            raise SecretError(f"secret {name!r} last_rotated {last_rotated} is after as_of {as_of}")
        last_rotated = fmt_ts(dt)
    revoked = item.get("revoked", False)
    if not isinstance(revoked, bool):
        raise SecretError(f"secret {name!r} revoked must be a boolean")
    if origin == "config_observed":
        owner = owner if owner is not None else "unknown"
    payload = {
        "secret_id": secret_id_for(name, reference),
        "name": name,
        "reference": reference,
        "owner": owner,
        "purpose": purpose,
        "scope": list(dict.fromkeys(scope)),
        "rotation_days": rotation_days,
        "last_rotated": last_rotated,
        "next_rotation_due": None,
        "status": "unverified",
        "origin": origin,
        "source_refs": sorted(set(item.get("source_refs") or [])),
        "as_of": as_of,
    }
    if revoked:
        payload["revoked"] = True
    status, next_due = summarise_ref(payload, as_of)
    payload["status"] = status
    payload["next_rotation_due"] = next_due
    return validate(stamp(payload, SECRET_REF))


def stable_ref_fields(record):
    return {
        "secret_id": record.get("secret_id"),
        "name": record.get("name"),
        "reference": record.get("reference"),
        "owner": record.get("owner"),
        "purpose": record.get("purpose"),
        "scope": list(record.get("scope") or []),
        "rotation_days": record.get("rotation_days"),
        "origin": record.get("origin"),
        "revoked": bool(record.get("revoked", False)),
    }


def summarise_ref(record, as_of):
    """Compute (status, next_rotation_due) for a ref as of a date."""
    as_of_dt = as_of_instant(as_of)
    days = record.get("rotation_days")
    last = parse_ts(record.get("last_rotated")) if record.get("last_rotated") else None
    next_due = None
    if last is not None and isinstance(days, int) and days > 0:
        next_due = fmt_ts(last + timedelta(days=days))
    if record.get("revoked"):
        return "revoked", next_due
    if last is None or next_due is None:
        return "unverified", next_due
    if as_of_dt > parse_ts(next_due):
        return "overdue", next_due
    return "active", next_due


def _parse_secrets_yaml(path, apex_root):
    """Minimal stdlib parse of the two-level refs-only secrets.yaml."""
    refs = []
    group = None
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SecretError(f"secrets config unreadable: {exc}")
    for raw in lines:
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith((" ", "\t")) and line.endswith(":"):
            group = line[:-1].strip()
            continue
        if line.startswith((" ", "\t")) and ":" in line and group:
            key, value = line.strip().split(":", 1)
            value = value.strip().strip('"').strip("'")
            if is_reference(value):
                refs.append(
                    {
                        "name": f"{group}.{key.strip()}",
                        "reference": value,
                        "owner": "unknown",
                        "purpose": f"ops control plane secret ref ({group}.{key.strip()})",
                        "scope": ["ops_control_plane", f"provider:{group}"],
                        "source_refs": [path.relative_to(apex_root).as_posix()],
                    }
                )
    return refs


def _parse_source_auth(path, apex_root):
    """Observed auth reference from a source approval's front matter."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SecretError(f"source approval unreadable: {exc}")
    source_id = path.stem
    auth = None
    for line in text.splitlines():
        if line.startswith("auth:"):
            auth = line.split(":", 1)[1].strip()
            break
    if auth is None or auth == "none" or not is_reference(auth):
        return []
    return [
        {
            "name": f"{source_id}.auth",
            "reference": auth,
            "owner": "unknown",
            "purpose": f"source auth reference ({source_id})",
            "scope": [f"source:{source_id}"],
            "source_refs": [path.relative_to(apex_root).as_posix()],
        }
    ]


def discover_config_refs(apex_root, as_of):
    """References actually present on disk (ops secrets.yaml + source approvals)."""
    root = Path(apex_root)
    items = []
    secrets_path = root / CONFIG_SECRETS
    if secrets_path.exists():
        items.extend(_parse_secrets_yaml(secrets_path, root))
    sources_dir = root / SOURCE_REGISTRY_DIR
    if sources_dir.is_dir():
        for path in sorted(sources_dir.glob("*.md")):
            items.extend(_parse_source_auth(path, root))
    refs = [build_ref(item, as_of, origin="config_observed") for item in items]
    deduped = {}
    for ref in refs:
        existing = deduped.get(ref["secret_id"])
        if existing is None:
            deduped[ref["secret_id"]] = ref
        else:
            merged_sources = sorted(set(existing.get("source_refs", [])) | set(ref.get("source_refs", [])))
            existing["source_refs"] = merged_sources
    return sorted(deduped.values(), key=lambda record: record["secret_id"])


def load_existing_refs(ref_dir):
    ref_dir = Path(ref_dir)
    if not ref_dir.exists():
        return {}
    records = {}
    for path in sorted(ref_dir.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SecretError(f"existing ref unreadable: {path.name}: {exc}")
        if not isinstance(record, dict) or not record.get("secret_id"):
            raise SecretError(f"existing ref malformed: {path.name}")
        records[record["secret_id"]] = record
    return records


def check_ref_conflicts(existing, new_refs):
    conflicts = []
    for ref in new_refs:
        current = existing.get(ref["secret_id"])
        if current is None:
            continue
        if canonical_json(stable_ref_fields(current)) != canonical_json(stable_ref_fields(ref)):
            conflicts.append(
                f"secret {ref['secret_id']} ({ref['name']}) already exists with different content (immutable)"
            )
    return conflicts


def record_ref(ref_dir, ref):
    ref_dir = Path(ref_dir)
    path = ref_dir / f"{ref['secret_id']}.json"
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SecretError(f"existing ref unreadable: {path.name}: {exc}")
        if canonical_json(stable_ref_fields(current)) != canonical_json(stable_ref_fields(ref)):
            raise SecretError(f"secret {ref['secret_id']} conflict at {path.name}")
        return "duplicate"
    ref_dir.mkdir(parents=True, exist_ok=True)
    validate(ref)
    path.write_text(json.dumps(ref, indent=2), encoding="utf-8")
    return "written"


# -------------------------------------------------------------------- rotations


def build_rotation(item, as_of, known_ids):
    if not isinstance(item, dict):
        raise SecretError("rotation feed item must be an object")
    secret_id = item.get("secret_id")
    if not isinstance(secret_id, str) or secret_id not in known_ids:
        raise SecretError(f"rotation references unknown secret {secret_id!r}")
    rotated_at = item.get("rotated_at")
    dt = parse_ts(rotated_at)
    if dt is None:
        raise SecretError(f"rotation for {secret_id} needs a valid rotated_at")
    if dt > as_of_instant(as_of):
        raise SecretError(f"rotation for {secret_id} at {rotated_at} is after as_of {as_of}")
    actor = item.get("actor")
    if not isinstance(actor, str) or not actor.strip():
        raise SecretError(f"rotation for {secret_id} needs a non-empty actor")
    payload = {
        "rotation_id": rotation_id_for(secret_id, fmt_ts(dt), actor.strip()),
        "secret_id": secret_id,
        "rotated_at": fmt_ts(dt),
        "actor": actor.strip(),
        "as_of": as_of,
    }
    return validate(stamp(payload, "apex.secret.rotation/v1"))


def load_rotations(rot_dir):
    rot_dir = Path(rot_dir)
    if not rot_dir.exists():
        return {}
    records = {}
    for path in sorted(rot_dir.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SecretError(f"existing rotation unreadable: {path.name}: {exc}")
        if not isinstance(record, dict) or not record.get("rotation_id"):
            raise SecretError(f"existing rotation malformed: {path.name}")
        records[record["rotation_id"]] = record
    return records


def record_rotation(rot_dir, rotation):
    rot_dir = Path(rot_dir)
    path = rot_dir / f"{rotation['rotation_id']}.json"
    if path.exists():
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SecretError(f"existing rotation unreadable: {path.name}: {exc}")
        comparable = {k: v for k, v in current.items() if k not in ("schema", "schema_version")}
        candidate = {k: v for k, v in rotation.items() if k not in ("schema", "schema_version")}
        if canonical_json(comparable) != canonical_json(candidate):
            raise SecretError(f"rotation {rotation['rotation_id']} conflict at {path.name}")
        return "duplicate"
    rot_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rotation, indent=2), encoding="utf-8")
    return "written"


def apply_rotations(refs, rotations, as_of):
    """Overlay the latest rotation <= as_of on each ref and recompute status."""
    latest = {}
    for rotation in rotations.values():
        dt = parse_ts(rotation.get("rotated_at"))
        if dt is None or dt > as_of_instant(as_of):
            continue
        current = latest.get(rotation["secret_id"])
        if current is None or dt > current:
            latest[rotation["secret_id"]] = dt
    out = []
    for ref in refs:
        updated = dict(ref)
        dt = latest.get(ref["secret_id"])
        if dt is not None:
            existing = parse_ts(ref.get("last_rotated")) if ref.get("last_rotated") else None
            if existing is None or dt > existing:
                updated["last_rotated"] = fmt_ts(dt)
        status, next_due = summarise_ref(updated, as_of)
        updated["status"] = status
        updated["next_rotation_due"] = next_due
        out.append(updated)
    return out


# ------------------------------------------------------------------- leak scan


def _is_as_of(record, as_of_dt):
    for key in ("as_of", "ts", "created_as_of"):
        value = record.get(key) if isinstance(record, dict) else None
        if isinstance(value, str):
            dt = parse_ts(value)
            if dt is not None and dt > as_of_dt:
                return False
    return True


def scan_string(text, field=None):
    """Return [(rule, kind, matched_value)] for one string value."""
    hits = []
    if not isinstance(text, str) or not text:
        return hits
    for name, pattern, group in SECRET_VALUE_PATTERNS:
        for match in pattern.finditer(text):
            value = match.group(group)
            if name == "assigned_secret":
                lowered = value.lower()
                if (
                    is_reference(value)
                    or "://" in value
                    or lowered in ("redacted", "null", "none", "unknown", "unavailable")
                ):
                    continue
            hits.append((name, "pattern", value))
    if _entropy_field_allowed(field) and looks_high_entropy(text):
        hits.append(("high_entropy", "entropy", text))
    return hits


def _entropy_field_allowed(field):
    if not field:
        return True
    lowered = str(field).lower()
    if lowered in ENTROPY_SKIP_FIELDS:
        return False
    return not lowered.endswith("_id")


def _walk_strings(obj):
    if isinstance(obj, dict):
        for key, item in obj.items():
            yield str(key), item
            if isinstance(item, (dict, list)):
                yield from _walk_strings(item)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                yield from _walk_strings(item)
            else:
                yield "", item


def _scan_record(rel_path, line_no, doc):
    findings = []
    seen = set()
    for key, value in _walk_strings(doc):
        if not isinstance(value, str):
            continue
        for rule, kind, matched in scan_string(value, key):
            body = {
                "rule": rule,
                "kind": kind,
                "path": rel_path,
                "line": line_no,
                "value_sha256": sha256_hex(matched),
                "value_length": len(matched),
            }
            finding_id = "leak-" + digest16(body)
            if finding_id in seen:
                continue
            seen.add(finding_id)
            finding = dict(body)
            finding["finding_id"] = finding_id
            finding["preview"] = mask_value(matched)
            finding["field"] = key or None
            findings.append(finding)
    return findings


def scan_records(apex_root, as_of):
    """Scan record files under apex root; findings carry masked previews only."""
    root = Path(apex_root)
    as_of_dt = as_of_instant(as_of)
    files = []
    for pattern in SCAN_GLOBS:
        for path in sorted(root.glob(pattern)):
            if "__pycache__" in path.parts or not path.is_file():
                continue
            files.append(path)
    unique_files = sorted(set(files))
    findings = []
    lines_scanned = 0
    files_scanned = 0
    for path in unique_files:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SecretError(f"scan target unreadable: {rel}: {exc}")
        files_scanned += 1
        if path.suffix == ".jsonl":
            for index, raw in enumerate(text.splitlines(), start=1):
                if not raw.strip():
                    continue
                try:
                    doc = json.loads(raw)
                except ValueError:
                    doc = raw
                if isinstance(doc, dict) and not _is_as_of(doc, as_of_dt):
                    continue
                lines_scanned += 1
                findings.extend(_scan_record(rel, index, doc))
        else:
            try:
                doc = json.loads(text)
            except ValueError:
                doc = text
            if isinstance(doc, dict) and not _is_as_of(doc, as_of_dt):
                continue
            lines_scanned += 1
            findings.extend(_scan_record(rel, None, doc))
    findings.sort(key=lambda item: (item["path"], item["line"] or 0, item["finding_id"]))
    return {
        "scanned": files_scanned,
        "records_scanned": lines_scanned,
        "findings": findings,
        "targets": list(SCAN_GLOBS),
    }


def assert_no_value_leak(record, where="report"):
    """Refuse to write a record whose serialized content would match a secret rule."""
    for key, value in _walk_strings(record):
        if not isinstance(value, str):
            continue
        for rule, kind, _ in scan_string(value, key):
            raise SecretError(f"{where}: a secret-shaped value survived into field {key or '<value>'} ({rule})")
    return record


# ------------------------------------------------------------ egress and checks


def load_egress_allowlist(apex_root):
    path = Path(apex_root) / EGRESS_CONFIG
    if not path.exists():
        return {
            "status": "unavailable",
            "hosts": [],
            "reason": "egress_allowlist_config_absent",
            "config_ref": EGRESS_CONFIG,
        }
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {
            "status": "fail",
            "hosts": [],
            "reason": f"egress_allowlist_unreadable: {exc}",
            "config_ref": EGRESS_CONFIG,
        }
    hosts = doc.get("hosts") if isinstance(doc, dict) else doc
    if not isinstance(hosts, list):
        hosts = []
    hosts = [str(host).strip() for host in hosts if str(host).strip()]
    if not hosts:
        return {
            "status": "fail",
            "hosts": [],
            "reason": "egress_allowlist_empty",
            "config_ref": EGRESS_CONFIG,
        }
    return {
        "status": "pass",
        "hosts": sorted(hosts),
        "reason": None,
        "config_ref": EGRESS_CONFIG,
    }


def rotation_due_entries(references, as_of):
    due = []
    as_of_dt = as_of_instant(as_of)
    for ref in references:
        if ref.get("status") != "overdue":
            continue
        next_due = parse_ts(ref.get("next_rotation_due"))
        days_overdue = None
        if next_due is not None and as_of_dt is not None:
            days_overdue = max(0, (as_of_dt - next_due).days)
        due.append(
            {
                "secret_id": ref["secret_id"],
                "name": ref["name"],
                "reference": ref["reference"],
                "next_rotation_due": ref.get("next_rotation_due"),
                "days_overdue": days_overdue,
                "alert": "secret_rotation_overdue",
            }
        )
    return due


def build_checks(refs, rotation_tracked, rotation_due, egress, leak_scan):
    checks = []

    invalid_refs = [ref["name"] for ref in refs if not is_reference(ref.get("reference"))]
    if invalid_refs:
        checks.append(
            {
                "name": "reference_only",
                "status": "fail",
                "detail": f"{len(invalid_refs)} ref(s) do not have a vault:// or env: reference shape",
            }
        )
    else:
        checks.append(
            {
                "name": "reference_only",
                "status": "pass",
                "detail": f"{len(refs)} ref(s), all reference-only (no values)",
            }
        )

    bad = []
    for ref in refs:
        bad.extend(forbidden_keys_in(ref))
    if bad:
        checks.append(
            {
                "name": "value_key_absent",
                "status": "fail",
                "detail": f"value-shaped key(s) present: {sorted(set(bad))}",
            }
        )
    else:
        checks.append(
            {
                "name": "value_key_absent",
                "status": "pass",
                "detail": "no value-shaped key in any reference record",
            }
        )

    if rotation_tracked == 0:
        checks.append(
            {
                "name": "rotation_current",
                "status": "unavailable",
                "detail": "0 ref(s) carry last_rotated + rotation_days; rotation state unknown",
            }
        )
    elif rotation_due:
        checks.append(
            {
                "name": "rotation_current",
                "status": "fail",
                "detail": f"{len(rotation_due)} ref(s) overdue for rotation",
            }
        )
    else:
        checks.append(
            {
                "name": "rotation_current",
                "status": "pass",
                "detail": f"{rotation_tracked} tracked ref(s), none overdue as of as_of",
            }
        )

    if egress["status"] == "pass":
        detail = f"{len(egress['hosts'])} allowlisted host(s)"
    elif egress["status"] == "unavailable":
        detail = "no egress allowlist config on disk; default block"
    else:
        detail = egress.get("reason") or "egress allowlist unusable"
    checks.append({"name": "egress_allowlist", "status": egress["status"], "detail": detail})

    finding_count = len(leak_scan["findings"])
    if finding_count:
        checks.append(
            {
                "name": "leak_scan_clean",
                "status": "fail",
                "detail": f"{finding_count} possible secret value(s) in {leak_scan['scanned']} scanned file(s)",
            }
        )
    else:
        checks.append(
            {
                "name": "leak_scan_clean",
                "status": "pass",
                "detail": f"0 findings across {leak_scan['scanned']} scanned file(s)",
            }
        )
    return checks


def build_spec():
    return {
        "reference_patterns": {"vault": VAULT_REF.pattern, "env": ENV_REF.pattern},
        "reference_kinds": ["vault", "env"],
        "ref_statuses": ["active", "overdue", "unverified", "revoked"],
        "forbidden_keys": sorted(FORBIDDEN_KEYS),
        "secret_id": "sec-<sha256(canonical {name, reference})[:16]>",
        "rotation_id": "rot-<sha256(canonical {secret_id, rotated_at, actor})[:16]>",
        "rotation_due_formula": "next_rotation_due = last_rotated + rotation_days; overdue when as_of > next_rotation_due",
        "scan_rules": [name for name, _, _ in SECRET_VALUE_PATTERNS] + ["high_entropy"],
        "high_entropy_rule": {
            "min_length": ENTROPY_MIN_LEN,
            "min_bits_per_char": ENTROPY_MIN_BITS,
            "requires": "lower + upper + digit, non-hex, not a reference/path",
        },
        "checks": [
            "reference_only",
            "value_key_absent",
            "rotation_current",
            "egress_allowlist",
            "leak_scan_clean",
        ],
    }


def build_report(as_of, references, rotations, egress, leak_scan, feed_refs):
    rotation_due = rotation_due_entries(references, as_of)
    rotation_tracked = sum(
        1
        for ref in references
        if ref.get("last_rotated") and isinstance(ref.get("rotation_days"), int)
    )
    checks = build_checks(references, rotation_tracked, rotation_due, egress, leak_scan)
    status = "available" if feed_refs > 0 else "unavailable"
    payload = {
        "as_of": as_of,
        "status": status,
        "inventory_status": status,
        "references": references,
        "references_observed": sum(1 for ref in references if ref.get("origin") == "config_observed"),
        "references_feed": feed_refs,
        "rotation_records": len(rotations),
        "rotation_due": rotation_due,
        "egress_allowlist": egress,
        "leak_scan": leak_scan,
        "checks": checks,
        "reason": None if status == "available" else "secret_store_unavailable",
        "spec": build_spec(),
        "limits": LIMITS,
    }
    record = validate(stamp(payload, SECRET_REPORT))
    assert_no_value_leak(record)
    return record


def write_inventory(path, references):
    path = Path(path)
    for ref in references:
        validate(ref)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(references, indent=2), encoding="utf-8")
    return path


def write_report(path, report):
    path = Path(path)
    validate(report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return path
