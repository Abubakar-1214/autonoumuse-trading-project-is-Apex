"""Model & strategy registry with lineage (10.01).

Contract: apex/10_governance/01_model_registry/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. The registry is the approved
catalogue of models, strategies and config versions, and the deployment
allowlist that says which version may run in production. Five rules never bend:

    default deny        an entry is allowlisted only when every gate passes:
                        deployment approved -> artifact hash -> training window
                        (model/strategy) -> eval ref (model/strategy) -> human
                        approval -> decision approve -> approved_at <= as_of ->
                        promotion record (model/strategy). Anything missing is
                        allowlisted false with a named reason.
    human authorizes    approval.approved_by must be a human actor; llm / agent /
                        auto / system / bot / strategy / model actors are rejected.
                        Layer 10 never signs on a human's behalf.
    immutable record    entries/<entry_id>.json is create-only; a correction or a
                        version bump is a new entry with lineage.parent_version;
                        a differing collision is refused, never overwritten.
    deterministic id    entry_id = reg-<sha256(kind|name|version|artifact_hash)[:16]>
    no gate execution   the registry writes entries and an index only. It never
                        promotes, approves, deploys or flips live mode — promotion
                        is 09.06, deploy/mode gate is 08.09.

Today on disk: 0 trained artifacts, 0 promotions, 0 strategy specs, 0 human
approvals -> 0 entries, 0 allowlisted versions, no champion: `registry_empty`.
A 09.06 retraining candidate is never turned into an entry until it is promoted
with a human approval.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path

from records import REGISTRY_ENTRY, REGISTRY_INDEX, stamp, validate

KINDS = ("model", "strategy", "config", "prompt")
DEPLOYMENT_STATUSES = ("candidate", "shadow", "approved", "active", "retired", "rolled_back")
ALLOWLIST_DEPLOYMENT_STATUSES = ("approved", "active")
ENTRY_STATUSES = ("registered", "allowlisted", "blocked")
INDEX_STATUSES = ("registry_empty", "available")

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

ALLOWLIST_ORDER = (
    "deployment_approved",
    "artifact_hash_present",
    "training_window_present",
    "eval_ref_present",
    "approval_human",
    "approval_approved",
    "approval_not_future",
    "promotion_record_present",
)

LIMITS = {
    "default_deny": "an entry is allowlisted only when every gate passes; a missing artifact hash, eval ref, human approval, promotion record or future approval -> allowlisted false with a named reason",
    "human_authorizes": "approval.approved_by must be a human actor; llm/agent/auto/system/bot/strategy/model actors are rejected — the registry never signs for a human",
    "immutable_records": "registry/entries/<entry_id>.json is create-only; a differing collision is refused and nothing is overwritten",
    "deterministic_id": "entry_id = reg-<sha256(kind|name|version|artifact_hash)[:16]>; same input -> same entry -> duplicate skip",
    "copy_not_recompute": "training window, data hash and eval refs are copied from upstream records; no number is recomputed or invented",
    "no_look_ahead": "sources and entries are sliced to as_of <= --date; approval.approved_at and training_window.end must be <= as_of; no wall clock is read",
    "empty_is_honest": "0 entries today -> status registry_empty, counts 0, champions {}, allowlist [], version_hash_coverage null",
    "no_gate_authority": "the registry records entries and an index only; promotion is 09.06, deploy/mode gate is 08.09 — it never executes or authorizes a trade",
}


class RegistryError(RuntimeError):
    """Raised when a registry record cannot be trusted or would break immutability."""


@dataclass(frozen=True)
class RegistrySpec:
    kinds: tuple = KINDS
    deployment_statuses: tuple = DEPLOYMENT_STATUSES
    allowlist_deployment_statuses: tuple = ALLOWLIST_DEPLOYMENT_STATUSES
    entry_statuses: tuple = ENTRY_STATUSES
    index_statuses: tuple = INDEX_STATUSES
    allowlist_order: tuple = ALLOWLIST_ORDER
    non_human_actors: tuple = NON_HUMAN_ACTORS
    dir_entries: str = "entries"
    file_index: str = "index.json"

    def to_dict(self):
        return {
            "kinds": list(self.kinds),
            "deployment_statuses": list(self.deployment_statuses),
            "allowlist_deployment_statuses": list(self.allowlist_deployment_statuses),
            "entry_statuses": list(self.entry_statuses),
            "index_statuses": list(self.index_statuses),
            "allowlist_order": list(self.allowlist_order),
            "non_human_actors": list(self.non_human_actors),
            "dir_entries": self.dir_entries,
            "file_index": self.file_index,
            "schemas": [REGISTRY_ENTRY, REGISTRY_INDEX],
        }


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def short_digest(value, length=16):
    text = value if isinstance(value, str) else canonical_json(value)
    return sha256_hex(text)[:length]


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def _inc(bucket, key):
    key = "<none>" if key is None else key
    bucket[key] = bucket.get(key, 0) + 1


def _require_text(item, key, *, allow_number=False):
    value = item.get(key)
    if allow_number and isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"registry feed item missing {key}")
    return value.strip()


def _text_list(value, label):
    if value is None:
        return []
    if not isinstance(value, list):
        raise RegistryError(f"{label} must be a list")
    out = []
    for item in value:
        if isinstance(item, (dict, list)):
            out.append(canonical_json(item))
        elif item is not None:
            out.append(str(item))
    return sorted(set(out))


# ------------------------------------------------------------------- artifact


def normalise_artifact(raw, *, root):
    """Normalise an artifact reference and compute its sha256 from the file."""
    if raw is None:
        return {"path": None, "hash": None, "size": None, "signed": False}, None
    if isinstance(raw, str):
        path_value, declared, signed = raw, None, False
    elif isinstance(raw, dict):
        path_value = raw.get("path")
        declared = raw.get("hash")
        signed = bool(raw.get("signed"))
    else:
        raise RegistryError("artifact must be a path string or an object with path/hash/signed")
    if not path_value or not isinstance(path_value, str):
        return {"path": None, "hash": None, "size": None, "signed": signed}, declared
    root = Path(root)
    target = Path(path_value)
    if not target.is_absolute():
        target = root / target
    if target.exists() and target.is_file():
        return {
            "path": path_value,
            "hash": file_digest(target),
            "size": target.stat().st_size,
            "signed": signed,
        }, declared
    return {"path": path_value, "hash": None, "size": None, "signed": signed}, declared


def normalise_training_window(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise RegistryError("training_window must be an object or null")
    return {
        "start": parse_day_str(raw.get("start")) or raw.get("start"),
        "end": parse_day_str(raw.get("end")) or raw.get("end"),
        "data_hash": raw.get("data_hash"),
        "rows": raw.get("rows"),
    }


# ------------------------------------------------------------------- identity


def make_entry_id(kind, name, version, artifact_hash):
    key = "|".join(str(part if part is not None else "") for part in (kind, name, version, artifact_hash))
    return "reg-" + short_digest(key)


# --------------------------------------------------------------- source load


def _read_json_file(path, label):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegistryError(f"{label} unreadable: {Path(path).name} ({exc})") from exc


def _load_dated_dir(folder, day_str, *, label, id_key, date_keys=("created_as_of", "as_of"), skip=("index.json",)):
    folder = Path(folder)
    records = {}
    if not folder.exists():
        return records
    for path in sorted(folder.glob("*.json")):
        if path.name in skip:
            continue
        record = _read_json_file(path, label)
        if not isinstance(record, dict):
            raise RegistryError(f"{label} record is not an object: {path.name}")
        stamp_day = None
        for key in date_keys:
            stamp_day = parse_day_str(record.get(key))
            if stamp_day:
                break
        if stamp_day and stamp_day > day_str:
            continue
        ident = record.get(id_key) or path.stem
        records[str(ident)] = record
    return records


def load_sources(root, day):
    """Load upstream sources sliced to as_of <= day. Unreadable -> RegistryError."""
    root = Path(root)
    day_str = parse_day_str(day)
    if day_str is None:
        raise RegistryError(f"invalid --date {day!r}")
    state = {
        "as_of": day_str,
        "candidates": {},
        "promotions": {},
        "library_index": None,
        "library": {},
        "experiments": {},
        "evals": {},
        "audit": {"events": 0, "by_type": {}, "latest_seq": None},
        "queue": None,
    }

    state["candidates"] = _load_dated_dir(
        root / "09_learning_eval" / "06_retraining_queue" / "candidates",
        day_str,
        label="retraining candidate",
        id_key="candidate_id",
    )
    state["promotions"] = _load_dated_dir(
        root / "09_learning_eval" / "06_retraining_queue" / "promotions",
        day_str,
        label="retraining promotion",
        id_key="promotion_id",
    )
    state["experiments"] = _load_dated_dir(
        root / "09_learning_eval" / "01_experiment_registry" / "experiments",
        day_str,
        label="experiment record",
        id_key="experiment_id",
        date_keys=("created_as_of",),
        skip=("index.json",),
    )
    state["evals"] = _load_dated_dir(
        root / "09_learning_eval" / "02_evaluation_harness" / "evals",
        day_str,
        label="eval run",
        id_key="run_id",
        date_keys=("as_of",),
    )

    library_dir = root / "07_strategy" / "04_strategy_library" / "library"
    index_path = library_dir / "index.json"
    if index_path.exists():
        index = _read_json_file(index_path, "strategy library index")
        if not isinstance(index, dict):
            raise RegistryError("strategy library index is not an object")
        index_day = parse_day_str(index.get("as_of"))
        if not index_day or index_day <= day_str:
            state["library_index"] = index
            for row in index.get("strategies") or []:
                if not isinstance(row, dict):
                    continue
                sid = row.get("id")
                if not sid:
                    continue
                spec_path = library_dir / f"{sid}.json"
                if spec_path.exists():
                    spec = _read_json_file(spec_path, "strategy spec")
                    if isinstance(spec, dict):
                        state["library"][str(sid)] = spec

    queue_dir = root / "09_learning_eval" / "06_retraining_queue" / "queue"
    if queue_dir.exists():
        dated = sorted(path for path in queue_dir.glob("*.json") if path.stem <= day_str)
        if dated:
            queue = _read_json_file(dated[-1], "retraining queue")
            if not isinstance(queue, dict):
                raise RegistryError(f"retraining queue is not an object: {dated[-1].name}")
            state["queue"] = queue

    audit_dir = root / "08_risk_execution" / "10_audit" / "audit"
    if audit_dir.exists():
        by_type = {}
        events = 0
        latest_seq = None
        for path in sorted(audit_dir.glob("*.jsonl")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError as exc:
                raise RegistryError(f"audit ledger unreadable: {path.name} ({exc})") from exc
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError as exc:
                    raise RegistryError(f"audit ledger line unreadable: {path.name} ({exc})") from exc
                if not isinstance(event, dict):
                    raise RegistryError(f"audit ledger event is not an object: {path.name}")
                event_day = parse_day_str(event.get("ts"))
                if event_day and event_day > day_str:
                    continue
                events += 1
                _inc(by_type, event.get("type"))
                seq = event.get("seq")
                if isinstance(seq, int) and (latest_seq is None or seq > latest_seq):
                    latest_seq = seq
        state["audit"] = {"events": events, "by_type": by_type, "latest_seq": latest_seq}

    return state


# ------------------------------------------------------------ allowlist check


def allowlist_check(entry, *, promotions=None, as_of=None):
    """Fail-closed allowlist gates in fixed order. First failure names the reason."""
    promotions = promotions if isinstance(promotions, dict) else {}
    as_of_day = parse_day(as_of) or parse_day(entry.get("created_as_of"))
    deployment = entry.get("deployment") if isinstance(entry.get("deployment"), dict) else {}
    artifact = entry.get("artifact") if isinstance(entry.get("artifact"), dict) else {}
    lineage = entry.get("lineage") if isinstance(entry.get("lineage"), dict) else {}
    approval = entry.get("approval") if isinstance(entry.get("approval"), dict) else None
    kind = entry.get("kind")
    needs_evidence = kind in ("model", "strategy")

    window = entry.get("training_window") if isinstance(entry.get("training_window"), dict) else None
    if needs_evidence:
        window_end = parse_day(window.get("end")) if window else None
        window_ok = bool(window and window.get("data_hash")) and window_end is not None and as_of_day is not None and window_end <= as_of_day
    else:
        window_ok = True

    eval_refs = lineage.get("eval_refs") if isinstance(lineage.get("eval_refs"), list) else []
    eval_ok = bool(eval_refs) if needs_evidence else True

    approved_by = approval.get("approved_by") if approval else None
    approved_at = parse_day(approval.get("approved_at")) if approval else None

    promotion_id = lineage.get("promotion_id")
    promotion_ok = (bool(promotion_id) and str(promotion_id) in promotions) if needs_evidence else True

    checks = [
        {"name": "deployment_approved", "passed": deployment.get("status") in ALLOWLIST_DEPLOYMENT_STATUSES},
        {"name": "artifact_hash_present", "passed": bool(artifact.get("hash"))},
        {"name": "training_window_present", "passed": bool(window_ok)},
        {"name": "eval_ref_present", "passed": bool(eval_ok)},
        {"name": "approval_human", "passed": is_human_actor(approved_by)},
        {"name": "approval_approved", "passed": bool(approval) and approval.get("decision") == "approve"},
        {
            "name": "approval_not_future",
            "passed": approved_at is not None and as_of_day is not None and approved_at <= as_of_day,
        },
        {"name": "promotion_record_present", "passed": bool(promotion_ok)},
    ]
    failed = [row["name"] for row in checks if not row["passed"]]
    return {
        "allowlisted": not failed,
        "checks": checks,
        "failed": failed,
        "reason": failed[0] if failed else None,
    }


# --------------------------------------------------------------- entry builder


def build_entry(item, *, root, state=None, as_of=None):
    """Explicit `--registry` feed item -> immutable entry record (fail-closed)."""
    if not isinstance(item, dict):
        raise RegistryError("registry feed item is not an object")
    state = state if isinstance(state, dict) else {}
    kind = item.get("kind")
    if kind not in KINDS:
        raise RegistryError(f"unknown kind {kind!r}; allowed {KINDS}")
    name = _require_text(item, "name")
    version = _require_text(item, "version", allow_number=True)
    owner = _require_text(item, "owner")
    purpose = _require_text(item, "purpose")

    created = parse_day(item.get("created_as_of"))
    if created is None:
        raise RegistryError("registry feed item missing created_as_of")
    limit_day = parse_day(as_of)
    if limit_day is not None and created > limit_day:
        raise RegistryError(f"entry created_as_of {created.isoformat()} is after as_of {limit_day.isoformat()}")

    artifact, declared_hash = normalise_artifact(item.get("artifact"), root=root)

    lineage_in = item.get("lineage") if isinstance(item.get("lineage"), dict) else {}
    lineage = {
        "parent_version": lineage_in.get("parent_version") or item.get("parent_version"),
        "derived_from": lineage_in.get("derived_from") or item.get("derived_from"),
        "candidate_id": lineage_in.get("candidate_id") or item.get("candidate_id"),
        "promotion_id": lineage_in.get("promotion_id") or item.get("promotion_id"),
        "experiment_refs": _text_list(lineage_in.get("experiment_refs", item.get("experiment_refs")), "experiment_refs"),
        "eval_refs": _text_list(lineage_in.get("eval_refs", item.get("eval_refs")), "eval_refs"),
    }
    candidate = state.get("candidates", {}).get(lineage["candidate_id"]) if lineage["candidate_id"] else None
    training_window = normalise_training_window(item.get("training_window"))
    if training_window is None and isinstance(candidate, dict):
        training_window = normalise_training_window(candidate.get("training_window"))

    deployment_in = item.get("deployment") if isinstance(item.get("deployment"), dict) else {}
    deployment_status = deployment_in.get("status") or "candidate"
    if deployment_status not in DEPLOYMENT_STATUSES:
        raise RegistryError(f"unknown deployment status {deployment_status!r}; allowed {DEPLOYMENT_STATUSES}")

    approval_in = item.get("approval")
    approval = None
    if approval_in is not None:
        if not isinstance(approval_in, dict):
            raise RegistryError("approval must be an object or null")
        approval = {
            "approved_by": approval_in.get("approved_by"),
            "approved_at": approval_in.get("approved_at"),
            "decision": approval_in.get("decision"),
        }

    dependencies = item.get("dependencies")
    if dependencies is None:
        dependencies = []
    if not isinstance(dependencies, list):
        raise RegistryError("dependencies must be a list")

    entry_id = make_entry_id(kind, name, version, artifact["hash"])

    hard_block = None
    if artifact["hash"] is None:
        hard_block = "artifact_missing"
    elif declared_hash and declared_hash != artifact["hash"]:
        hard_block = "artifact_hash_mismatch"
    else:
        window_end = parse_day(training_window.get("end")) if training_window else None
        if window_end is not None and window_end > (limit_day or created):
            hard_block = "training_window_future"

    payload = {
        "entry_id": entry_id,
        "kind": kind,
        "name": name,
        "version": version,
        "owner": owner,
        "purpose": purpose,
        "artifact": artifact,
        "training_window": training_window,
        "lineage": lineage,
        "deployment": {
            "status": deployment_status,
            "allowlisted": False,
            "activated_at": deployment_in.get("activated_at"),
            "rollback_ref": deployment_in.get("rollback_ref"),
        },
        "risk_rating": item.get("risk_rating"),
        "dependencies": dependencies,
        "approval": approval,
        "instrument": item.get("instrument"),
        "strategy_id": item.get("strategy_id"),
        "created_as_of": created.isoformat(),
        "status": "blocked",
        "reason": None,
    }

    result = allowlist_check(payload, promotions=state.get("promotions") or {}, as_of=created.isoformat())
    allowlisted = bool(result["allowlisted"]) and hard_block is None
    if hard_block:
        entry_status = "blocked"
        reason = hard_block
    elif allowlisted:
        entry_status = "allowlisted"
        reason = None
    else:
        entry_status = "registered"
        reason = result["reason"]
    payload["deployment"]["allowlisted"] = allowlisted
    payload["status"] = entry_status
    payload["reason"] = reason
    return validate(stamp(payload, REGISTRY_ENTRY))


# -------------------------------------------------------------- immutable I/O


def _read_json_raw(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_entries(entries_dir):
    entries_dir = Path(entries_dir)
    if not entries_dir.exists():
        return []
    records = []
    for path in sorted(entries_dir.glob("*.json")):
        record = _read_json_raw(path)
        if not isinstance(record, dict):
            raise RegistryError(f"registry entry unreadable: {path.name}")
        if record.get("schema") != REGISTRY_ENTRY:
            raise RegistryError(f"registry entry {path.name} has schema {record.get('schema')!r}, expected {REGISTRY_ENTRY!r}")
        if record.get("entry_id") != path.stem:
            raise RegistryError(f"registry entry {path.name} entry_id mismatch ({record.get('entry_id')!r})")
        try:
            validate(record)
        except ValueError as exc:
            raise RegistryError(f"registry entry {path.name}: {exc}") from exc
        records.append(record)
    return records


def entry_path(entries_dir, entry_id_value):
    return Path(entries_dir) / f"{entry_id_value}.json"


def write_immutable(path, record):
    """Create-only write. Returns 'written' or 'duplicate'; conflict raises RegistryError."""
    path = Path(path)
    validate(record)
    if path.exists():
        existing = _read_json_raw(path)
        if existing is None:
            raise RegistryError(f"existing registry entry unreadable: {path.name}")
        if existing == record:
            return "duplicate"
        raise RegistryError(
            f"immutable registry entry {path.name} already exists with different content — nothing overwritten"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, indent=2, ensure_ascii=False)
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(data)
    except FileExistsError:
        return write_immutable(path, record)
    return "written"


def record_entry(entries_dir, record):
    return write_immutable(entry_path(entries_dir, record["entry_id"]), record)


def check_conflicts(entries_dir, records):
    problems = []
    for record in records:
        path = entry_path(entries_dir, record["entry_id"])
        if path.exists():
            existing = _read_json_raw(path)
            if existing is None:
                problems.append(f"{path.name}: existing entry unreadable")
            elif existing != record:
                problems.append(f"{path.name}: immutable entry exists with different content")
    return problems


# ------------------------------------------------------ champion / rollback


def _visible(entry, as_of):
    as_of_day = parse_day(as_of)
    if as_of_day is None:
        return True
    created = parse_day(entry.get("created_as_of"))
    return created is not None and created <= as_of_day


def resolve_champion(entries, instrument=None, strategy_id=None, *, promotions=None, as_of=None):
    """Active allowlisted version for an instrument / strategy, or None (default deny)."""
    best = None
    best_key = None
    for entry in entries:
        if not _visible(entry, as_of):
            continue
        if instrument is not None and entry.get("instrument") != instrument:
            continue
        if strategy_id is not None and entry.get("strategy_id") != strategy_id:
            continue
        if (entry.get("deployment") or {}).get("status") != "active":
            continue
        if not allowlist_check(entry, promotions=promotions, as_of=as_of)["allowlisted"]:
            continue
        sort_key = (
            str((entry.get("deployment") or {}).get("activated_at") or entry.get("created_as_of") or ""),
            str(entry.get("entry_id")),
        )
        if best_key is None or sort_key > best_key:
            best_key = sort_key
            best = entry
    return best


def build_champions(entries, *, promotions=None, as_of=None):
    """Per instrument / strategy champion row from active allowlisted entries."""
    buckets = {}
    for entry in entries:
        if not _visible(entry, as_of):
            continue
        if (entry.get("deployment") or {}).get("status") != "active":
            continue
        if not allowlist_check(entry, promotions=promotions, as_of=as_of)["allowlisted"]:
            continue
        keys = []
        if entry.get("instrument"):
            keys.append(str(entry["instrument"]))
        if entry.get("strategy_id"):
            keys.append(str(entry["strategy_id"]))
        deployment = entry.get("deployment") or {}
        sort_key = (str(deployment.get("activated_at") or entry.get("created_as_of") or ""), str(entry.get("entry_id")))
        for key in keys:
            current = buckets.get(key)
            if current is None or sort_key > current[0]:
                buckets[key] = (
                    sort_key,
                    {
                        "entry_id": entry.get("entry_id"),
                        "kind": entry.get("kind"),
                        "name": entry.get("name"),
                        "version": entry.get("version"),
                        "activated_at": deployment.get("activated_at"),
                        "rollback_ref": deployment.get("rollback_ref"),
                    },
                )
    return {key: buckets[key][1] for key in sorted(buckets)}


def resolve_rollback(entry, entries):
    """The older version a rollback_ref points to, or None when unresolved."""
    ref = (entry.get("deployment") or {}).get("rollback_ref")
    if not ref:
        return None
    for candidate in entries:
        if candidate.get("entry_id") == ref:
            return candidate
    for candidate in entries:
        if f"{candidate.get('name')}@{candidate.get('version')}" == ref:
            return candidate
    return None


# ------------------------------------------------------------------- index


def build_index(entries_dir, as_of, *, promotions=None):
    as_of_day = parse_day(as_of)
    if as_of_day is None:
        raise RegistryError(f"invalid as_of {as_of!r}")
    as_of_str = as_of_day.isoformat()
    entries_all = load_entries(entries_dir)
    visible = [entry for entry in entries_all if _visible(entry, as_of_str)]
    visible.sort(key=lambda entry: str(entry.get("entry_id")))

    counts = {"models": 0, "strategies": 0, "configs": 0, "allowlisted": 0}
    with_hash = 0
    with_window = 0
    with_eval = 0
    allowlist = []
    rows = []
    for entry in visible:
        result = allowlist_check(entry, promotions=promotions, as_of=as_of_str)
        allowlisted = bool(result["allowlisted"])
        kind = entry.get("kind")
        if kind == "model":
            counts["models"] += 1
        elif kind == "strategy":
            counts["strategies"] += 1
        elif kind == "config":
            counts["configs"] += 1
        if allowlisted:
            counts["allowlisted"] += 1
            allowlist.append(
                {
                    "entry_id": entry.get("entry_id"),
                    "kind": kind,
                    "name": entry.get("name"),
                    "version": entry.get("version"),
                }
            )
        artifact = entry.get("artifact") if isinstance(entry.get("artifact"), dict) else {}
        if artifact.get("hash"):
            with_hash += 1
        window = entry.get("training_window") if isinstance(entry.get("training_window"), dict) else None
        if window and window.get("data_hash"):
            with_window += 1
        lineage = entry.get("lineage") if isinstance(entry.get("lineage"), dict) else {}
        if isinstance(lineage.get("eval_refs"), list) and lineage.get("eval_refs"):
            with_eval += 1
        deployment = entry.get("deployment") if isinstance(entry.get("deployment"), dict) else {}
        row_reason = entry.get("reason") if entry.get("status") == "blocked" else result["reason"]
        rows.append(
            {
                "entry_id": entry.get("entry_id"),
                "kind": kind,
                "name": entry.get("name"),
                "version": entry.get("version"),
                "owner": entry.get("owner"),
                "deployment_status": deployment.get("status"),
                "allowlisted": allowlisted,
                "status": entry.get("status"),
                "reason": row_reason,
                "artifact_hash": artifact.get("hash"),
                "created_as_of": entry.get("created_as_of"),
            }
        )

    total = len(visible)
    traceability = {
        "total": total,
        "with_hash": with_hash,
        "with_training_window": with_window,
        "with_eval_ref": with_eval,
        "version_hash_coverage": round(with_hash / total, 4) if total else None,
    }
    status = "available" if total else "registry_empty"
    if not total:
        reason = "registry_empty"
    elif allowlist:
        reason = "allowlist_available"
    else:
        reason = "allowlist_empty"
    index = {
        "as_of": as_of_str,
        "status": status,
        "counts": counts,
        "champions": build_champions(visible, promotions=promotions, as_of=as_of_str),
        "allowlist": allowlist,
        "traceability": traceability,
        "entries": rows,
        "reason": reason,
        "spec": RegistrySpec().to_dict(),
        "limits": LIMITS,
    }
    return validate(stamp(index, REGISTRY_INDEX))


def write_index(registry_dir, index_record):
    """Write the day report at registry/index.json (the report is regenerated each run)."""
    path = Path(registry_dir) / "index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    validate(index_record)
    path.write_text(json.dumps(index_record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
