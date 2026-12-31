"""Access control, roles and identity (10.02).

Contract: apex/10_governance/02_access_control/CONTEXT.md

Har human, agent, service aur model ki identity aur role tay karna: reader,
researcher, paper_trader, operator, governance aur live_trader (human-only).
Least privilege: research access != paper trading != live trading.

Rules that never bend:

    default deny        unknown actor, unknown scope, missing grant, expired or
                        revoked grant -> deny with a named reason. "Pata nahi"
                        ka matlab "theek hai" nahi.
    human grants only   granted_by must be a human actor; llm/agent-auto/system
                        ids are refused. An actor cannot grant to itself.
    live is human-only  live:order scope is granted only to a human actor, only
                        by a human, only with an expiry, and only effective in a
                        live mode when the mode gate says live_allowed.
    append-only         grant records are create-only (a differing collision is
                        refused, never overwritten); the access log is append-only
                        and deduplicated by deterministic entry id.
    no look-ahead       grants dated after as_of are refused; expiry is measured
                        against as_of; observed events after as_of are ignored.
    no execution        Layer 10 authorizes, it does not execute. This module
                        never places, mutates or cancels an order.

Today on disk (2026-12-30): 5 audit events from 3 service actors, 2 agent
decision briefs (1 agent actor), 0 human actors, 0 grants -> `default_deny`.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from records import (
    ACCESS_ACTOR,
    ACCESS_GRANT,
    ACCESS_LOG,
    ACCESS_REPORT,
    ACCESS_ROLE,
    stamp,
    validate,
)

UTC = timezone.utc

MODES = ("paper", "micro_live", "live")
LIVE_MODES = ("micro_live", "live")
DEFAULT_MODE = "paper"
LIVE_SCOPE = "live:order"

KNOWN_SCOPES = (
    "data:read",
    "research:write",
    "paper:order",
    "ops:control",
    "governance:sign",
    "live:order",
)

ACTOR_KINDS = ("human", "service", "agent", "llm")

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
_ACTOR_BOUNDARY = (":", "/", "@", "-", "_", ".", " ")

HUMAN_ONLY_ROLES = ("governance", "live_trader")

ROLE_TEMPLATE = (
    {
        "name": "reader",
        "scopes": ("data:read",),
        "max_mode": "paper",
        "human_only": False,
        "description": "Read-only access to market context and records.",
    },
    {
        "name": "researcher",
        "scopes": ("data:read", "research:write"),
        "max_mode": "paper",
        "human_only": False,
        "description": "Read data and write research artifacts; cannot trade.",
    },
    {
        "name": "paper_trader",
        "scopes": ("data:read", "paper:order"),
        "max_mode": "paper",
        "human_only": False,
        "description": "Simulated paper orders only; never live.",
    },
    {
        "name": "operator",
        "scopes": ("data:read", "paper:order", "ops:control"),
        "max_mode": "paper",
        "human_only": False,
        "description": "Paper operations control (pause/replay) without governance sign-off.",
    },
    {
        "name": "governance",
        "scopes": ("data:read", "governance:sign"),
        "max_mode": "paper",
        "human_only": True,
        "description": "Human governance sign-off and approvals; LLM/agent never holds this role.",
    },
    {
        "name": "live_trader",
        "scopes": ("data:read", "paper:order", "live:order"),
        "max_mode": "live",
        "human_only": True,
        "description": "Live order scope; human-only, human-granted, time-limited.",
    },
)

EVENT_SCOPE_MAP = {
    "intent_seen": "paper:order",
    "mode_change": "ops:control",
    "reconciliation": "data:read",
    "order_sent": "paper:order",
    "kill_switch": "ops:control",
}
DEFAULT_EVENT_SCOPE = "data:read"

LIMITS = {
    "default_deny": "unknown actor, unknown scope, missing/expired/revoked grant -> deny with a named reason; nothing is allowed by default",
    "human_grants_only": "granted_by must be a human actor; llm/agent/auto/system/bot/strategy/model ids are refused; an actor cannot grant to itself",
    "live_is_human_only": "live:order is granted only to a human actor, only by a human, only with an expiry, and is effective only in a live mode with mode gate live_allowed",
    "least_privilege": "a grant's scopes are a subset of its role's scopes; roles never grant beyond the catalogue",
    "immutable_grants": "access/grants/<grant_id>.json is create-only; a differing collision is refused, never overwritten",
    "append_only_log": "access/log/<date>.jsonl only appends; entries carry a deterministic entry_id so a re-run skips duplicates",
    "actor_identity_stable": "an actor's kind never changes; first_seen only moves earlier, last_seen only moves later",
    "no_look_ahead": "grants dated after as_of are refused; expiry is measured against as_of; observed events after as_of are ignored",
    "no_execution": "Layer 10 authorizes only; this module never places, mutates or cancels an order",
}


class AccessError(RuntimeError):
    """Raised when a role, actor or grant cannot be trusted or would break immutability."""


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
        raise AccessError(f"invalid as_of date/timestamp: {value!r}")
    if isinstance(value, str) and len(value.strip()) == 10:
        dt = dt.replace(hour=23, minute=59, second=59)
    return dt


def _to_instant(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return as_of_instant(value)


def fmt_ts(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(dt, "strftime") else dt


def is_human_actor(actor):
    """Insaan id: non-empty string, not an llm/agent/auto/system/bot/strategy/model id."""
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


def actor_kind(actor_id, declared=None):
    """Infer an actor kind: explicit prefix wins, then a declared kind, then human-ness."""
    if isinstance(declared, str) and declared in ACTOR_KINDS:
        return declared
    if not isinstance(actor_id, str) or not actor_id.strip():
        return "unknown"
    text = actor_id.strip()
    if ":" in text:
        prefix = text.split(":", 1)[0].lower()
        if prefix in ACTOR_KINDS:
            return prefix
        if prefix in ("user", "insaan"):
            return "human"
    return "human" if is_human_actor(text) else "llm"


def safe_filename(actor_id):
    """Windows-safe deterministic filename for an actor id (':' is not allowed)."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(actor_id))


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_") or "unknown"


def role_id_for(name):
    return f"role-{slug(name)}"


def grant_id_for(actor_id, role, scopes):
    body = {"actor_id": actor_id, "role": role, "scopes": sorted(set(scopes))}
    return "grant-" + digest16(body)


def log_entry_id(entry):
    body = {
        "ts": entry.get("ts"),
        "actor": entry.get("actor"),
        "action": entry.get("action"),
        "scope": entry.get("scope"),
        "decision": entry.get("decision"),
        "reason": entry.get("reason"),
        "ref": entry.get("ref"),
    }
    return "acc-" + digest16(body)


# ------------------------------------------------------------------ role catalogue


def build_roles(as_of, feed=None):
    """Build the role catalogue (template seeded, optional feed override/extension)."""
    roles = {}
    for template in ROLE_TEMPLATE:
        roles[template["name"]] = dict(template)
    for item in feed or []:
        if not isinstance(item, dict):
            raise AccessError("role feed item must be an object")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise AccessError("role feed item needs a non-empty name")
        name = name.strip()
        base = roles.get(name, {"scopes": (), "max_mode": DEFAULT_MODE, "human_only": False})
        scopes = item.get("scopes", list(base["scopes"]))
        if not isinstance(scopes, list) or not scopes:
            raise AccessError(f"role {name!r} needs a non-empty scopes list")
        if any(scope not in KNOWN_SCOPES for scope in scopes):
            bad = [scope for scope in scopes if scope not in KNOWN_SCOPES]
            raise AccessError(f"role {name!r} has unknown scope(s): {bad}")
        max_mode = item.get("max_mode", base.get("max_mode", DEFAULT_MODE))
        if max_mode not in MODES:
            raise AccessError(f"role {name!r} has unknown max_mode {max_mode!r}")
        human_only = item.get("human_only", base.get("human_only", False))
        if not isinstance(human_only, bool):
            raise AccessError(f"role {name!r} human_only must be a boolean")
        if name in HUMAN_ONLY_ROLES or LIVE_SCOPE in scopes:
            if not human_only:
                raise AccessError(f"role {name!r} is human-only; human_only=false is refused")
            if LIVE_SCOPE in scopes and max_mode != "live":
                raise AccessError(f"role {name!r} with live:order must have max_mode 'live'")
        description = item.get("description", base.get("description", ""))
        roles[name] = {
            "name": name,
            "scopes": tuple(dict.fromkeys(scopes)),
            "max_mode": max_mode,
            "human_only": human_only,
            "description": description,
        }

    records_out = []
    for name in sorted(roles):
        role = roles[name]
        record = stamp(
            {
                "role_id": role_id_for(name),
                "name": name,
                "scopes": list(role["scopes"]),
                "max_mode": role["max_mode"],
                "human_only": role["human_only"],
                "description": role["description"],
                "as_of": as_of,
            },
            ACCESS_ROLE,
        )
        records_out.append(validate(record))
    return records_out


def roles_by_name(role_records):
    return {record["name"]: record for record in role_records}


# --------------------------------------------------------------------- grants


def build_grant(item, as_of, roles, observed_kinds=None):
    """Validate one grant feed item and return a stamped grant record."""
    if not isinstance(item, dict):
        raise AccessError("grant feed item must be an object")
    observed_kinds = observed_kinds or {}
    instant = as_of_instant(as_of)

    actor_id = item.get("actor_id")
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise AccessError("grant needs a non-empty actor_id")
    actor_id = actor_id.strip()

    role_name = item.get("role")
    if not isinstance(role_name, str) or role_name not in roles:
        raise AccessError(f"grant for {actor_id}: unknown role {role_name!r}")
    role = roles[role_name]

    scopes = item.get("scopes", list(role["scopes"]))
    if not isinstance(scopes, list) or not scopes:
        raise AccessError(f"grant for {actor_id}: scopes must be a non-empty list")
    if any(scope not in KNOWN_SCOPES for scope in scopes):
        raise AccessError(f"grant for {actor_id}: unknown scope(s) {scopes}")
    extra = [scope for scope in scopes if scope not in role["scopes"]]
    if extra:
        raise AccessError(f"grant for {actor_id}: scope(s) {extra} are outside role {role_name!r}")
    scopes = list(dict.fromkeys(scopes))

    kind = observed_kinds.get(actor_id) or actor_kind(actor_id, item.get("actor_kind"))

    if role.get("human_only") and kind != "human":
        raise AccessError(f"grant for {actor_id}: role {role_name!r} is human-only, actor kind is {kind!r}")
    if LIVE_SCOPE in scopes and kind != "human":
        raise AccessError(f"grant for {actor_id}: live:order is human-only, actor kind is {kind!r}")

    granted_by = item.get("granted_by")
    if not is_human_actor(granted_by):
        raise AccessError(f"grant for {actor_id}: granted_by must be a human actor, got {granted_by!r}")
    granted_by = granted_by.strip()
    if granted_by == actor_id:
        raise AccessError(f"grant for {actor_id}: self-grant is refused")

    granted_at = parse_ts(item.get("granted_at"))
    if granted_at is None:
        raise AccessError(f"grant for {actor_id}: granted_at must be an ISO-8601 timestamp")
    if granted_at > instant:
        raise AccessError(f"grant for {actor_id}: granted_at {item.get('granted_at')} is after as_of {as_of}")

    raw_expiry = item.get("expires_at")
    expires_at = None
    if raw_expiry is not None:
        expires_at = parse_ts(raw_expiry)
        if expires_at is None:
            raise AccessError(f"grant for {actor_id}: expires_at must be an ISO-8601 timestamp or null")
        if expires_at <= granted_at:
            raise AccessError(f"grant for {actor_id}: expires_at must be after granted_at")
    if LIVE_SCOPE in scopes and expires_at is None:
        raise AccessError(f"grant for {actor_id}: live:order requires an expires_at")

    revoked_at = None
    revoked_by = None
    if item.get("revoked_at") is not None:
        revoked_at = parse_ts(item.get("revoked_at"))
        if revoked_at is None:
            raise AccessError(f"grant for {actor_id}: revoked_at must be an ISO-8601 timestamp")
        if revoked_at < granted_at:
            raise AccessError(f"grant for {actor_id}: revoked_at precedes granted_at")
        revoked_by = item.get("revoked_by")
        if not is_human_actor(revoked_by):
            raise AccessError(f"grant for {actor_id}: revoked_by must be a human actor, got {revoked_by!r}")
        revoked_by = revoked_by.strip()
        if revoked_by == actor_id:
            raise AccessError(f"grant for {actor_id}: self-revocation by the grantee is refused")

    if revoked_at is not None and revoked_at <= instant:
        status = "revoked"
    elif expires_at is not None and expires_at <= instant:
        status = "expired"
    else:
        status = "active"

    reason = item.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise AccessError(f"grant for {actor_id}: reason must be a string or null")

    payload = {
        "grant_id": grant_id_for(actor_id, role_name, scopes),
        "actor_id": actor_id,
        "role": role_name,
        "scopes": scopes,
        "granted_by": granted_by,
        "granted_at": fmt_ts(granted_at),
        "expires_at": fmt_ts(expires_at) if expires_at else None,
        "status": status,
        "reason": reason,
    }
    if revoked_at is not None:
        payload["revoked_at"] = fmt_ts(revoked_at)
        payload["revoked_by"] = revoked_by
    return validate(stamp(payload, ACCESS_GRANT))


def grant_is_effective(grant, scope, as_of):
    """True iff the grant is active for this scope at this instant."""
    instant = as_of_instant(as_of) if not isinstance(as_of, datetime) else as_of
    if scope not in (grant.get("scopes") or []):
        return False, "scope_not_in_grant"
    if grant.get("status") == "revoked" and grant.get("revoked_at") is None:
        return False, "grant_revoked"
    if grant.get("revoked_at"):
        revoked_at = parse_ts(grant.get("revoked_at"))
        if revoked_at is None or revoked_at <= instant:
            return False, "grant_revoked"
    granted_at = parse_ts(grant.get("granted_at"))
    if granted_at is None or granted_at > instant:
        return False, "grant_not_yet_valid"
    if grant.get("expires_at"):
        expires_at = parse_ts(grant.get("expires_at"))
        if expires_at is None or expires_at <= instant:
            return False, "grant_expired"
    return True, "active"


# --------------------------------------------------------------- permission check


def evaluate_access(actor, action, scope, mode=DEFAULT_MODE, as_of=None, grants=(), mode_state=None):
    """Pure permission check. Returns {decision, reason, grant_id}. Fail-closed."""
    if mode not in MODES:
        return {"decision": "deny", "reason": "unknown_mode", "grant_id": None}
    if scope not in KNOWN_SCOPES:
        return {"decision": "deny", "reason": "unknown_scope", "grant_id": None}
    if not isinstance(actor, dict) or not actor.get("actor_id"):
        return {"decision": "deny", "reason": "unknown_actor", "grant_id": None}

    actor_id = actor["actor_id"]
    kind = actor.get("kind") or actor_kind(actor_id)
    instant = _to_instant(as_of)

    if scope == LIVE_SCOPE:
        if mode not in LIVE_MODES:
            return {"decision": "deny", "reason": "mode_not_allowed", "grant_id": None}
        if mode_state is not None and not bool(mode_state.get("live_allowed")):
            return {"decision": "deny", "reason": "live_not_allowed", "grant_id": None}

    relevant = [
        grant
        for grant in grants
        if grant.get("actor_id") == actor_id and scope in (grant.get("scopes") or [])
    ]
    if not relevant:
        return {"decision": "deny", "reason": "no_grant", "grant_id": None}

    reasons = []
    for grant in sorted(relevant, key=lambda record: record.get("grant_id") or ""):
        if scope == LIVE_SCOPE and kind != "human":
            reasons.append("non_human_live_grant")
            continue
        if scope == LIVE_SCOPE and not is_human_actor(grant.get("granted_by")):
            reasons.append("non_human_live_grant")
            continue
        ok, reason = grant_is_effective(grant, scope, instant)
        if not ok:
            reasons.append(reason)
            continue
        if scope == LIVE_SCOPE and not grant.get("expires_at"):
            reasons.append("live_grant_needs_expiry")
            continue
        return {"decision": "allow", "reason": "granted", "grant_id": grant.get("grant_id")}

    priority = (
        "non_human_live_grant",
        "grant_revoked",
        "grant_expired",
        "grant_not_yet_valid",
        "live_grant_needs_expiry",
    )
    for name in priority:
        if name in reasons:
            return {"decision": "deny", "reason": name, "grant_id": None}
    return {"decision": "deny", "reason": "no_grant", "grant_id": None}


def is_allowed(actor, action, scope, mode=DEFAULT_MODE, as_of=None, grants=(), mode_state=None):
    """Boolean shorthand for evaluate_access."""
    return (
        evaluate_access(actor, action, scope, mode, as_of, grants, mode_state)["decision"] == "allow"
    )


# ------------------------------------------------------------- source observation


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _rel(path, root):
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def _observe(actor_id, kind, ts, ref, bucket):
    entry = bucket.setdefault(
        actor_id,
        {
            "actor_id": actor_id,
            "kind": kind,
            "first_seen": ts,
            "last_seen": ts,
            "source_refs": set(),
        },
    )
    if actor_kind(actor_id) != "unknown" and entry["kind"] != kind:
        entry["kind"] = kind
    if ts < entry["first_seen"]:
        entry["first_seen"] = ts
    if ts > entry["last_seen"]:
        entry["last_seen"] = ts
    entry["source_refs"].add(ref)


def strategy_events_from_audit(root, as_of, actor_bucket, events):
    audit_dir = Path(root) / "08_risk_execution" / "10_audit" / "audit"
    if not audit_dir.exists():
        return
    instant = as_of_instant(as_of)
    for path in sorted(audit_dir.glob("*.jsonl")):
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError as exc:
                raise AccessError(f"audit ledger line unreadable: {path.name}:{lineno}: {exc}")
            ts = parse_ts(event.get("ts"))
            if ts is None or ts > instant:
                continue
            actor_id = event.get("actor")
            if not isinstance(actor_id, str) or not actor_id.strip():
                continue
            actor_id = actor_id.strip()
            ts_text = fmt_ts(ts)
            ref = f"{_rel(path, root)}#seq={event.get('seq', lineno)}"
            kind = actor_kind(actor_id, "service" if actor_id.startswith("service:") else None)
            _observe(actor_id, kind, ts_text, ref, actor_bucket)
            action = event.get("type") or "unknown_event"
            events.append(
                {
                    "ts": ts_text,
                    "actor": actor_id,
                    "action": action,
                    "scope": EVENT_SCOPE_MAP.get(action, DEFAULT_EVENT_SCOPE),
                    "mode": event.get("mode") if event.get("mode") in MODES else DEFAULT_MODE,
                    "ref": ref,
                }
            )


def _collect_dated_json(folder, as_of):
    folder = Path(folder)
    if not folder.exists():
        return []
    instant = as_of_instant(as_of)
    out = []
    for path in sorted(folder.glob("*.json")):
        record = _read_json(path)
        if not isinstance(record, dict):
            raise AccessError(f"record unreadable: {path.name}")
        ts_raw = record.get("confirmed_at") or record.get("approved_at") or record.get("ts") or record.get("as_of")
        ts = parse_ts(ts_raw) or parse_ts(path.stem)
        if ts is None or ts > instant:
            continue
        out.append((path, record, ts))
    return out


def events_from_confirmations(root, as_of, actor_bucket, events):
    folder = Path(root) / "08_risk_execution" / "04_order_routing" / "confirmations"
    for path, record, ts in _collect_dated_json(folder, as_of):
        actor_id = record.get("confirmed_by")
        if not isinstance(actor_id, str) or not actor_id.strip():
            continue
        actor_id = actor_id.strip()
        kind = actor_kind(actor_id, record.get("confirmed_by_kind"))
        ts_text = fmt_ts(ts)
        ref = _rel(path, root)
        _observe(actor_id, kind, ts_text, ref, actor_bucket)
        mode = record.get("mode") if record.get("mode") in MODES else DEFAULT_MODE
        events.append(
            {
                "ts": ts_text,
                "actor": actor_id,
                "action": "hitl_confirmation",
                "scope": LIVE_SCOPE if mode in LIVE_MODES else "paper:order",
                "mode": mode,
                "ref": ref,
            }
        )


def events_from_approvals(root, as_of, actor_bucket, events):
    folder = Path(root) / "09_learning_eval" / "06_retraining_queue" / "approvals"
    for path, record, ts in _collect_dated_json(folder, as_of):
        actor_id = record.get("approved_by")
        if not isinstance(actor_id, str) or not actor_id.strip():
            continue
        actor_id = actor_id.strip()
        kind = actor_kind(actor_id, record.get("approved_by_kind"))
        ts_text = fmt_ts(ts)
        ref = _rel(path, root)
        _observe(actor_id, kind, ts_text, ref, actor_bucket)
        events.append(
            {
                "ts": ts_text,
                "actor": actor_id,
                "action": "human_approval",
                "scope": "governance:sign",
                "mode": DEFAULT_MODE,
                "ref": ref,
            }
        )


def events_from_briefs(root, as_of, actor_bucket, events):
    folder = Path(root) / "agents" / "records" / "decision_brief"
    if not folder.exists():
        return
    instant = as_of_instant(as_of)
    for path in sorted(folder.glob("*/*.json")):
        record = _read_json(path)
        if not isinstance(record, dict):
            raise AccessError(f"decision brief unreadable: {path.name}")
        ts = parse_ts(record.get("as_of")) or parse_ts(path.stem)
        if ts is None or ts > instant:
            continue
        workflow = record.get("workflow") if isinstance(record.get("workflow"), dict) else {}
        meta = workflow.get("review_meta") if isinstance(workflow.get("review_meta"), dict) else {}
        agent_name = meta.get("agent")
        if not isinstance(agent_name, str) or not agent_name.strip():
            continue
        actor_id = f"agent:{slug(agent_name)}"
        ts_text = f"{record.get('as_of') or path.stem}T00:00:00Z"
        if parse_ts(ts_text) is None:
            ts_text = fmt_ts(ts)
        ref = _rel(path, root)
        _observe(actor_id, "agent", ts_text, ref, actor_bucket)
        events.append(
            {
                "ts": ts_text,
                "actor": actor_id,
                "action": "decision_brief",
                "scope": "data:read",
                "mode": DEFAULT_MODE,
                "ref": ref,
            }
        )


def observe(root, as_of):
    """Observe actors and their actions from real records up to as_of."""
    actors = {}
    events = []
    strategy_events_from_audit(root, as_of, actors, events)
    events_from_confirmations(root, as_of, actors, events)
    events_from_approvals(root, as_of, actors, events)
    events_from_briefs(root, as_of, actors, events)
    unique = {}
    for event in events:
        key = (event["ts"], event["actor"], event["action"], event["scope"], event["ref"])
        unique[key] = event
    events = [unique[key] for key in sorted(unique)]
    return actors, events


def load_mode_state(root):
    path = Path(root) / "08_risk_execution" / "09_mode_gate" / "state" / "mode.json"
    record = _read_json(path)
    if not isinstance(record, dict):
        return {"available": False, "mode": None, "live_allowed": False}
    return {
        "available": True,
        "mode": record.get("mode") if record.get("mode") in MODES else DEFAULT_MODE,
        "live_allowed": bool(record.get("live_allowed")),
    }


def build_actor_record(actor_id, kind, first_seen, last_seen, source_refs, grants, as_of):
    active = []
    for grant in grants:
        if grant.get("actor_id") != actor_id:
            continue
        ok, _ = grant_is_effective(grant, (grant.get("scopes") or [""])[0], as_of)
        if not ok:
            continue
        if grant.get("revoked_at"):
            r = parse_ts(grant.get("revoked_at"))
            if r is not None and r <= as_of_instant(as_of):
                continue
        active.append(grant)
    roles = sorted({grant["role"] for grant in active})
    scopes = sorted({scope for grant in active for scope in grant.get("scopes", [])})
    payload = {
        "actor_id": actor_id,
        "kind": kind,
        "roles": roles,
        "scopes": scopes,
        "status": "assigned" if active else "unassigned",
        "first_seen": first_seen,
        "last_seen": last_seen,
        "source_refs": sorted(source_refs),
    }
    return validate(stamp(payload, ACCESS_ACTOR))


# --------------------------------------------------------------------- writing


def load_existing_grants(grant_dir):
    grant_dir = Path(grant_dir)
    if not grant_dir.exists():
        return {}
    grants = {}
    for path in sorted(grant_dir.glob("*.json")):
        record = _read_json(path)
        if not isinstance(record, dict):
            raise AccessError(f"existing grant unreadable: {path.name}")
        grants[record.get("grant_id") or path.stem] = record
    return grants


def check_grant_conflicts(existing, new_grants):
    conflicts = []
    for grant in new_grants:
        current = existing.get(grant["grant_id"])
        if current is None:
            continue
        if canonical_json(current) != canonical_json(grant):
            conflicts.append(
                f"grant {grant['grant_id']} already exists with different content (immutable)"
            )
    return conflicts


def write_roles(path, roles):
    path = Path(path)
    for role in roles:
        validate(role)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(roles, indent=2), encoding="utf-8")
    return path


def record_grant(grant_dir, grant):
    grant_dir = Path(grant_dir)
    path = grant_dir / f"{grant['grant_id']}.json"
    if path.exists():
        current = _read_json(path)
        if current is None or canonical_json(current) != canonical_json(grant):
            raise AccessError(f"grant {grant['grant_id']} conflict at {path.name}")
        return "duplicate"
    grant_dir.mkdir(parents=True, exist_ok=True)
    validate(grant)
    path.write_text(json.dumps(grant, indent=2), encoding="utf-8")
    return "written"


def record_actor(actor_dir, actor):
    actor_dir = Path(actor_dir)
    path = actor_dir / f"{safe_filename(actor['actor_id'])}.json"
    if path.exists():
        current = _read_json(path)
        if current is None:
            raise AccessError(f"actor record unreadable: {path.name}")
        if current.get("kind") != actor.get("kind"):
            raise AccessError(
                f"actor {actor['actor_id']} kind changed from {current.get('kind')!r} to {actor.get('kind')!r}"
            )
        merged = dict(current)
        merged["first_seen"] = min(current.get("first_seen") or actor["first_seen"], actor["first_seen"])
        merged["last_seen"] = max(current.get("last_seen") or actor["last_seen"], actor["last_seen"])
        merged["roles"] = actor["roles"]
        merged["scopes"] = actor["scopes"]
        merged["status"] = actor["status"]
        merged["source_refs"] = sorted(set(current.get("source_refs") or []) | set(actor["source_refs"]))
        if canonical_json(merged) == canonical_json(current):
            return "unchanged"
        validate(merged)
        path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        return "updated"
    actor_dir.mkdir(parents=True, exist_ok=True)
    validate(actor)
    path.write_text(json.dumps(actor, indent=2), encoding="utf-8")
    return "written"


def build_log_entry(event, decision, reason):
    payload = {
        "ts": event["ts"],
        "actor": event["actor"],
        "action": event["action"],
        "scope": event["scope"],
        "decision": decision,
        "reason": reason,
        "ref": event["ref"],
    }
    payload["entry_id"] = log_entry_id(payload)
    return validate(stamp(payload, ACCESS_LOG))


def append_log(log_path, entries):
    log_path = Path(log_path)
    existing_ids = set()
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except ValueError as exc:
                raise AccessError(f"access log unreadable: {exc}")
            existing_ids.add(record.get("entry_id"))
    new_entries = [entry for entry in entries if entry["entry_id"] not in existing_ids]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if new_entries:
        with log_path.open("a", encoding="utf-8") as handle:
            for entry in new_entries:
                validate(entry)
                handle.write(json.dumps(entry) + "\n")
    return new_entries


# --------------------------------------------------------------------- checks


def build_checks(roles, grants, actors, decisions, as_of):
    checks = []

    unknown_allows = [
        decision for decision in decisions if decision["reason"] == "unknown_actor" and decision["decision"] == "allow"
    ]
    if not decisions:
        status, detail = "unavailable", "no observed actions to evaluate"
    elif unknown_allows:
        status, detail = "fail", f"{len(unknown_allows)} action(s) allowed for an unknown actor"
    else:
        status, detail = "pass", f"{sum(1 for d in decisions if d['reason'] == 'unknown_actor')} unknown-actor action(s), all denied"
    checks.append({"name": "unknown_actor", "status": status, "detail": detail})

    expired_allows = [
        decision
        for decision in decisions
        if decision["decision"] == "allow" and decision["reason"] == "grant_expired"
    ]
    snapshot_expired = [
        grant
        for grant in grants
        if grant.get("status") == "active"
        and not grant_is_effective(grant, (grant.get("scopes") or [""])[0], as_of)[0]
    ]
    if expired_allows or snapshot_expired:
        status, detail = "fail", "expired grant was treated as effective"
    else:
        status, detail = "pass", f"{len(grants)} grant(s), none effective past expiry"
    checks.append({"name": "expired_grant", "status": status, "detail": detail})

    bad_live = [
        grant
        for grant in grants
        if LIVE_SCOPE in (grant.get("scopes") or [])
        and (
            (actors.get(grant.get("actor_id"), {}).get("kind") or actor_kind(grant.get("actor_id"))) != "human"
            or not is_human_actor(grant.get("granted_by"))
        )
    ]
    if bad_live:
        status, detail = "fail", f"{len(bad_live)} live:order grant(s) involve a non-human actor"
    else:
        status, detail = "pass", "no live:order grant to a non-human actor"
    checks.append({"name": "non_human_live_grant", "status": status, "detail": detail})

    mismatched = []
    for grant in grants:
        role = roles.get(grant.get("role"))
        if role is None:
            mismatched.append(grant.get("grant_id"))
            continue
        if any(scope not in role.get("scopes", []) for scope in grant.get("scopes", [])):
            mismatched.append(grant.get("grant_id"))
    if mismatched:
        status, detail = "fail", f"{len(mismatched)} grant(s) carry scopes outside their role"
    else:
        status, detail = "pass", "every grant scope is inside its role's scope set"
    checks.append({"name": "role_scope_mismatch", "status": status, "detail": detail})
    return checks


# ------------------------------------------------------------------- spec/report


def build_spec():
    return {
        "roles": [template["name"] for template in ROLE_TEMPLATE],
        "known_scopes": list(KNOWN_SCOPES),
        "modes": list(MODES),
        "live_modes": list(LIVE_MODES),
        "live_scope": LIVE_SCOPE,
        "actor_kinds": list(ACTOR_KINDS),
        "non_human_actors": list(NON_HUMAN_ACTORS),
        "event_scope_map": dict(EVENT_SCOPE_MAP),
        "default_event_scope": DEFAULT_EVENT_SCOPE,
        "checks": ["unknown_actor", "expired_grant", "non_human_live_grant", "role_scope_mismatch"],
        "grant_id": "grant-<sha256(canonical {actor_id, role, scopes})[:16]>",
        "order": "default deny; a single matching active grant allows the named scope; live:order additionally needs a human actor/grantor, an expiry, a live mode and mode-gate live_allowed",
    }


def build_report(as_of, roles, actors, grants, decisions, mode_state):
    actor_records = sorted(actors.values(), key=lambda record: record["actor_id"])
    grant_records = sorted(grants.values(), key=lambda record: record.get("grant_id") or "")
    active_grants = [grant for grant in grant_records if grant.get("status") == "active"]
    live_grants = [
        grant
        for grant in active_grants
        if LIVE_SCOPE in (grant.get("scopes") or [])
    ]
    if not actor_records:
        status = "unavailable"
    elif not active_grants:
        status = "default_deny"
    else:
        status = "available"

    denied = [
        {
            "ts": decision["ts"],
            "actor": decision["actor"],
            "action": decision["action"],
            "scope": decision["scope"],
            "reason": decision["reason"],
            "ref": decision["ref"],
        }
        for decision in decisions
        if decision["decision"] == "deny"
    ]
    allowed = [
        {
            "ts": decision["ts"],
            "actor": decision["actor"],
            "action": decision["action"],
            "scope": decision["scope"],
            "reason": decision["reason"],
            "ref": decision["ref"],
            "grant_id": decision.get("grant_id"),
        }
        for decision in decisions
        if decision["decision"] == "allow"
    ]
    checks = build_checks(roles, grant_records, actors, decisions, as_of)
    payload = {
        "as_of": as_of,
        "status": status,
        "role_catalogue": roles_list(roles),
        "actors_observed": len(actor_records),
        "actors": actor_records,
        "grants": grant_records,
        "live_grants": len(live_grants),
        "denied": denied,
        "allowed": allowed,
        "checks": checks,
        "spec": build_spec(),
        "limits": LIMITS,
        "mode_gate": mode_state,
    }
    return validate(stamp(payload, ACCESS_REPORT))


def roles_list(roles):
    if isinstance(roles, dict):
        roles = list(roles.values())
    return sorted(roles, key=lambda record: record.get("name") or "")
