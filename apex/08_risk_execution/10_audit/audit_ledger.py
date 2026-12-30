"""Audit ledger — append-only, hash-chained record of every Layer 08 event.

Contract: apex/08_risk_execution/10_audit/CONTEXT.md

Pure Python, zero LLM. The ledger records; it never decides, approves or routes
anything. Four rules never bend:

    append-only     an existing line is never edited or deleted; a correction is
                    a new event
    hash chain      hash = sha256(prev_hash + canonical_json(line without hash));
                    the first line's prev_hash is "genesis"
    seq continuity  seq is 1, 2, 3, ... across the whole ledger (month files
                    included); a gap is a verification failure
    fail-closed     append refuses to extend a ledger that does not verify, and
                    raises AuditError — the caller must not send the order

Actor kinds are restricted to human:<id>, service:<component> and broker:<venue>.
An LLM / model / strategy actor is rejected: Layer 08 has no LLM.

Today no order, fill or position exists. The real event sources on disk are
07.10 decision intents (no_trade, intents []), 08.08 kill switch state and
08.09 mode state; the latter is recorded once as a baseline mode_change.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from records import AUDIT_EVENT, SCHEMAS, stamp, validate

UTC = timezone.utc

GENESIS = "genesis"

EVENT_TYPES = (
    "intent_seen",
    "pretrade_verdict",
    "order_planned",
    "confirmation_recorded",
    "confirmation_rejected",
    "send_attempt",
    "broker_response",
    "fill_recorded",
    "lifecycle_transition",
    "reconciliation",
    "kill_switch_armed",
    "kill_switch_disarmed",
    "kill_switch_disarm_rejected",
    "kill_switch_request_rejected",
    "mode_change",
    "order_cancelled",
    "error",
)

ACTOR_PREFIXES = ("human:", "service:", "broker:")
ACTOR_KINDS = ("human", "service", "broker")

MODES = ("paper", "micro_live", "live")

REQUIRED_KEYS = (
    "event_id",
    "ts",
    "seq",
    "type",
    "order_id",
    "trade_id",
    "actor",
    "mode",
    "payload",
    "prev_hash",
    "hash",
    "schema_version",
)

MONTH_FILE = re.compile(r"^(\d{4}-\d{2})\.jsonl$")

LIMITS = {
    "append_only": "existing lines are never modified or deleted; a correction is a new event",
    "hash_chain": "hash = sha256(prev_hash + canonical_json(line without hash)); first line prev_hash = genesis",
    "cross_file_chain": "a new month file's first line prev_hash = the previous file's last hash; seq continues across files",
    "seq_continuity": "seq is 1, 2, 3, ... across the whole ledger; a gap or reorder is a verification failure",
    "verify_before_append": "append refuses to extend a ledger that does not verify (tamper, gap, unreadable line)",
    "fail_closed_write": "append raises AuditError on any failure; an order path must not send when the ledger write fails",
    "actor_kinds": "human:<id> / service:<component> / broker:<venue> only — an LLM/model/strategy actor is rejected",
    "no_secrets": "payload carries ids, statuses and digests only; credentials never enter the ledger",
    "event_id_deterministic": "event_id is caller-supplied or deterministic per (order_id, type, seq); a duplicate event_id is skipped",
    "ledger_does_not_decide": "the ledger only records; it never approves, rejects, blocks or routes anything by itself",
    "head_anchor": "tail truncation of the newest file is only detectable against an expected head (seq + hash) given to the verifier",
    "ingest_is_idempotent": "re-reading the same source record produces the same event_id and is skipped",
    "time_from_source": "event ts comes from the source record; event month is ts[:7] — no wall clock is read",
}


class AuditError(RuntimeError):
    """Raised when a ledger append or read cannot be trusted — callers fail closed."""


@dataclass(frozen=True)
class AuditSpec:
    hash_algorithm: str = "sha256"
    genesis: str = GENESIS
    event_types: tuple = EVENT_TYPES
    actor_prefixes: tuple = ACTOR_PREFIXES
    actor_kinds: tuple = ACTOR_KINDS
    modes: tuple = MODES
    dir_path: str = "audit"
    file_pattern: str = "<yyyy-mm>.jsonl"

    def to_dict(self):
        return {
            "hash_algorithm": self.hash_algorithm,
            "genesis": self.genesis,
            "event_types": list(self.event_types),
            "actor_prefixes": list(self.actor_prefixes),
            "actor_kinds": list(self.actor_kinds),
            "modes": list(self.modes),
            "dir_path": self.dir_path,
            "file_pattern": self.file_pattern,
            "schema": AUDIT_EVENT,
            "line_shape": [
                "event_id",
                "ts",
                "seq",
                "type",
                "order_id",
                "trade_id",
                "actor",
                "mode",
                "payload",
                "prev_hash",
                "hash",
                "schema",
                "schema_version",
            ],
        }


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest16(payload):
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:16]


def event_hash(prev_hash, line_without_hash):
    """sha256(prev_hash + canonical_json(line without hash))."""
    blob = str(prev_hash) + canonical_json(line_without_hash)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def actor_kind(actor):
    """human / service / broker for a valid actor tag, else None (LLM actors fail)."""
    if not isinstance(actor, str):
        return None
    text = actor.strip()
    for prefix in ACTOR_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix) and text[len(prefix):].strip():
            return prefix[:-1]
    return None


def _parse_ts(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text[:10])
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _iso(parsed):
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(value, end_of_day=False):
    parsed = _parse_ts(value)
    if parsed is None:
        return None
    if end_of_day and "T" not in str(value) and " " not in str(value).strip():
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return _iso(parsed)


def ledger_files(audit_dir):
    """Monthly ledger files in chronological order (names are YYYY-MM.jsonl)."""
    folder = Path(audit_dir)
    if not folder.exists():
        return []
    files = []
    for path in folder.iterdir():
        if path.is_file() and MONTH_FILE.match(path.name):
            files.append(path)
    return sorted(files, key=lambda p: p.name)


def _lines(path):
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AuditError(f"ledger file unreadable: {path} ({exc})") from exc
    return text.splitlines()


def read_events(audit_dir):
    """All parsed ledger lines in order. Unreadable / non-JSON line -> AuditError."""
    events = []
    for path in ledger_files(audit_dir):
        for number, raw in enumerate(_lines(path), start=1):
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except ValueError as exc:
                raise AuditError(f"{path.name} line {number}: unreadable ({exc})") from exc
            events.append(record)
    return events


def ledger_tail(audit_dir):
    """(seq, hash, month) of the newest ledger line; empty ledger -> (0, genesis, None)."""
    files = ledger_files(audit_dir)
    for path in reversed(files):
        lines = [line for line in _lines(path) if line.strip()]
        if not lines:
            continue
        try:
            record = json.loads(lines[-1])
        except ValueError as exc:
            raise AuditError(f"{path.name}: last line unreadable ({exc})") from exc
        if not isinstance(record, dict) or "seq" not in record or "hash" not in record:
            raise AuditError(f"{path.name}: last line has no seq/hash")
        return int(record["seq"]), str(record["hash"]), path.name[:7]
    return 0, GENESIS, None


# ----------------------------------------------------------------- verification


def verify_ledger(audit_dir, expected_head=None, spec=None):
    """Verify hash chain + seq continuity + JSON + schema across every ledger file.

    expected_head  optional {"seq": int, "hash": str} (or (seq, hash)) — detects
                   truncation of the newest file against an external anchor.
    Returns a report; report["ok"] is False when any problem was found.
    """
    spec = spec or AuditSpec()
    folder = Path(audit_dir)
    files = ledger_files(folder)
    problems = []
    types = {}
    kinds = {}
    event_ids = []
    last_mode = None
    prev = GENESIS
    expected_seq = 0
    first_seq = None
    count = 0

    for path in files:
        try:
            lines = _lines(path)
        except AuditError as exc:
            problems.append({"file": path.name, "line": None, "code": "file_unreadable", "detail": str(exc)})
            prev = None
            continue
        for number, raw in enumerate(lines, start=1):
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except ValueError as exc:
                problems.append(
                    {"file": path.name, "line": number, "code": "json_error", "detail": str(exc)}
                )
                prev = None
                continue
            if not isinstance(record, dict):
                problems.append(
                    {"file": path.name, "line": number, "code": "not_object", "detail": "line is not a JSON object"}
                )
                prev = None
                continue
            missing = [key for key in REQUIRED_KEYS if key not in record]
            if missing:
                problems.append(
                    {"file": path.name, "line": number, "code": "missing_keys", "detail": f"missing {missing}"}
                )
                prev = None
                continue

            if prev is not None and record.get("prev_hash") != prev:
                problems.append(
                    {
                        "file": path.name,
                        "line": number,
                        "code": "prev_hash_mismatch",
                        "detail": f"prev_hash {record.get('prev_hash')!r} != previous hash {prev!r}",
                    }
                )

            body = {key: value for key, value in record.items() if key != "hash"}
            if record.get("hash") != event_hash(record.get("prev_hash"), body):
                problems.append(
                    {"file": path.name, "line": number, "code": "hash_mismatch", "detail": "line content does not match its hash"}
                )

            if record.get("seq") != expected_seq + 1:
                problems.append(
                    {
                        "file": path.name,
                        "line": number,
                        "code": "seq_gap",
                        "detail": f"seq {record.get('seq')!r} != expected {expected_seq + 1}",
                    }
                )
            if isinstance(record.get("seq"), int):
                expected_seq = record["seq"]
            if first_seq is None:
                first_seq = record.get("seq")

            kind = actor_kind(record.get("actor"))
            if record.get("type") not in spec.event_types:
                problems.append(
                    {"file": path.name, "line": number, "code": "unknown_type", "detail": f"type {record.get('type')!r}"}
                )
            if kind is None:
                problems.append(
                    {"file": path.name, "line": number, "code": "bad_actor", "detail": f"actor {record.get('actor')!r} is not human:/service:/broker:"}
                )
            else:
                kinds[kind] = kinds.get(kind, 0) + 1
            if record.get("mode") not in spec.modes:
                problems.append(
                    {"file": path.name, "line": number, "code": "bad_mode", "detail": f"mode {record.get('mode')!r}"}
                )

            try:
                validate(record)
            except ValueError as exc:
                problems.append(
                    {"file": path.name, "line": number, "code": "schema_invalid", "detail": str(exc)}
                )

            if record.get("type") == "mode_change":
                payload = record.get("payload") if isinstance(record.get("payload"), dict) else {}
                if payload.get("to") in spec.modes:
                    last_mode = payload["to"]

            types[record.get("type")] = types.get(record.get("type"), 0) + 1
            if record.get("event_id") not in event_ids:
                event_ids.append(record.get("event_id"))
            count += 1
            prev = record["hash"] if isinstance(record.get("hash"), str) else None

    head_hash = prev if count else GENESIS
    last_seq = expected_seq

    if expected_head is not None:
        if isinstance(expected_head, dict):
            want_seq, want_hash = expected_head.get("seq"), expected_head.get("hash")
        else:
            want_seq, want_hash = expected_head
        if len(files) and ((last_seq != want_seq) or (head_hash != want_hash)):
            problems.append(
                {
                    "file": files[-1].name,
                    "line": None,
                    "code": "head_mismatch",
                    "detail": f"ledger head seq={last_seq} hash={head_hash} != expected seq={want_seq} hash={want_hash}",
                }
            )
        elif not len(files) and want_seq not in (None, 0):
            problems.append(
                {
                    "file": None,
                    "line": None,
                    "code": "head_mismatch",
                    "detail": f"ledger is empty but expected seq={want_seq}",
                }
            )

    return {
        "ok": not problems,
        "files": [path.name for path in files],
        "events": count,
        "first_seq": first_seq,
        "last_seq": last_seq,
        "head_hash": head_hash,
        "types": dict(sorted(types.items())),
        "actor_kinds": dict(sorted(kinds.items())),
        "event_ids": event_ids,
        "last_mode": last_mode,
        "problems": problems,
        "spec": {
            "hash_algorithm": spec.hash_algorithm,
            "genesis": spec.genesis,
            "file_pattern": spec.file_pattern,
        },
    }


# ---------------------------------------------------------------- append path


def _normalise_candidate(raw, spec):
    if not isinstance(raw, dict):
        raise AuditError("event must be a JSON object")
    kind = raw.get("type")
    if kind not in spec.event_types:
        raise AuditError(f"unknown event type {kind!r}")
    actor = raw.get("actor")
    if actor_kind(actor) is None:
        raise AuditError(f"actor {actor!r} is not human:<id> / service:<component> / broker:<venue>")
    ts = _ts(raw.get("ts"))
    if ts is None:
        raise AuditError(f"event ts {raw.get('ts')!r} is not a valid ISO timestamp")
    payload = raw.get("payload")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise AuditError("event payload must be a JSON object")
    mode = raw.get("mode") or "paper"
    if mode not in spec.modes:
        raise AuditError(f"mode {mode!r} is not one of {spec.modes}")
    order_id = raw.get("order_id")
    trade_id = raw.get("trade_id")
    for name, value in (("order_id", order_id), ("trade_id", trade_id)):
        if value is not None and not isinstance(value, str):
            raise AuditError(f"{name} must be a string or null")
    event_id = raw.get("event_id")
    if event_id is not None and (not isinstance(event_id, str) or not event_id.strip()):
        raise AuditError("event_id must be a non-empty string when supplied")
    return {
        "type": kind,
        "ts": ts,
        "actor": str(actor).strip(),
        "mode": mode,
        "payload": payload,
        "order_id": order_id,
        "trade_id": trade_id,
        "event_id": event_id.strip() if event_id else None,
    }


def _build_line(candidate, seq, prev_hash):
    event_id = candidate["event_id"] or (
        "evt-" + hashlib.sha256(f"{candidate['order_id'] or '-'}|{candidate['type']}|{seq}".encode("utf-8")).hexdigest()[:16]
    )
    body = {
        "event_id": event_id,
        "ts": candidate["ts"],
        "seq": seq,
        "type": candidate["type"],
        "order_id": candidate["order_id"],
        "trade_id": candidate["trade_id"],
        "actor": candidate["actor"],
        "mode": candidate["mode"],
        "payload": candidate["payload"],
        "prev_hash": prev_hash,
    }
    record = stamp(body, AUDIT_EVENT)
    record["hash"] = event_hash(prev_hash, record)
    validate(record)
    return record


def append_events(audit_dir, events, spec=None):
    """Append events (in the given order) to the monthly ledger. Returns written lines.

    Verifies the whole ledger first; a broken chain, an invalid event or an I/O
    failure raises AuditError and nothing is written (fail-closed).
    An event whose event_id already exists in the ledger is skipped.
    """
    spec = spec or AuditSpec()
    folder = Path(audit_dir)
    candidates = [_normalise_candidate(raw, spec) for raw in events]
    if not candidates:
        return []

    report = verify_ledger(folder, spec=spec)
    if not report["ok"]:
        first = report["problems"][0]
        raise AuditError(f"ledger verification failed ({first['code']} at {first['file']} line {first['line']}): {first['detail']}")
    existing_ids = set(report["event_ids"])
    seq = report["last_seq"]
    prev_hash = report["head_hash"]
    last_month = report["files"][-1][:7] if report["files"] else None

    written = []
    handles = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for candidate in candidates:
            event_id = candidate["event_id"]
            month = candidate["ts"][:7]
            if last_month is not None and month < last_month:
                raise AuditError(f"refusing to append {month} event after ledger month {last_month}")
            if event_id is None:
                probe_id = "evt-" + hashlib.sha256(
                    f"{candidate['order_id'] or '-'}|{candidate['type']}|{seq + 1}".encode("utf-8")
                ).hexdigest()[:16]
                if probe_id in existing_ids:
                    continue
                candidate = dict(candidate, event_id=probe_id)
            elif event_id in existing_ids:
                continue
            next_seq = seq + 1
            record = _build_line(candidate, next_seq, prev_hash)
            path = folder / f"{month}.jsonl"
            handle = handles.get(path)
            if handle is None:
                handle = path.open("a", encoding="utf-8")
                handles[path] = handle
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            existing_ids.add(record["event_id"])
            seq = next_seq
            prev_hash = record["hash"]
            last_month = month
            written.append(record)
    except OSError as exc:
        raise AuditError(f"ledger write failed: {exc}") from exc
    finally:
        for handle in handles.values():
            try:
                handle.close()
            except OSError:
                pass
    return written


def append_event(
    audit_dir,
    *,
    type,
    ts,
    actor,
    payload=None,
    order_id=None,
    trade_id=None,
    mode="paper",
    event_id=None,
    spec=None,
):
    """Append one event. Returns the written line, or None if event_id already existed."""
    written = append_events(
        audit_dir,
        [
            {
                "type": type,
                "ts": ts,
                "actor": actor,
                "payload": payload or {},
                "order_id": order_id,
                "trade_id": trade_id,
                "mode": mode,
                "event_id": event_id,
            }
        ],
        spec=spec,
    )
    return written[0] if written else None


def ledger_health(audit_dir, expected_head=None):
    """(ok, reason, report) — the fail-closed gate an order path calls before sending."""
    report = verify_ledger(audit_dir, expected_head=expected_head)
    if report["ok"]:
        return True, None, report
    first = report["problems"][0]
    return False, f"audit_ledger_{first['code']}", report


# --------------------------------------------------------------- ingest sources


def ingest_decision(decision, mode="paper"):
    """07.10 decision record -> `intent_seen` event (no_trade with intents [] still recorded)."""
    if not isinstance(decision, dict):
        return []
    instrument = decision.get("instrument")
    as_of = decision.get("as_of")
    verdict = decision.get("decision")
    if not instrument or not as_of or not verdict:
        return []
    ts = _ts(as_of, end_of_day=True)
    if ts is None:
        return []
    intents = decision.get("intents") if isinstance(decision.get("intents"), list) else []
    source_digest = digest16(decision)
    payload = {
        "instrument": instrument,
        "as_of": as_of,
        "decision": verdict,
        "intents": len(intents),
        "reason": decision.get("reason"),
        "source": "07_strategy/10_decision_gate",
        "source_digest": source_digest,
    }
    return [
        {
            "type": "intent_seen",
            "ts": ts,
            "actor": "service:decision_gate",
            "mode": mode,
            "order_id": None,
            "trade_id": None,
            "payload": payload,
            "event_id": f"intent-{source_digest}",
        }
    ]


def ingest_pretrade(record, mode="paper"):
    """08.01 evaluated pretrade record -> `pretrade_verdict` event."""
    if not isinstance(record, dict) or record.get("status") != "evaluated":
        return []
    order_id = record.get("order_id")
    as_of = record.get("as_of")
    if not order_id or not as_of:
        return []
    ts = _ts(record.get("evaluated_at"), end_of_day=False) or _ts(as_of, end_of_day=True)
    if ts is None:
        return []
    source_digest = digest16(
        {
            "order_id": order_id,
            "verdict": record.get("verdict"),
            "as_of": as_of,
            "evaluated_at": record.get("evaluated_at"),
        }
    )
    payload = {
        "order_id": order_id,
        "intent_ref": record.get("intent_ref"),
        "instrument": record.get("instrument"),
        "status": record.get("status"),
        "verdict": record.get("verdict"),
        "reason_codes": record.get("reason_codes") or [],
        "approved_lots": record.get("approved_lots"),
        "as_of": as_of,
        "source": "08_risk_execution/01_pre_trade_risk",
        "source_digest": source_digest,
    }
    return [
        {
            "type": "pretrade_verdict",
            "ts": ts,
            "actor": "service:pre_trade_risk",
            "mode": mode,
            "order_id": str(order_id),
            "trade_id": None,
            "payload": payload,
            "event_id": f"pretrade-{source_digest}",
        }
    ]


def ingest_mode_state(state, last_mode=None, mode=None):
    """08.09 mode state -> `mode_change` only when the mode differs from the ledger's last mode."""
    if not isinstance(state, dict):
        return []
    current = state.get("mode")
    if current not in MODES:
        return []
    if last_mode == current:
        return []
    as_of = state.get("as_of")
    ts = _ts(as_of)
    if ts is None:
        return []
    arm = state.get("arm") if isinstance(state.get("arm"), dict) else {}
    armed_by = arm.get("armed_by")
    human = isinstance(armed_by, str) and armed_by.strip() and actor_kind(f"human:{armed_by.strip()}")
    actor = f"human:{armed_by.strip()}" if human else "service:mode_gate"
    event_mode = mode or current
    payload = {
        "from": last_mode,
        "to": current,
        "as_of": as_of,
        "mode_record_present": state.get("mode_record_present"),
        "live_allowed": state.get("live_allowed"),
        "armed_by": armed_by,
        "source": "08_risk_execution/09_mode_gate",
    }
    event_id = f"mode-{digest16({'from': last_mode, 'to': current, 'as_of': as_of})}"
    return [
        {
            "type": "mode_change",
            "ts": ts,
            "actor": actor,
            "mode": event_mode,
            "order_id": None,
            "trade_id": None,
            "payload": payload,
            "event_id": event_id,
        }
    ]


def ingest_kill_switch_state(state, mode="paper"):
    """08.08 kill switch state -> arm/disarm event when the record shows one."""
    if not isinstance(state, dict) or state.get("available") is False:
        return []
    events = []
    armed = state.get("armed") is True
    actor = state.get("actor") if actor_kind(state.get("actor")) else "service:kill_switch"
    if armed and state.get("armed_at"):
        ts = _ts(state.get("armed_at"))
        trigger = state.get("trigger")
        if ts is not None:
            payload = {
                "trigger": trigger,
                "armed_at": state.get("armed_at"),
                "sequence": state.get("sequence"),
                "reason": state.get("reason"),
                "source": "08_risk_execution/08_kill_switch/state/kill_switch.json",
            }
            events.append(
                {
                    "type": "kill_switch_armed",
                    "ts": ts,
                    "actor": actor,
                    "mode": mode,
                    "order_id": None,
                    "trade_id": None,
                    "payload": payload,
                    "event_id": f"ks-state-{digest16({'type': 'armed', 'armed_at': state.get('armed_at'), 'trigger': trigger})}",
                }
            )
    if not armed and state.get("disarmed_at"):
        ts = _ts(state.get("disarmed_at"))
        if ts is not None:
            payload = {
                "disarmed_at": state.get("disarmed_at"),
                "sequence": state.get("sequence"),
                "reason": state.get("reason"),
                "source": "08_risk_execution/08_kill_switch/state/kill_switch.json",
            }
            events.append(
                {
                    "type": "kill_switch_disarmed",
                    "ts": ts,
                    "actor": actor,
                    "mode": mode,
                    "order_id": None,
                    "trade_id": None,
                    "payload": payload,
                    "event_id": f"ks-state-{digest16({'type': 'disarmed', 'disarmed_at': state.get('disarmed_at')})}",
                }
            )
    return events


def ingest_kill_switch_audit(lines, mode="paper"):
    """08.08 local audit lines -> ledger events (ids prefixed so they stay unique)."""
    events = []
    for line in lines or []:
        if not isinstance(line, dict):
            continue
        kind = line.get("type")
        actor = line.get("actor")
        ts = _ts(line.get("ts"))
        source_id = line.get("event_id")
        if kind not in EVENT_TYPES or actor_kind(actor) is None or ts is None or not source_id:
            continue
        events.append(
            {
                "type": kind,
                "ts": ts,
                "actor": actor,
                "mode": mode,
                "order_id": None,
                "trade_id": None,
                "payload": dict(line.get("payload") or {}, source="08_risk_execution/08_kill_switch/audit"),
                "event_id": f"ksfile-{source_id}",
            }
        )
    return events


def ingest_feed(records, mode="paper"):
    """Explicit event feed (JSONL dicts) -> normalised candidates."""
    events = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        event = {
            "type": record.get("type"),
            "ts": record.get("ts"),
            "actor": record.get("actor"),
            "mode": record.get("mode") or mode,
            "order_id": record.get("order_id"),
            "trade_id": record.get("trade_id"),
            "payload": record.get("payload") or {},
            "event_id": record.get("event_id"),
        }
        if event["event_id"] is None:
            key = {
                "type": event["type"],
                "ts": event["ts"],
                "actor": event["actor"],
                "order_id": event["order_id"],
                "trade_id": event["trade_id"],
                "payload": event["payload"],
            }
            event["event_id"] = f"feed-{digest16(key)}"
        events.append(event)
    return events


def sort_events(events):
    """Deterministic order: ts, then type, then event_id."""
    return sorted(events, key=lambda e: (str(e.get("ts")), str(e.get("type")), str(e.get("event_id"))))
