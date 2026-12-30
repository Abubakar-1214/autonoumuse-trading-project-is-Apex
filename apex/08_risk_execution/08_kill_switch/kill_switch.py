"""Kill switch — independent halt for all trading.

Contract: apex/08_risk_execution/08_kill_switch/CONTEXT.md

Pure Python, zero LLM. Two ways to trip:

    manual   a human writes state/kill_switch_manual.json (action arm)
    auto     a verified breach: daily_loss (day_pnl_pct <= -limit), drawdown
             (drawdown_pct >= limit), margin_level (<= threshold),
             reconciliation_mismatch, broker_unavailable (stale/disconnected
             account snapshot), broker_rejects (repeated broker rejects)

Disarm is manual only: actor must be human:<id>. Any service / LLM / strategy
disarm attempt is rejected and audited; the armed state is left untouched.

Fail-closed reader: read_state() returns available False + blocked True when the
state file is missing, unreadable or its digest does not match. Callers reject
with kill_switch_unavailable — default allow is never returned.

Auto triggers that cannot be verified stay in unverified_triggers[] and never
trip. Today there is no on-disk account equity / positions / fills, no recon
record and no margin record: expected state is armed false, trigger null with
all six triggers unverified.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

TRIGGER_PRIORITY = (
    "daily_loss",
    "drawdown",
    "margin_level",
    "reconciliation_mismatch",
    "broker_unavailable",
    "broker_rejects",
)

BROKER_REJECT_CODES = (
    "broker_reject",
    "broker_unavailable",
    "broker_error",
    "broker_status_rejected",
)

MISMATCH_STATUSES = (
    "mismatch",
    "mismatched",
    "break",
    "broken",
    "failed",
    "alert",
)

CLEAN_STATUSES = ("clean", "matched", "reconciled", "ok")

REQUIRED_STATE_KEYS = (
    "as_of",
    "available",
    "status",
    "armed",
    "trigger",
    "actor",
    "reason",
    "armed_at",
    "disarmed_at",
    "unverified_triggers",
    "sequence",
    "digest",
    "spec",
    "limits",
)


@dataclass(frozen=True)
class KillSwitchSpec:
    daily_loss_limit_pct: float = 2.0
    max_drawdown_pct: float = 8.0
    margin_level_min_pct: float = 150.0
    max_account_age_minutes: int = 60
    max_record_age_days: int = 7
    max_broker_rejects: int = 3
    manual_actor_prefix: str = "human:"
    trigger_priority: tuple = TRIGGER_PRIORITY

    def to_dict(self):
        return {
            "daily_loss_limit_pct": self.daily_loss_limit_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "margin_level_min_pct": self.margin_level_min_pct,
            "max_account_age_minutes": self.max_account_age_minutes,
            "max_record_age_days": self.max_record_age_days,
            "max_broker_rejects": self.max_broker_rejects,
            "manual_actor_prefix": self.manual_actor_prefix,
            "trigger_priority": list(self.trigger_priority),
            "status_values": ["clear", "armed", "unavailable"],
            "state_path": "state/kill_switch.json",
            "manual_path": "state/kill_switch_manual.json",
        }


LIMITS = {
    "dormant_triggers": "account equity/positions/fills have no on-disk capture — daily_loss, drawdown, margin_level, broker_unavailable and broker_rejects stay unavailable and never trip; they are listed in unverified_triggers",
    "manual_disarm_only": "only a manual record with actor human:<id> can disarm; a service, LLM or strategy disarm attempt is rejected and audited",
    "first_trigger_wins": "an armed switch keeps the first trigger and armed_at; later breaches do not bump sequence",
    "reader_fail_closed": "missing, unreadable or digest-mismatched state is kill_switch_unavailable — callers reject, never default allow",
    "cancel_signal": "cancel_open_orders is a signal for 04_order_routing; paper mode simulates the cancel",
    "audit_placeholder": "audit lines are appended at 08_kill_switch/audit/<yyyy-mm>.jsonl in the 08.10 audit-event line shape until 08.10 exists",
    "trip_at_policy": "daily_loss and max_drawdown thresholds come from 07.09 policy when present, else spec defaults",
}


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _parse_ts(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_day(value):
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def effective_limits(policy, spec):
    """Thresholds: 07.09 policy wins for daily_loss / drawdown, spec otherwise."""
    limits = {
        "daily_loss_limit_pct": spec.daily_loss_limit_pct,
        "max_drawdown_pct": spec.max_drawdown_pct,
        "margin_level_min_pct": spec.margin_level_min_pct,
        "max_account_age_minutes": spec.max_account_age_minutes,
        "max_record_age_days": spec.max_record_age_days,
        "max_broker_rejects": spec.max_broker_rejects,
        "source": "spec default",
        "policy_digest": None,
    }
    if isinstance(policy, dict) and isinstance(policy.get("policy"), dict):
        block = policy["policy"]
        used = False
        daily = _num(block.get("daily_loss_limit_pct"))
        drawdown = _num(block.get("max_drawdown_pct"))
        if daily is not None and daily > 0:
            limits["daily_loss_limit_pct"] = daily
            used = True
        if drawdown is not None and drawdown > 0:
            limits["max_drawdown_pct"] = drawdown
            used = True
        if used:
            limits["source"] = "07_strategy/09_risk_limits"
            limits["policy_digest"] = block.get("digest")
    return limits


def account_context(record, now, limits):
    base = {
        "available": False,
        "fresh": False,
        "as_of": None,
        "age_minutes": None,
        "connected": None,
        "equity": None,
        "balance": None,
        "day_pnl_pct": None,
        "drawdown_pct": None,
        "margin_level_pct": None,
        "reason": None,
    }
    if not isinstance(record, dict):
        base["reason"] = "no account snapshot on disk"
        return base
    if record.get("available") is False:
        base["reason"] = record.get("reason") or "account snapshot marked unavailable"
        return base
    as_of = record.get("as_of") or record.get("time")
    stamp = _parse_ts(as_of)
    now_ts = _parse_ts(now)
    if stamp is None or now_ts is None:
        base["reason"] = "account snapshot has no usable as_of"
        return base
    age = (now_ts - stamp).total_seconds() / 60.0
    if age < 0:
        base["reason"] = f"account snapshot dated {as_of} is in the future of {now}"
        return base
    base["available"] = True
    base["as_of"] = as_of
    base["age_minutes"] = round(age, 2)
    base["equity"] = _num(record.get("equity"))
    base["balance"] = _num(record.get("balance"))
    base["day_pnl_pct"] = _num(record.get("day_pnl_pct"))
    base["drawdown_pct"] = _num(record.get("drawdown_pct"))
    base["margin_level_pct"] = _num(record.get("margin_level_pct"))
    if isinstance(record.get("connected"), bool):
        base["connected"] = record["connected"]
    base["fresh"] = age <= limits["max_account_age_minutes"]
    if not base["fresh"]:
        base["reason"] = (
            f"account snapshot stale: {base['age_minutes']} min > "
            f"{limits['max_account_age_minutes']} min"
        )
    return base


def recon_context(record, as_of, limits):
    base = {
        "available": False,
        "fresh": False,
        "as_of": None,
        "status": None,
        "mismatch_count": None,
        "mismatch": None,
        "reason": None,
    }
    if not isinstance(record, dict):
        base["reason"] = "no reconciliation record"
        return base
    if record.get("available") is False:
        base["reason"] = record.get("reason") or "reconciliation record unavailable"
        return base
    record_date = record.get("as_of") or record.get("date")
    left, right = _parse_day(record_date), _parse_day(as_of)
    if left is None or right is None:
        base["reason"] = "reconciliation record has no usable as_of"
        return base
    age = (right - left).days
    if age < 0 or age > limits["max_record_age_days"]:
        base["reason"] = f"reconciliation record dated {record_date} is stale or future as of {as_of}"
        return base
    status = record.get("status")
    mismatch_count = _num(record.get("mismatch_count"))
    if mismatch_count is None and isinstance(record.get("mismatches"), list):
        mismatch_count = float(len(record["mismatches"]))
    matched = record.get("matched")
    if matched is not None and not isinstance(matched, bool):
        matched = None
    recognized = (
        mismatch_count is not None
        or matched is not None
        or (isinstance(status, str) and status.lower() in MISMATCH_STATUSES + CLEAN_STATUSES)
    )
    if not recognized:
        base["reason"] = "reconciliation record has no recognizable mismatch fields"
        return base
    if mismatch_count is not None:
        mismatch = mismatch_count > 0
    elif matched is not None:
        mismatch = not matched
    else:
        mismatch = status.lower() in MISMATCH_STATUSES
    if isinstance(status, str) and status.lower() in MISMATCH_STATUSES:
        mismatch = True
    base.update(
        {
            "available": True,
            "fresh": True,
            "as_of": record_date,
            "status": status,
            "mismatch_count": int(mismatch_count) if mismatch_count is not None else None,
            "mismatch": mismatch,
        }
    )
    return base


def margin_context(margin_record, account, as_of, limits):
    base = {
        "available": False,
        "source": None,
        "as_of": None,
        "margin_level_pct": None,
        "reason": None,
    }
    if isinstance(margin_record, dict) and margin_record.get("available") is not False:
        record_date = margin_record.get("as_of") or margin_record.get("date")
        left, right = _parse_day(record_date), _parse_day(as_of)
        level = _num(margin_record.get("margin_level_pct"))
        if left is not None and right is not None and 0 <= (right - left).days <= limits["max_record_age_days"]:
            if level is not None:
                base.update(
                    {
                        "available": True,
                        "source": "08.02 margin record",
                        "as_of": record_date,
                        "margin_level_pct": level,
                    }
                )
                return base
        elif left is not None:
            base["reason"] = f"margin record dated {record_date} is stale or future as of {as_of}"
        else:
            base["reason"] = "margin record has no usable as_of"
    if account.get("available") and account.get("fresh") and account.get("margin_level_pct") is not None:
        base.update(
            {
                "available": True,
                "source": "account snapshot",
                "as_of": account.get("as_of"),
                "margin_level_pct": account["margin_level_pct"],
                "reason": None,
            }
        )
        return base
    if base["reason"] is None:
        base["reason"] = "no margin level on disk (08.02 margin record or account snapshot)"
    return base


def pretrade_context(pretrade_records):
    records = [record for record in (pretrade_records or []) if isinstance(record, dict)]
    base = {
        "available": bool(records),
        "records": len(records),
        "broker_rejects": 0,
        "reject_codes": [],
        "reason": None,
    }
    if not records:
        base["reason"] = "no pretrade records for this date"
        return base
    codes = []
    for record in records:
        if record.get("verdict") != "rejected" and record.get("status") != "rejected":
            continue
        reason_codes = [str(code) for code in (record.get("reason_codes") or [])]
        matched = [code for code in reason_codes if code in BROKER_REJECT_CODES]
        if matched:
            codes.extend(matched)
    base["broker_rejects"] = len(codes)
    base["reject_codes"] = sorted(set(codes))
    return base


def trigger_contexts(
    *,
    as_of,
    now,
    account=None,
    recon=None,
    margin=None,
    pretrade_records=None,
    spec=None,
    limits=None,
):
    spec = spec or KillSwitchSpec()
    limits = limits or effective_limits(None, spec)
    acc = account_context(account, now, limits)
    return {
        "account": acc,
        "reconciliation": recon_context(recon, as_of, limits),
        "margin": margin_context(margin, acc, as_of, limits),
        "pretrade": pretrade_context(pretrade_records),
    }


def _row(name, status, value, threshold, detail):
    return {
        "name": name,
        "status": status,
        "value": value,
        "threshold": threshold,
        "detail": detail,
    }


def evaluate_triggers(contexts, limits, spec):
    """Evaluate every trigger in priority order. unavailable never becomes breach."""
    acc = contexts["account"]
    rec = contexts["reconciliation"]
    mar = contexts["margin"]
    pre = contexts["pretrade"]
    rows = {}

    daily_limit = limits["daily_loss_limit_pct"]
    if not acc["available"]:
        rows["daily_loss"] = _row("daily_loss", "unavailable", None, -daily_limit, acc["reason"])
    elif not acc["fresh"]:
        rows["daily_loss"] = _row("daily_loss", "unavailable", None, -daily_limit, acc["reason"])
    elif acc["day_pnl_pct"] is None:
        rows["daily_loss"] = _row("daily_loss", "unavailable", None, -daily_limit, "day_pnl_pct missing")
    else:
        value = acc["day_pnl_pct"]
        breach = value <= -daily_limit
        rows["daily_loss"] = _row(
            "daily_loss",
            "breach" if breach else "ok",
            value,
            -daily_limit,
            f"day_pnl_pct {value} {'<=' if breach else '>'} -{daily_limit}",
        )

    drawdown_limit = limits["max_drawdown_pct"]
    if not acc["available"] or not acc["fresh"]:
        rows["drawdown"] = _row("drawdown", "unavailable", None, drawdown_limit, acc["reason"] or "account not fresh")
    elif acc["drawdown_pct"] is None:
        rows["drawdown"] = _row("drawdown", "unavailable", None, drawdown_limit, "drawdown_pct missing")
    else:
        value = acc["drawdown_pct"]
        breach = value >= drawdown_limit
        rows["drawdown"] = _row(
            "drawdown",
            "breach" if breach else "ok",
            value,
            drawdown_limit,
            f"drawdown_pct {value} {'>=' if breach else '<'} {drawdown_limit}",
        )

    margin_limit = limits["margin_level_min_pct"]
    if not mar["available"]:
        rows["margin_level"] = _row("margin_level", "unavailable", None, margin_limit, mar["reason"])
    else:
        value = mar["margin_level_pct"]
        breach = value <= margin_limit
        rows["margin_level"] = _row(
            "margin_level",
            "breach" if breach else "ok",
            value,
            margin_limit,
            f"margin_level_pct {value} {'<=' if breach else '>'} {margin_limit} ({mar['source']})",
        )

    if not rec["available"]:
        rows["reconciliation_mismatch"] = _row(
            "reconciliation_mismatch", "unavailable", None, 0, rec["reason"]
        )
    else:
        count = rec["mismatch_count"]
        rows["reconciliation_mismatch"] = _row(
            "reconciliation_mismatch",
            "breach" if rec["mismatch"] else "ok",
            count if count is not None else (1 if rec["mismatch"] else 0),
            0,
            f"recon status {rec['status']} mismatch_count {count} mismatch {rec['mismatch']}",
        )

    if not acc["available"]:
        rows["broker_unavailable"] = _row("broker_unavailable", "unavailable", None, None, acc["reason"])
    else:
        reasons = []
        if not acc["fresh"]:
            reasons.append(acc["reason"])
        if acc["connected"] is False:
            reasons.append("broker connected=false")
        if reasons:
            rows["broker_unavailable"] = _row(
                "broker_unavailable", "breach", acc["age_minutes"], limits["max_account_age_minutes"], "; ".join(reasons)
            )
        else:
            rows["broker_unavailable"] = _row(
                "broker_unavailable",
                "ok",
                acc["age_minutes"],
                limits["max_account_age_minutes"],
                f"account snapshot fresh ({acc['age_minutes']} min)",
            )

    reject_limit = limits["max_broker_rejects"]
    if not pre["available"]:
        rows["broker_rejects"] = _row("broker_rejects", "unavailable", None, reject_limit, pre["reason"])
    else:
        count = pre["broker_rejects"]
        breach = count >= reject_limit
        rows["broker_rejects"] = _row(
            "broker_rejects",
            "breach" if breach else "ok",
            count,
            reject_limit,
            f"{count} broker reject(s) in {pre['records']} pretrade record(s) {'>=' if breach else '<'} {reject_limit}",
        )

    return [rows[name] for name in spec.trigger_priority if name in rows]


def state_digest(payload):
    body = {
        key: value
        for key, value in payload.items()
        if key not in ("digest", "schema", "schema_version")
    }
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _manual_key(record):
    if record.get("id") is not None:
        return f"id:{record['id']}"
    return f"{record.get('action')}:{record.get('at')}:{record.get('actor')}"


def _is_human(actor, prefix):
    return isinstance(actor, str) and actor.startswith(prefix) and len(actor) > len(prefix)


def _event(ts, kind, actor, payload):
    return {"ts": ts, "type": kind, "actor": actor, "payload": payload}


def kill_switch_state(
    *,
    as_of,
    now,
    previous=None,
    manual=None,
    account=None,
    recon=None,
    margin=None,
    pretrade_records=None,
    policy=None,
    spec=None,
):
    """Compute the next state payload plus audit events.

    previous  validated prior state payload (digest verified) or None
    manual    parsed state/kill_switch_manual.json or None
    returns   (state_payload, audit_events)
    """
    spec = spec or KillSwitchSpec()
    limits = effective_limits(policy, spec)
    if previous is not None:
        if not isinstance(previous, dict) or state_digest(previous) != previous.get("digest"):
            raise ValueError("previous kill switch state failed digest verification")
        armed = previous.get("armed") is True
        state = {
            "armed": armed,
            "trigger": previous.get("trigger"),
            "actor": previous.get("actor"),
            "reason": previous.get("reason"),
            "armed_at": previous.get("armed_at"),
            "disarmed_at": previous.get("disarmed_at"),
            "sequence": int(previous.get("sequence") or 0),
            "last_manual": previous.get("last_manual"),
        }
    else:
        state = {
            "armed": False,
            "trigger": None,
            "actor": "service:kill_switch",
            "reason": None,
            "armed_at": None,
            "disarmed_at": None,
            "sequence": 0,
            "last_manual": None,
        }

    events = []

    if isinstance(manual, dict) and manual:
        action = manual.get("action")
        actor = manual.get("actor")
        at = manual.get("at") or now
        reason = manual.get("reason")
        key = _manual_key(manual)
        last_key = _manual_key(state["last_manual"]) if isinstance(state["last_manual"], dict) else None
        if key == last_key:
            pass
        elif action not in ("arm", "disarm"):
            events.append(
                _event(at, "kill_switch_request_rejected", actor or "unknown",
                       {"action": action, "reason": "unknown manual action"})
            )
            state["last_manual"] = {"key": key, "action": action, "actor": actor, "at": at}
        elif not _is_human(actor, spec.manual_actor_prefix):
            kind = "kill_switch_disarm_rejected" if action == "disarm" else "kill_switch_request_rejected"
            events.append(
                _event(at, kind, actor or "unknown",
                       {"action": action, "reason": "actor is not human:<id>; only a person can change the kill switch"})
            )
            state["last_manual"] = {"key": key, "action": action, "actor": actor, "at": at}
        elif action == "arm":
            if not state["armed"]:
                state.update(
                    {
                        "armed": True,
                        "trigger": "manual",
                        "actor": actor,
                        "reason": reason or "manual kill switch arm",
                        "armed_at": at,
                        "disarmed_at": None,
                        "sequence": state["sequence"] + 1,
                    }
                )
                events.append(
                    _event(at, "kill_switch_armed", actor,
                           {"mode": "manual", "trigger": "manual", "reason": reason or "manual kill switch arm"})
                )
            state["last_manual"] = {"key": key, "action": action, "actor": actor, "at": at}
        else:
            if state["armed"]:
                prev_trigger = state["trigger"]
                state.update(
                    {
                        "armed": False,
                        "trigger": None,
                        "actor": actor,
                        "reason": reason or "manual kill switch disarm",
                        "armed_at": None,
                        "disarmed_at": at,
                        "sequence": state["sequence"] + 1,
                    }
                )
                events.append(
                    _event(at, "kill_switch_disarmed", actor,
                           {"previous_trigger": prev_trigger, "reason": reason or "manual kill switch disarm"})
                )
            state["last_manual"] = {"key": key, "action": action, "actor": actor, "at": at}

    contexts = trigger_contexts(
        as_of=as_of,
        now=now,
        account=account,
        recon=recon,
        margin=margin,
        pretrade_records=pretrade_records,
        spec=spec,
        limits=limits,
    )
    checks = evaluate_triggers(contexts, limits, spec)
    breaches = [row for row in checks if row["status"] == "breach"]
    unverified = [row["name"] for row in checks if row["status"] == "unavailable"]

    if not state["armed"] and breaches:
        first = breaches[0]
        state.update(
            {
                "armed": True,
                "trigger": first["name"],
                "actor": "service:kill_switch",
                "reason": f"auto trip: {first['name']} — {first['detail']}",
                "armed_at": now,
                "disarmed_at": None,
                "sequence": state["sequence"] + 1,
            }
        )
        events.append(
            _event(now, "kill_switch_armed", "service:kill_switch",
                   {"mode": "auto", "trigger": first["name"], "breaches": breaches})
        )

    if not state["armed"]:
        suffix = f"; unverified triggers: {', '.join(unverified)}" if unverified else ""
        state["reason"] = f"clear: no manual arm and no automatic trigger breached{suffix}"

    acc = contexts["account"]
    rec = contexts["reconciliation"]
    mar = contexts["margin"]
    pre = contexts["pretrade"]

    payload = {
        "as_of": as_of,
        "available": True,
        "status": "armed" if state["armed"] else "clear",
        "armed": state["armed"],
        "trigger": state["trigger"],
        "actor": state["actor"],
        "reason": state["reason"],
        "armed_at": state["armed_at"],
        "disarmed_at": state["disarmed_at"],
        "unverified_triggers": unverified,
        "sequence": state["sequence"],
        "cancel_open_orders": state["armed"],
        "cancel_signal": {
            "requested": state["armed"],
            "scope": "all_open_orders",
            "simulated_in_paper": True,
            "reason": state["reason"],
        },
        "last_manual": state["last_manual"],
        "triggers": checks,
        "inputs": {
            "account": {
                "available": acc["available"],
                "fresh": acc["fresh"],
                "as_of": acc["as_of"],
                "age_minutes": acc["age_minutes"],
                "reason": acc["reason"],
            },
            "reconciliation": {
                "available": rec["available"],
                "fresh": rec["fresh"],
                "as_of": rec["as_of"],
                "status": rec["status"],
                "mismatch": rec["mismatch"],
                "reason": rec["reason"],
            },
            "margin": {
                "available": mar["available"],
                "source": mar["source"],
                "as_of": mar["as_of"],
                "reason": mar["reason"],
            },
            "pretrade": {
                "available": pre["available"],
                "records": pre["records"],
                "broker_rejects": pre["broker_rejects"],
                "reason": pre["reason"],
            },
            "policy": {
                "available": isinstance(policy, dict) and isinstance(policy.get("policy"), dict),
                "digest": limits["policy_digest"],
            },
        },
        "spec": {
            "trigger_priority": list(spec.trigger_priority),
            "manual_actor_prefix": spec.manual_actor_prefix,
            "thresholds": {
                key: limits[key]
                for key in (
                    "daily_loss_limit_pct",
                    "max_drawdown_pct",
                    "margin_level_min_pct",
                    "max_account_age_minutes",
                    "max_record_age_days",
                    "max_broker_rejects",
                )
            },
            "thresholds_source": limits["source"],
            "policy_digest": limits["policy_digest"],
            "status_values": ["clear", "armed", "unavailable"],
            "state_path": "state/kill_switch.json",
            "manual_path": "state/kill_switch_manual.json",
            "audit_path": "audit/<yyyy-mm>.jsonl",
        },
        "limits": dict(LIMITS),
    }
    payload["digest"] = state_digest(payload)
    return payload, events


def _unavailable(reason):
    return {
        "available": False,
        "armed": None,
        "status": "unavailable",
        "blocked": True,
        "trigger": None,
        "actor": None,
        "sequence": None,
        "digest": None,
        "as_of": None,
        "cancel_open_orders": False,
        "reason": reason,
    }


def read_state(path):
    """Consumer read contract. Missing / corrupt / tampered -> unavailable + blocked."""
    path = Path(path)
    if not path.exists():
        return _unavailable("kill switch state file missing")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _unavailable(f"kill switch state unreadable: {exc}")
    if not isinstance(record, dict):
        return _unavailable("kill switch state is not a JSON object")
    missing = [key for key in REQUIRED_STATE_KEYS if key not in record]
    if missing:
        return _unavailable(f"kill switch state missing keys: {missing}")
    if record.get("available") is not True or not isinstance(record.get("armed"), bool):
        return _unavailable("kill switch state not available or armed is not boolean")
    if state_digest(record) != record.get("digest"):
        return _unavailable("kill switch state digest mismatch (corrupt or tampered)")
    return {
        "available": True,
        "armed": record["armed"],
        "status": "armed" if record["armed"] else "clear",
        "blocked": record["armed"],
        "trigger": record.get("trigger"),
        "actor": record.get("actor"),
        "sequence": record.get("sequence"),
        "digest": record.get("digest"),
        "as_of": record.get("as_of"),
        "cancel_open_orders": bool(record.get("cancel_open_orders", record["armed"])),
        "reason": None,
    }


def trading_allowed(path):
    """(allowed, reason_code, state) for order paths — fail-closed."""
    state = read_state(path)
    if not state["available"]:
        return False, "kill_switch_unavailable", state
    if state["armed"]:
        return False, "kill_switch_armed", state
    return True, None, state


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _audit_tail(path):
    if not path.exists():
        return 0, "genesis"
    last = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            last = line
    if last is None:
        return 0, "genesis"
    record = json.loads(last)
    return int(record.get("seq") or 0), str(record.get("hash") or "genesis")


def append_audit(path, events, mode="paper"):
    """Append audit events in the 08.10 line shape with a sha256 hash chain."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    seq, prev_hash = _audit_tail(path)
    written = []
    with path.open("a", encoding="utf-8") as handle:
        for event in events:
            seq += 1
            line = {
                "event_id": f"ks-{seq:06d}",
                "ts": event["ts"],
                "seq": seq,
                "type": event["type"],
                "actor": event["actor"],
                "mode": mode,
                "payload": event.get("payload") or {},
                "prev_hash": prev_hash,
            }
            line["hash"] = hashlib.sha256((prev_hash + _canonical(line)).encode("utf-8")).hexdigest()
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
            prev_hash = line["hash"]
            written.append(line)
    return written


def verify_audit(path):
    """Check the local hash chain; returns (ok, lines, problem)."""
    events = []
    path = Path(path)
    if not path.exists():
        return True, events, None
    prev = "genesis"
    expected_seq = 0
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as exc:
            return False, events, f"line {number}: unreadable ({exc})"
        body = {key: value for key, value in record.items() if key != "hash"}
        expected_hash = hashlib.sha256((prev + _canonical(body)).encode("utf-8")).hexdigest()
        if record.get("prev_hash") != prev:
            return False, events, f"line {number}: prev_hash does not match"
        if record.get("hash") != expected_hash:
            return False, events, f"line {number}: hash does not match"
        expected_seq += 1
        if record.get("seq") != expected_seq:
            return False, events, f"line {number}: seq gap"
        prev = record["hash"]
        events.append(record)
    return True, events, None
