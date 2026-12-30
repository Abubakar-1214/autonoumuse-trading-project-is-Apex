"""08.09 Mode gate — paper -> micro-live -> live, staged promotion, fail-closed.

Contract: apex/08_risk_execution/09_mode_gate/CONTEXT.md

Yeh gate tay karta hai ke is waqt order kis mode mein jaayega (paper / micro_live /
live) aur live send ki ijazat hai ya nahi. Default `paper` hai; mode record missing ya
corrupt ho to bhi `paper` — live kabhi default nahi.

    mode record   missing/corrupt -> paper
    arm           mode != paper -> armed_by insaan + digest match + armed_at fresh
    live checks   kill switch clear, order request, HITL confirmation digest match,
                  validated strategy + intent propose, broker trade_allowed,
                  account/margin fresh, micro_live lot cap
    live_allowed  mode in (micro_live, live) AND har check pass; koi bhi unavailable
                  -> false (fail-closed)
    promotion     paper -> micro_live: >= min_paper_trades + reconciliation clean +
                  0 kill-switch trips; micro_live -> live: >= 100 live trades manual
                  approval ke baad + reconciliation clean + account/margin verified;
                  evidence missing -> promotion_unavailable

Pure Python, zero LLM. Koi bhi check yahan LLM se badal nahi sakta.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

PAPER = "paper"
MICRO_LIVE = "micro_live"
LIVE = "live"
MODES = (PAPER, MICRO_LIVE, LIVE)
LIVE_MODES = (MICRO_LIVE, LIVE)
NEXT_STAGE = {PAPER: MICRO_LIVE, MICRO_LIVE: LIVE, LIVE: None}

# Actor ids jo insaan nahi hain — arm/confirmation inhe reject karta hai.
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
_BOUNDARY = (":", "/", "@", "-", "_", ".", " ")

ARM_FIELDS = ("mode", "armed_by", "armed_at", "reason", "max_lots_micro_live")

REASON_CODES = (
    "mode_missing_default_paper",
    "mode_paper",
    "mode_not_armed",
    "mode_arm_stale",
    "arm_digest_mismatch",
    "arm_actor_not_human",
    "kill_switch_armed",
    "kill_switch_unavailable",
    "order_request_missing",
    "confirmation_missing",
    "confirmation_not_approved",
    "confirmation_digest_mismatch",
    "confirmation_expired",
    "confirmation_actor_not_human",
    "no_validated_strategy",
    "intent_not_propose",
    "broker_trade_not_allowed",
    "broker_status_unavailable",
    "account_unavailable",
    "margin_unavailable",
    "lot_cap_exceeded",
    "promotion_unavailable",
    "insufficient_paper_trades",
    "insufficient_live_trades",
    "reconciliation_not_clean",
    "kill_switch_trips_in_window",
    "already_live",
)

LIMITS = {
    "default_paper": "mode record missing/corrupt -> paper; live kabhi default nahi",
    "fail_closed": "koi bhi live check unavailable (kill switch, confirmation, broker flag, account, margin) -> live_allowed false",
    "human_arm_only": "arm record armed_by insaan; llm/agent/auto/system ids reject; arm digest tamper -> invalid",
    "arm_freshness": "armed_at <= now aur now - armed_at <= arm_ttl_hours (default 24h)",
    "promotion_needs_evidence": "paper->micro_live >= min_paper_trades + reconciliation clean + 0 kill-switch trips; micro_live->live >= min_live_trades + reconciliation clean + account/margin verified; evidence missing -> promotion_unavailable",
    "manual_approval": "pehle manual_approval_trades live trades par HITL confirmation; count unknown -> manual_approval_required true",
    "lot_cap_micro_live": "micro_live mein order lots <= max_lots_micro_live (arm override ya policy default); live mein cap policy-level par nahi",
    "no_look_ahead": "sirf <= as_of records; arm future timestamp invalid; confirmation/terminal/account freshness enforced",
    "gate_is_not_order": "yeh gate verdict hai; 01 pre-trade risk aur 04 routing apne checks rakhte hain aur ise bypass nahi karte",
    "promotion_is_evidence": "promotion eligibility sirf evidence haqeeqat batati hai; mode badalne ke liye insaan ka arm record chahiye",
}


@dataclass(frozen=True)
class ModeGateSpec:
    arm_ttl_hours: float = 24.0
    confirmation_ttl_minutes: float = 15.0
    max_terminal_age_hours: float = 24.0
    max_account_age_days: int = 1
    manual_approval_trades: int = 100
    max_lots_micro_live: float = 0.01
    min_paper_trades: int = 20
    min_live_trades: int = 100
    promotion_window_days: int = 30
    max_kill_switch_trips: int = 0
    require_reconciliation_clean: bool = True
    require_validated_strategy: bool = True

    def to_dict(self):
        return {
            "arm_ttl_hours": self.arm_ttl_hours,
            "confirmation_ttl_minutes": self.confirmation_ttl_minutes,
            "max_terminal_age_hours": self.max_terminal_age_hours,
            "max_account_age_days": self.max_account_age_days,
            "manual_approval_trades": self.manual_approval_trades,
            "max_lots_micro_live": self.max_lots_micro_live,
            "min_paper_trades": self.min_paper_trades,
            "min_live_trades": self.min_live_trades,
            "promotion_window_days": self.promotion_window_days,
            "max_kill_switch_trips": self.max_kill_switch_trips,
            "require_reconciliation_clean": self.require_reconciliation_clean,
            "require_validated_strategy": self.require_validated_strategy,
            "modes": list(MODES),
            "default_mode": PAPER,
            "fail_closed": True,
            "arm_requires_human": True,
            "promotion": {stage: nxt for stage, nxt in NEXT_STAGE.items()},
            "arm_digest": "sha256[:16] over canonical {mode, armed_by, armed_at, reason, max_lots_micro_live}",
        }


def _parse_ts(value):
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _now(as_of):
    """Evaluation instant. A bare date means end of that UTC day."""
    if not isinstance(as_of, str):
        return None
    parsed = _parse_ts(as_of)
    if parsed is None:
        return None
    if "T" not in as_of and " " not in as_of:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return parsed


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _count(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def is_human_actor(actor):
    """Insaan id: non-empty string, llm/agent/auto/system/bot/strategy ids nahi."""
    if not isinstance(actor, str):
        return False
    text = actor.strip().lower()
    if not text:
        return False
    for word in NON_HUMAN_ACTORS:
        if text == word:
            return False
        if text.startswith(word) and len(text) > len(word) and text[len(word)] in _BOUNDARY:
            return False
    return True


def _digest(payload):
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def arm_digest(arm):
    body = {key: arm.get(key) for key in ARM_FIELDS}
    return _digest(body)


def make_arm(mode, armed_by, armed_at, reason="", max_lots_micro_live=None, spec=None):
    """Build a human arm record with a tamper-evident digest. Raises on invalid input."""
    spec = spec or ModeGateSpec()
    if mode not in LIVE_MODES:
        raise ValueError(f"arm mode must be {MICRO_LIVE!r} or {LIVE!r}, got {mode!r}")
    if not is_human_actor(armed_by):
        raise ValueError("arm requires a human actor; llm/agent/system ids are rejected")
    if _parse_ts(armed_at) is None:
        raise ValueError("armed_at must be an ISO-8601 timestamp")
    lots = spec.max_lots_micro_live if max_lots_micro_live is None else float(max_lots_micro_live)
    if lots <= 0:
        raise ValueError("max_lots_micro_live must be > 0")
    arm = {
        "mode": mode,
        "armed_by": armed_by.strip(),
        "armed_at": str(armed_at),
        "reason": str(reason or ""),
        "max_lots_micro_live": lots,
    }
    arm["digest"] = arm_digest(arm)
    return arm


def _arm_check(mode, arm, now, spec):
    if mode == PAPER:
        return False, "mode_not_armed", "paper mode — koi live arm nahi"
    if not isinstance(arm, dict):
        return False, "mode_not_armed", f"mode {mode!r} ke liye arm block maujood nahi"
    if not is_human_actor(arm.get("armed_by")):
        return False, "arm_actor_not_human", f"armed_by={arm.get('armed_by')!r} insaan nahi"
    if arm.get("digest") != arm_digest(arm):
        return False, "arm_digest_mismatch", "arm digest recompute se match nahi karta"
    if arm.get("mode") != mode:
        return False, "mode_not_armed", f"arm mode {arm.get('mode')!r} record mode {mode!r} se match nahi"
    armed_at = _parse_ts(arm.get("armed_at"))
    if armed_at is None:
        return False, "mode_not_armed", "armed_at timestamp missing/invalid"
    if now is None:
        return False, "mode_arm_stale", "as_of timestamp invalid — freshness verify nahi hui"
    if armed_at > now:
        return False, "mode_not_armed", "armed_at as_of se aage hai (future arm)"
    age_hours = (now - armed_at).total_seconds() / 3600.0
    if age_hours > spec.arm_ttl_hours:
        return False, "mode_arm_stale", f"arm {age_hours:.1f}h purana, TTL {spec.arm_ttl_hours}h"
    return True, None, f"armed_by {arm.get('armed_by')} at {arm.get('armed_at')} ({age_hours:.1f}h)"


def _kill_check(kill_switch):
    if not isinstance(kill_switch, dict):
        return False, "kill_switch_unavailable", "kill switch state missing"
    if kill_switch.get("available") is False or kill_switch.get("status") == "unavailable":
        return False, "kill_switch_unavailable", "kill switch state unavailable"
    armed = kill_switch.get("armed")
    status = kill_switch.get("status")
    if armed is True or status == "armed":
        return False, "kill_switch_armed", f"kill switch armed (trigger={kill_switch.get('trigger')!r})"
    if armed is False or status == "clear":
        return True, None, f"kill switch clear (status={status!r}, armed={armed!r})"
    return False, "kill_switch_unavailable", "kill switch armed flag missing"


def _confirmation_check(confirmation, order_digest, now, spec):
    if not isinstance(confirmation, dict):
        return False, "confirmation_missing", "HITL confirmation record maujood nahi"
    if confirmation.get("decision") != "approve":
        return False, "confirmation_not_approved", f"decision={confirmation.get('decision')!r}"
    if not is_human_actor(confirmation.get("confirmed_by")):
        return False, "confirmation_actor_not_human", f"confirmed_by={confirmation.get('confirmed_by')!r}"
    if not isinstance(order_digest, str) or not order_digest:
        return False, "confirmation_digest_mismatch", "order digest maujood nahi — match verify nahi hua"
    if confirmation.get("order_digest") != order_digest:
        return False, "confirmation_digest_mismatch", "confirmation order_digest order se match nahi"
    confirmed_at = _parse_ts(confirmation.get("confirmed_at"))
    expires_at = _parse_ts(confirmation.get("expires_at"))
    if expires_at is None and confirmed_at is not None:
        expires_at = confirmed_at + timedelta(minutes=spec.confirmation_ttl_minutes)
    if expires_at is None:
        return False, "confirmation_missing", "confirmation ka koi valid timestamp nahi"
    if now is None:
        return False, "confirmation_expired", "as_of invalid — expiry verify nahi hui"
    if confirmed_at is not None and confirmed_at > now:
        return False, "confirmation_expired", "confirmed_at as_of se aage hai"
    if now > expires_at:
        return False, "confirmation_expired", f"expired at {expires_at.isoformat()}"
    return True, None, f"confirmed_by {confirmation.get('confirmed_by')} expires {expires_at.isoformat()}"


def library_context(library):
    """Validated-strategy evidence from 07.04 library index."""
    if not isinstance(library, dict):
        return {"available": False, "library_state": None, "validated": None, "active": None, "total": None}
    state = library.get("library_state")
    counts = library.get("counts") if isinstance(library.get("counts"), dict) else {}
    validation = library.get("validation") if isinstance(library.get("validation"), dict) else {}
    validated_ids = validation.get("validated_ids")
    validated = len(validated_ids) if isinstance(validated_ids, list) else None
    if validated is None:
        registered = library.get("registered")
        if isinstance(registered, dict) and isinstance(registered.get("by_status"), dict):
            validated = _count(registered["by_status"].get("validated"))
    if validated is None:
        validated = _count(counts.get("active"))
    active = _count(counts.get("active"))
    total = _count(library.get("total"))
    known = state is not None or validated is not None
    return {
        "available": bool(known),
        "library_state": state,
        "validated": validated,
        "active": active,
        "total": total,
    }


def library_valid(lib):
    if not isinstance(lib, dict) or not lib.get("available"):
        return False
    if lib.get("library_state") in (None, "empty"):
        return False
    return (lib.get("validated") or 0) > 0


def _broker_check(broker_status, now, spec):
    if not isinstance(broker_status, dict):
        return False, "broker_status_unavailable", "broker/terminal trade_allowed status nahi mila"
    if broker_status.get("trade_allowed") is not True:
        return False, "broker_trade_not_allowed", f"trade_allowed={broker_status.get('trade_allowed')!r}"
    observed_at = _parse_ts(broker_status.get("observed_at"))
    if observed_at is None:
        return False, "broker_status_unavailable", "trade_allowed ka observed_at missing/invalid"
    if now is None:
        return False, "broker_status_unavailable", "as_of invalid — freshness verify nahi hui"
    age_hours = (now - observed_at).total_seconds() / 3600.0
    if age_hours < 0:
        return False, "broker_status_unavailable", "observed_at as_of se aage hai"
    if age_hours > spec.max_terminal_age_hours:
        return False, "broker_status_unavailable", f"status {age_hours:.1f}h purani, TTL {spec.max_terminal_age_hours}h"
    return True, None, f"trade_allowed true, observed {observed_at.isoformat()}"


def _snapshot_fresh(record, now, max_age_days):
    """(fresh, ts_or_none). Missing/stale/future timestamp -> not fresh."""
    if now is None:
        return False
    as_of = _parse_ts(record.get("as_of"))
    if as_of is None:
        return False
    age_days = (now - as_of).total_seconds() / 86400.0
    if age_days < 0 or age_days > max_age_days:
        return False
    return True


def _account_check(account, now, spec):
    if not isinstance(account, dict) or account.get("available") is not True:
        return False, "account_unavailable", "account equity snapshot available nahi"
    equity = _number(account.get("equity"))
    if equity is None or equity <= 0:
        return False, "account_unavailable", "equity missing ya <= 0"
    if not _snapshot_fresh(account, now, spec.max_account_age_days):
        return False, "account_unavailable", f"account snapshot stale/missing as_of (as_of={account.get('as_of')!r})"
    return True, None, f"equity {equity} as_of {account.get('as_of')}"


def _margin_check(margin, now, spec):
    if not isinstance(margin, dict) or margin.get("available") is not True:
        return False, "margin_unavailable", "margin snapshot available nahi"
    if not _snapshot_fresh(margin, now, spec.max_account_age_days):
        return False, "margin_unavailable", f"margin snapshot stale/missing as_of (as_of={margin.get('as_of')!r})"
    return True, None, f"margin snapshot as_of {margin.get('as_of')}"


def promotion_block(mode, evidence, lib, account, margin, now, spec):
    """Deterministic promotion evidence: is the NEXT stage's preconditions met?"""
    ev = evidence if isinstance(evidence, dict) else {}
    next_stage = NEXT_STAGE.get(mode)
    block = {
        "stage": mode,
        "next": next_stage,
        "eligible": False,
        "complete": next_stage is None,
        "evidence_available": ev.get("available") is True,
        "blockers": [],
        "required": {},
        "observed": {},
    }
    if next_stage is None:
        block["blockers"] = ["already_live"]
        return block

    blockers = []

    def add(code):
        if code not in blockers:
            blockers.append(code)

    paper_trades = _count(ev.get("paper_trades"))
    live_trades = _count(ev.get("live_trades"))
    trips = _count(ev.get("kill_switch_trips"))
    recon_clean = ev.get("reconciliation_clean")

    if next_stage == MICRO_LIVE:
        block["required"] = {
            "min_paper_trades": spec.min_paper_trades,
            "max_kill_switch_trips": spec.max_kill_switch_trips,
            "reconciliation_clean": spec.require_reconciliation_clean,
            "validated_strategy": spec.require_validated_strategy,
        }
        block["observed"] = {
            "paper_trades": paper_trades,
            "kill_switch_trips": trips,
            "reconciliation_clean": recon_clean,
        }
        if ev.get("available") is not True or paper_trades is None:
            add("promotion_unavailable")
        elif paper_trades < spec.min_paper_trades:
            add("insufficient_paper_trades")
    else:
        block["required"] = {
            "min_live_trades": spec.min_live_trades,
            "manual_approval_trades": spec.manual_approval_trades,
            "max_kill_switch_trips": spec.max_kill_switch_trips,
            "reconciliation_clean": spec.require_reconciliation_clean,
            "account_verified": True,
            "margin_verified": True,
            "validated_strategy": spec.require_validated_strategy,
        }
        block["observed"] = {
            "live_trades": live_trades,
            "kill_switch_trips": trips,
            "reconciliation_clean": recon_clean,
        }
        if ev.get("available") is not True or live_trades is None:
            add("promotion_unavailable")
        elif live_trades < spec.min_live_trades:
            add("insufficient_live_trades")

    if spec.require_reconciliation_clean:
        if recon_clean is True:
            pass
        elif recon_clean is False:
            add("reconciliation_not_clean")
        else:
            add("promotion_unavailable")

    if trips is None:
        add("promotion_unavailable")
    elif trips > spec.max_kill_switch_trips:
        add("kill_switch_trips_in_window")

    if spec.require_validated_strategy and not library_valid(lib):
        add("no_validated_strategy")

    if next_stage == LIVE:
        account_ok, account_reason, _ = _account_check(account, now, spec)
        if not account_ok:
            add("account_unavailable")
        margin_ok, margin_reason, _ = _margin_check(margin, now, spec)
        if not margin_ok:
            add("margin_unavailable")

    block["blockers"] = blockers
    block["eligible"] = not blockers
    return block


def gate_state(
    as_of,
    *,
    mode_record=None,
    arm=None,
    request=None,
    confirmation=None,
    kill_switch=None,
    library=None,
    broker_status=None,
    account=None,
    margin=None,
    evidence=None,
    spec=None,
):
    """Evaluate the mode gate. Returns the apex.mode.gate/v1 payload (unstamped)."""
    spec = spec or ModeGateSpec()
    now = _now(as_of)
    checks = []
    reasons = []

    def add_check(name, passed, reason, detail):
        checks.append(
            {
                "name": name,
                "passed": bool(passed),
                "reason": None if passed else reason,
                "detail": detail,
            }
        )
        if not passed and reason and reason not in reasons:
            reasons.append(reason)

    def add_reason(code):
        if code and code not in reasons:
            reasons.append(code)

    record = mode_record if isinstance(mode_record, dict) else None
    mode_present = record is not None
    mode = PAPER
    if mode_present and record.get("mode") in MODES:
        mode = record["mode"]
    elif mode_present:
        mode = PAPER
    if not mode_present:
        add_reason("mode_missing_default_paper")
    elif mode == PAPER:
        add_reason("mode_paper")

    active_arm = arm if isinstance(arm, dict) else (record.get("arm") if record else None)
    if not isinstance(active_arm, dict):
        active_arm = None

    req = request if isinstance(request, dict) else None
    order_digest = req.get("order_digest") if req else None
    lots = _number(req.get("lots")) if req else None
    intent_decision = req.get("intent_decision") if req else None
    request_ok = req is not None and isinstance(order_digest, str) and bool(order_digest) and lots is not None

    arm_ok, arm_reason, arm_detail = _arm_check(mode, active_arm, now, spec)
    add_check("arm_human_fresh", arm_ok, arm_reason, arm_detail)

    ks_ok, ks_reason, ks_detail = _kill_check(kill_switch)
    add_check("kill_switch_clear", ks_ok, ks_reason, ks_detail)

    add_check(
        "order_request",
        request_ok,
        "order_request_missing",
        f"order {order_digest} lots {lots}" if request_ok else "order digest + lots ke bagair live send verify nahi hota",
    )

    conf_ok, conf_reason, conf_detail = _confirmation_check(
        confirmation, order_digest if request_ok else None, now, spec
    )
    add_check("hitl_confirmation", conf_ok, conf_reason, conf_detail)

    lib = library_context(library)
    val_ok = library_valid(lib)
    add_check(
        "validated_strategy",
        val_ok,
        "no_validated_strategy",
        f"library_state={lib['library_state']} validated={lib['validated']}",
    )

    intent_ok = intent_decision == "propose"
    add_check(
        "intent_propose",
        intent_ok,
        "intent_not_propose",
        f"intent_decision={intent_decision!r}",
    )

    broker_ok, broker_reason, broker_detail = _broker_check(broker_status, now, spec)
    add_check("broker_trade_allowed", broker_ok, broker_reason, broker_detail)

    acc_ok, acc_reason, acc_detail = _account_check(account, now, spec)
    add_check("account_fresh", acc_ok, acc_reason, acc_detail)

    mar_ok, mar_reason, mar_detail = _margin_check(margin, now, spec)
    add_check("margin_fresh", mar_ok, mar_reason, mar_detail)

    cap = spec.max_lots_micro_live
    if isinstance(active_arm, dict):
        arm_cap = _number(active_arm.get("max_lots_micro_live"))
        if arm_cap is not None and arm_cap > 0:
            cap = arm_cap
    if lots is None or lots <= 0:
        lot_ok, lot_reason, lot_detail = False, "lot_cap_exceeded", "order lots missing/<= 0"
    elif mode == MICRO_LIVE:
        lot_ok = lots <= cap
        lot_reason = None if lot_ok else "lot_cap_exceeded"
        lot_detail = f"lots {lots} vs micro_live cap {cap}"
    else:
        lot_ok, lot_reason, lot_detail = True, None, f"lots {lots} (micro_live cap {cap} is mode par lagu nahi)"
    add_check("lot_cap", lot_ok, lot_reason, lot_detail)

    live_allowed = mode in LIVE_MODES and all(check["passed"] for check in checks)

    ev = evidence if isinstance(evidence, dict) else {}
    paper_trades = _count(ev.get("paper_trades"))
    live_trades = _count(ev.get("live_trades"))
    trips = _count(ev.get("kill_switch_trips"))
    manual_required = True if live_trades is None else live_trades < spec.manual_approval_trades
    counters = {
        "evidence_available": ev.get("available") is True,
        "paper_trades": paper_trades,
        "live_trades_completed": live_trades,
        "kill_switch_trips": trips,
        "reconciliation_clean": ev.get("reconciliation_clean"),
        "manual_approval_required": manual_required,
        "manual_approval_remaining": None
        if live_trades is None
        else max(0, spec.manual_approval_trades - live_trades),
    }

    promotion = promotion_block(mode, ev, lib, account, margin, now, spec)
    if "promotion_unavailable" in promotion["blockers"]:
        add_reason("promotion_unavailable")

    arm_out = {
        "armed": bool(arm_ok),
        "mode": active_arm.get("mode") if active_arm else None,
        "armed_by": active_arm.get("armed_by") if active_arm else None,
        "armed_at": active_arm.get("armed_at") if active_arm else None,
        "reason": active_arm.get("reason") if active_arm else None,
        "max_lots_micro_live": active_arm.get("max_lots_micro_live")
        if active_arm and active_arm.get("max_lots_micro_live") is not None
        else spec.max_lots_micro_live,
        "digest": active_arm.get("digest") if active_arm else None,
    }

    evidence_out = {
        "kill_switch": None
        if not isinstance(kill_switch, dict)
        else {
            "armed": kill_switch.get("armed"),
            "status": kill_switch.get("status"),
            "trigger": kill_switch.get("trigger"),
        },
        "library": lib,
        "broker": None
        if not isinstance(broker_status, dict)
        else {
            "trade_allowed": broker_status.get("trade_allowed"),
            "observed_at": broker_status.get("observed_at"),
            "source": broker_status.get("source"),
        },
        "account": None
        if not isinstance(account, dict)
        else {"available": account.get("available"), "equity": account.get("equity"), "as_of": account.get("as_of")},
        "margin": None
        if not isinstance(margin, dict)
        else {"available": margin.get("available"), "as_of": margin.get("as_of")},
        "promotion": {
            "available": ev.get("available") is True,
            "paper_trades": paper_trades,
            "live_trades": live_trades,
            "kill_switch_trips": trips,
            "reconciliation_clean": ev.get("reconciliation_clean"),
        },
    }

    return {
        "as_of": str(as_of),
        "available": True,
        "mode": mode,
        "mode_record_present": mode_present,
        "live_allowed": bool(live_allowed),
        "manual_approval_required": bool(manual_required),
        "arm": arm_out,
        "request": None
        if req is None
        else {"order_digest": order_digest, "lots": lots, "intent_decision": intent_decision},
        "checks": checks,
        "reason_codes": reasons,
        "counters": counters,
        "promotion": promotion,
        "evidence": evidence_out,
        "policy": spec.to_dict(),
        "spec": {
            "reason_codes": list(REASON_CODES),
            "checks": [check["name"] for check in checks],
            "default_mode": PAPER,
            "modes": list(MODES),
            "live_modes": list(LIVE_MODES),
            "next_stage": {stage: nxt for stage, nxt in NEXT_STAGE.items()},
            "gate_order": [
                "mode",
                "arm_human_fresh",
                "kill_switch_clear",
                "order_request",
                "hitl_confirmation",
                "validated_strategy",
                "intent_propose",
                "broker_trade_allowed",
                "account_fresh",
                "margin_fresh",
                "lot_cap",
            ],
            "owner": "08.09 mode_gate",
            "consumers": ["08.01", "08.04", "08.10"],
        },
        "limits": dict(LIMITS),
    }
