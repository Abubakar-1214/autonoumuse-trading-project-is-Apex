"""Order routing — the only door from Layer 08 to the broker (08.04).

Contract: apex/08_risk_execution/04_order_routing/CONTEXT.md

Pure Python, zero LLM, deterministic, fail-closed. An order plan built by 08.03
is routed only when every gate is satisfied, in a fixed order, and every gate is
re-evaluated on every attempt (a failure never short-circuits the rest):

    order plan (planned, fresh) -> 08.01 pre-trade approved/resized with the same
    lots -> 08.08 kill switch clear -> 08.09 mode gate allows -> HITL human
    confirmation pinned to the plan digest and unexpired -> broker config symbol
    + lots in bounds -> fresh quote -> spread within policy -> slippage within
    policy -> not already routed -> (live) broker trade_allowed + bridge ready

Paper mode never calls the broker: the result is a simulated fill at the quote's
ask (long) / bid (short). Live modes call `order_send` only after the gate says
`live_allowed` and the confirmation matches the exact order digest. Every
attempt is written to the 08.10 audit ledger through an injected callback; if
that write fails before a send, the send does not happen.

The confirmation record (`confirmations/<order_id>.json`) is made by a person:

    record = make_confirmation(order_digest, confirmed_by="abubakar", confirmed_at=...)

`confirmed_by` must be a human actor id — llm/agent/auto/system ids are refused.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone

UTC = timezone.utc

PAPER = "paper"
MICRO_LIVE = "micro_live"
LIVE = "live"
MODES = (PAPER, MICRO_LIVE, LIVE)
LIVE_MODES = (MICRO_LIVE, LIVE)

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)

STATUSES = ("simulated", "sent", "rejected", "blocked")

# MQL5 ORDER_TYPE enum values carried in the broker request.
ORDER_TYPE_BUY = 0
ORDER_TYPE_SELL = 1
TRADE_ACTION_DEAL = 1
ORDER_TIME_GTC = 0

CONFIRMATION_DECISIONS = ("approve", "reject")

CHECK_ORDER = (
    "order_plan",
    "plan_freshness",
    "pretrade_verdict",
    "kill_switch",
    "mode_gate",
    "confirmation",
    "broker_config",
    "quote",
    "slippage",
    "spread",
    "idempotency",
    "broker_status",
    "broker_bridge",
)

REASON_PRIORITY = (
    "plan_missing",
    "plan_not_planned",
    "plan_invalid",
    "plan_stale",
    "plan_future",
    "pretrade_missing",
    "pretrade_not_approved",
    "pretrade_order_mismatch",
    "lot_mismatch",
    "kill_switch_unavailable",
    "kill_switch_armed",
    "kill_switch_cancel_signal",
    "mode_gate_live_not_allowed",
    "confirmation_missing",
    "confirmation_not_approved",
    "confirmation_actor_not_human",
    "confirmation_digest_mismatch",
    "confirmation_tampered",
    "confirmation_expired",
    "broker_config_unavailable",
    "broker_symbol_mismatch",
    "lots_out_of_bounds",
    "quote_unavailable",
    "quote_invalid",
    "quote_stale",
    "spread_too_wide",
    "slippage_exceeded",
    "duplicate_routing",
    "broker_trade_not_allowed",
    "broker_unavailable",
    "audit_unavailable",
    "broker_rejected",
    "broker_timeout",
)

SUCCESS_RETCODES = (10008, 10009, 10010)  # PLACED / DONE / DONE_PARTIAL
TIMEOUT_RETCODES = (10012,)
TRADE_DISABLED_RETCODES = (10017, 10026, 10027)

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

CONFIRMATION_HASH_FIELDS = (
    "order_id",
    "order_digest",
    "confirmed_by",
    "confirmed_at",
    "expires_at",
    "decision",
    "note",
    "mode",
)

LIMITS = {
    "pure_python_zero_llm": "routing and the MT5 bridge are plain deterministic Python; no LLM can confirm, raise a limit or send an order",
    "single_door": "this component is the only path from Layer 08 to the broker; 08.01/08.03 never send",
    "fail_closed": "any gate that cannot be verified is unavailable and blocks the order; unavailable never passes",
    "all_checks_run": "every gate runs on each attempt in a fixed order; the first failure does not short-circuit the rest",
    "human_confirmation": "a confirmation record with a human confirmed_by, decision approve, digest pinned to the plan digest and unexpired is required in paper and live",
    "confirmation_digest": "confirmation digest = sha256[:16] over canonical {order_id, order_digest, confirmed_by, confirmed_at, expires_at, decision, note, mode}; tamper fails",
    "paper_first": "paper mode never calls the broker; the fill is simulated from a fresh quote (long ask / short bid) and tagged mode paper",
    "live_gate": "live modes require the 08.09 gate verdict live_allowed true for exactly this order digest, kill switch clear, broker trade_allowed and bridge ready",
    "digest_pinned_order": "order_digest is the 08.03 plan digest; a changed plan no longer matches the confirmation",
    "pre_trade_binding": "routed lots must equal the 08.01 approved_lots; a resized/rejected verdict blocks",
    "no_invented_fill": "no quote -> no simulated fill and no live send; a price is never invented",
    "idempotency": "a plan already routed as sent/simulated cannot be routed again (duplicate_routing)",
    "audit_before_send": "the send_attempt event is appended to the 08.10 ledger before any broker call; an audit write failure blocks the send",
    "no_look_ahead": "only the 08.03 plan dated on or before as_of is used; stale or future plans are refused",
    "slippage_and_spread": "max slippage (plan entry vs live side price) and max spread (quote bid/ask) are policy caps; breach blocks",
    "broker_symbol": "the broker symbol comes from the plan + broker config; the canonical symbol never reaches the broker",
}


@dataclass(frozen=True)
class RoutingPolicy:
    version: str = "order_routing_v1"
    confirmation_ttl_minutes: float = 15.0
    max_quote_age_seconds: float = 60.0
    max_plan_age_days: int = 1
    max_slippage_bps: float = 10.0
    max_spread_bps: float = 2.5
    magic: int = 80404
    type_filling: int = 1  # ORDER_FILLING_IOC
    deviation_points: int = 20
    success_retcodes: tuple = SUCCESS_RETCODES

    def to_dict(self):
        return {
            "version": self.version,
            "confirmation_ttl_minutes": self.confirmation_ttl_minutes,
            "max_quote_age_seconds": self.max_quote_age_seconds,
            "max_plan_age_days": self.max_plan_age_days,
            "max_slippage_bps": self.max_slippage_bps,
            "max_spread_bps": self.max_spread_bps,
            "magic": self.magic,
            "type_filling": self.type_filling,
            "deviation_points": self.deviation_points,
            "success_retcodes": list(self.success_retcodes),
        }

    def digest(self):
        return _digest(self.to_dict())


@dataclass(frozen=True)
class RoutingSpec:
    check_order: tuple = CHECK_ORDER
    reason_priority: tuple = REASON_PRIORITY
    statuses: tuple = STATUSES
    modes: tuple = MODES
    long_side: str = LONG
    short_side: str = SHORT
    status_simulated: str = "simulated"
    status_sent: str = "sent"
    status_rejected: str = "rejected"
    status_blocked: str = "blocked"

    def to_dict(self):
        return {
            "check_order": list(self.check_order),
            "reason_priority": list(self.reason_priority),
            "statuses": list(self.statuses),
            "modes": list(self.modes),
            "long_side": self.long_side,
            "short_side": self.short_side,
            "fill_basis_paper": "simulated_quote",
            "fill_basis_live": "broker_deal",
            "owner": "08.04 order_routing",
            "writes": ["confirmations/<order_id>.json", "routing/<date>/<order_id>.json"],
            "consumers": ["08.05", "08.06", "08.10"],
        }


# --------------------------------------------------------------------- helpers


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _digest(payload):
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    try:
        return datetime.fromisoformat(str(value)[:10]).date()
    except ValueError:
        return None


def _moment(day, at):
    parsed = _parse_dt(at)
    if parsed is not None:
        return parsed
    d = _date(day)
    if d is None:
        raise ValueError(f"invalid as_of date {day!r}")
    return datetime(d.year, d.month, d.day, 12, 0, tzinfo=UTC)


def _iso_z(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _price(value):
    if isinstance(value, dict):
        for key in ("price", "level", "value"):
            number = _num(value.get(key))
            if number is not None:
                return number
        return None
    return _num(value)


def _round(value, digits=6):
    return None if value is None else round(float(value), digits)


def is_human_actor(actor):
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


def _reason_sort(codes, priority):
    order_of = {code: index for index, code in enumerate(priority)}
    unique = []
    for code in codes:
        if code and code not in unique:
            unique.append(code)
    unique.sort(key=lambda item: (order_of.get(item, len(order_of)), item))
    return unique


def _row(name, status, reason=None, detail=None, value=None):
    return {
        "name": name,
        "status": status,
        "reason": reason,
        "detail": detail,
        "value": value,
    }


def plan_digest(plan):
    """The 08.03 plan digest that pins a confirmation (fallback: recompute)."""
    if not isinstance(plan, dict):
        return None
    digest = plan.get("digest")
    if isinstance(digest, str) and digest:
        return digest
    body = {key: value for key, value in plan.items() if key != "digest"}
    return _digest(body) if body else None


# --------------------------------------------------------------- confirmation


def confirmation_digest(confirmation):
    body = {}
    for key in CONFIRMATION_HASH_FIELDS:
        body[key] = confirmation.get(key) if isinstance(confirmation, dict) else None
    return _digest(body)


def make_confirmation(
    order_digest,
    confirmed_by,
    confirmed_at,
    decision="approve",
    expires_at=None,
    note="",
    mode=None,
    order_id=None,
    spec=None,
):
    """Build a human HITL confirmation record with a tamper-evident digest."""
    policy = RoutingPolicy()
    if not isinstance(order_digest, str) or not order_digest.strip():
        raise ValueError("confirmation requires the order digest")
    if decision not in CONFIRMATION_DECISIONS:
        raise ValueError(f"decision must be one of {CONFIRMATION_DECISIONS}, got {decision!r}")
    if not is_human_actor(confirmed_by):
        raise ValueError("HITL confirmation requires a human confirmed_by; llm/agent/system ids are rejected")
    stamp = _parse_dt(confirmed_at)
    if stamp is None:
        raise ValueError("confirmed_at must be an ISO-8601 timestamp")
    if expires_at is None:
        expires = stamp.timestamp() + policy.confirmation_ttl_minutes * 60.0
        expires_dt = datetime.fromtimestamp(expires, UTC)
        expires_text = _iso_z(expires_dt)
    else:
        expires_dt = _parse_dt(expires_at)
        if expires_dt is None:
            raise ValueError("expires_at must be an ISO-8601 timestamp")
        expires_text = _iso_z(expires_dt)
    confirmation = {
        "order_id": order_id,
        "order_digest": order_digest.strip(),
        "confirmed_by": confirmed_by.strip(),
        "confirmed_at": _iso_z(stamp),
        "expires_at": expires_text,
        "decision": decision,
        "note": str(note or ""),
        "mode": mode,
    }
    confirmation["digest"] = confirmation_digest(confirmation)
    confirmation["spec"] = spec.to_dict() if spec is not None else {"ttl_minutes": policy.confirmation_ttl_minutes}
    return confirmation


def check_confirmation(confirmation, order_digest, now, policy):
    """(ok, reason, detail) for a HITL confirmation against the order digest."""
    if not isinstance(confirmation, dict):
        return False, "confirmation_missing", "HITL confirmation record maujood nahi"
    stored = confirmation.get("digest")
    if isinstance(stored, str) and stored and stored != confirmation_digest(confirmation):
        return False, "confirmation_tampered", "confirmation digest recompute se match nahi karta"
    if confirmation.get("decision") != "approve":
        return False, "confirmation_not_approved", f"decision={confirmation.get('decision')!r}"
    if not is_human_actor(confirmation.get("confirmed_by")):
        return False, "confirmation_actor_not_human", f"confirmed_by={confirmation.get('confirmed_by')!r} insaan nahi"
    if not isinstance(order_digest, str) or not order_digest:
        return False, "confirmation_digest_mismatch", "order digest maujood nahi — match verify nahi hua"
    if confirmation.get("order_digest") != order_digest:
        return False, "confirmation_digest_mismatch", "confirmation order_digest plan digest se match nahi"
    confirmed_at = _parse_dt(confirmation.get("confirmed_at"))
    expires_at = _parse_dt(confirmation.get("expires_at"))
    if expires_at is None and confirmed_at is not None:
        expires_at = datetime.fromtimestamp(
            confirmed_at.timestamp() + policy.confirmation_ttl_minutes * 60.0, UTC
        )
    if expires_at is None:
        return False, "confirmation_missing", "confirmation ka koi valid timestamp nahi"
    if now is None:
        return False, "confirmation_expired", "as_of invalid — expiry verify nahi hui"
    if confirmed_at is None:
        return False, "confirmation_missing", "confirmed_at missing/invalid"
    if confirmed_at > now:
        return False, "confirmation_expired", "confirmed_at as_of se aage hai"
    if now > expires_at:
        return False, "confirmation_expired", f"expired at {expires_at.isoformat()}"
    return True, None, f"confirmed_by {confirmation.get('confirmed_by')} expires {expires_at.isoformat()}"


# --------------------------------------------------------------- plan helpers


def _plan_block(plan):
    """(ok, reason, detail) — the plan is a planned, complete 08.03 order."""
    if not isinstance(plan, dict) or not plan:
        return False, "plan_missing", "08.03 order plan maujood nahi"
    if plan.get("available") is False:
        return False, "plan_not_planned", "order plan available false"
    if plan.get("status") != "planned":
        return False, "plan_not_planned", f"plan status={plan.get('status')!r}, planned chahiye"
    side = plan.get("side")
    lots = _num(plan.get("lots"))
    entry = _price(plan.get("entry"))
    stop = _price(plan.get("stop"))
    symbol = plan.get("broker_symbol")
    if (
        side not in SIDES
        or lots is None
        or lots <= 0
        or entry is None
        or entry <= 0
        or stop is None
        or stop <= 0
        or not isinstance(symbol, str)
        or not symbol
    ):
        return False, "plan_invalid", "plan mein side/lots/entry/stop/broker_symbol adhoora hai"
    return True, None, f"{side} {lots} lots {symbol} entry {entry} stop {stop}"


def _plan_freshness(plan, day, moment, policy):
    if not isinstance(plan, dict):
        return False, "plan_missing", "plan date verify nahi ho sakti"
    plan_day = _date(plan.get("as_of"))
    ref_day = _date(day)
    if plan_day is None or ref_day is None:
        return False, "plan_stale", "plan as_of unparseable"
    if plan_day > ref_day:
        return False, "plan_future", f"plan dated {plan_day} is after {ref_day}"
    age = (ref_day - plan_day).days
    if age > policy.max_plan_age_days:
        return False, "plan_stale", f"plan dated {plan_day} is {age} days old (max {policy.max_plan_age_days})"
    return True, None, f"plan dated {plan_day} ({age} days old)"


def _pretrade_block(pre_trade, order_id, plan_lots):
    if not isinstance(pre_trade, dict):
        return False, "pretrade_missing", "08.01 pre-trade verdict maujood nahi"
    if pre_trade.get("available") is False or pre_trade.get("status") not in (None, "evaluated"):
        return False, "pretrade_not_approved", f"pretrade status={pre_trade.get('status')!r}"
    verdict = pre_trade.get("verdict")
    if verdict not in ("approved", "resized"):
        return False, "pretrade_not_approved", f"pretrade verdict={verdict!r}"
    if pre_trade.get("order_id") != order_id:
        return False, "pretrade_order_mismatch", f"pretrade order_id {pre_trade.get('order_id')!r} != {order_id!r}"
    approved_lots = _num(pre_trade.get("approved_lots"))
    if plan_lots is None or approved_lots is None or abs(approved_lots - plan_lots) > 1e-9:
        return False, "lot_mismatch", f"approved_lots {approved_lots} != plan lots {plan_lots}"
    return True, None, f"verdict {verdict}, approved_lots {approved_lots}"


def _kill_switch_block(kill_switch):
    if not isinstance(kill_switch, dict):
        return False, "kill_switch_unavailable", "kill switch state missing"
    if kill_switch.get("available") is False or kill_switch.get("status") == "unavailable":
        return False, "kill_switch_unavailable", "kill switch state unavailable"
    if kill_switch.get("armed") is True or kill_switch.get("status") == "armed":
        return False, "kill_switch_armed", f"kill switch armed (trigger={kill_switch.get('trigger')!r})"
    if kill_switch.get("cancel_open_orders") is True:
        return False, "kill_switch_cancel_signal", "kill switch cancel signal active"
    if kill_switch.get("armed") is False or kill_switch.get("status") == "clear":
        return True, None, f"kill switch clear (status={kill_switch.get('status')!r}, armed={kill_switch.get('armed')!r})"
    return False, "kill_switch_unavailable", "kill switch armed flag missing"


def _mode_block(mode_state, order_digest):
    """(mode, ok, reason, detail) — paper always allowed; live needs a live_allowed verdict."""
    if not isinstance(mode_state, dict):
        return PAPER, True, None, "mode record missing — default paper, broker call nahi"
    mode = mode_state.get("mode") if mode_state.get("mode") in MODES else PAPER
    if mode == PAPER:
        return mode, True, None, "paper mode — broker call nahi, simulated fill"
    if mode_state.get("live_allowed") is not True:
        reasons = mode_state.get("reason_codes") or []
        return mode, False, "mode_gate_live_not_allowed", f"live_allowed false; gate reasons {list(reasons)[:6]}"
    arm = mode_state.get("arm") if isinstance(mode_state.get("arm"), dict) else {}
    if arm.get("armed") is not True:
        return mode, False, "mode_gate_live_not_allowed", "mode arm not armed"
    request = mode_state.get("request") if isinstance(mode_state.get("request"), dict) else {}
    if request.get("order_digest") != order_digest:
        return mode, False, "mode_gate_live_not_allowed", "live_allowed verdict is not for this order digest"
    return mode, True, None, f"mode {mode}, live_allowed for digest {order_digest}"


def _broker_status_block(mode_state, mode):
    if mode == PAPER:
        return True, None, "not applicable in paper mode", "skip"
    checks = mode_state.get("checks") if isinstance(mode_state, dict) else None
    if isinstance(checks, list):
        for check in checks:
            if isinstance(check, dict) and check.get("name") == "broker_trade_allowed":
                if check.get("passed") is True:
                    return True, None, check.get("detail") or "broker trade_allowed true", "pass"
                return False, "broker_trade_not_allowed", check.get("detail") or "broker trade_allowed false", "fail"
    evidence = mode_state.get("evidence") if isinstance(mode_state, dict) else None
    broker = evidence.get("broker") if isinstance(evidence, dict) else None
    if isinstance(broker, dict) and broker.get("trade_allowed") is True:
        return True, None, "broker trade_allowed true (gate evidence)", "pass"
    return False, "broker_trade_not_allowed", "broker trade_allowed verified nahi hua", "unavailable"


def _broker_config_block(plan, broker_config, side, lots):
    if not isinstance(broker_config, dict):
        return False, "broker_config_unavailable", "broker config missing"
    symbols = broker_config.get("symbols")
    instrument = plan.get("instrument")
    spec = symbols.get(instrument) if isinstance(symbols, dict) else None
    if not isinstance(spec, dict):
        return False, "broker_config_unavailable", f"broker config mein {instrument!r} symbol nahi"
    expected_symbol = spec.get("broker_symbol")
    if not isinstance(expected_symbol, str) or not expected_symbol or expected_symbol != plan.get("broker_symbol"):
        return False, "broker_symbol_mismatch", f"plan symbol {plan.get('broker_symbol')!r} != broker config {expected_symbol!r}"
    volume_min = _num(spec.get("volume_min"))
    volume_max = _num(spec.get("volume_max"))
    volume_step = _num(spec.get("volume_step"))
    if volume_min is None or volume_max is None or volume_step is None or volume_step <= 0 or lots is None:
        return False, "lots_out_of_bounds", "broker volume limits unusable"
    if lots < volume_min - 1e-9 or lots > volume_max + 1e-9:
        return False, "lots_out_of_bounds", f"lots {lots} outside [{volume_min}, {volume_max}]"
    steps = lots / volume_step
    if abs(steps - round(steps)) > 1e-6:
        return False, "lots_out_of_bounds", f"lots {lots} not on volume_step {volume_step}"
    return True, None, f"{instrument} -> {expected_symbol}, lots {lots} within [{volume_min}, {volume_max}]"


def _quote_block(quote, moment, policy):
    """(quote_ctx, ok, reason, detail)."""
    if not isinstance(quote, dict):
        return {"available": False, "reason": "quote missing"}, False, "quote_unavailable", "live quote maujood nahi — price invent nahi hota"
    bid = _num(quote.get("bid"))
    ask = _num(quote.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return {"available": False, "reason": "quote invalid"}, False, "quote_invalid", f"bid {bid} / ask {ask} invalid"
    raw_time = quote.get("time") if quote.get("time") is not None else (
        quote.get("as_of") if quote.get("as_of") is not None else quote.get("ts")
    )
    ts = _parse_dt(raw_time)
    if ts is None:
        return {"available": False, "reason": "quote timestamp missing"}, False, "quote_stale", "quote time missing/invalid — freshness verify nahi hui"
    age = (moment - ts).total_seconds()
    if age < -1.0:
        return {"available": False, "reason": "quote from the future"}, False, "quote_stale", f"quote timestamp is {-age:.1f}s in the future"
    if age > policy.max_quote_age_seconds:
        return (
            {"available": False, "reason": "quote stale"},
            False,
            "quote_stale",
            f"quote is {age:.1f}s old (max {policy.max_quote_age_seconds}s)",
        )
    mid = (bid + ask) / 2.0
    spread_bps = (ask - bid) / mid * 10000.0 if mid > 0 else None
    ctx = {
        "available": True,
        "bid": bid,
        "ask": ask,
        "time": ts.isoformat(),
        "age_seconds": round(age, 3),
        "spread_bps": _round(spread_bps, 4),
    }
    return ctx, True, None, f"bid {bid} ask {ask} age {age:.1f}s spread {ctx['spread_bps']} bps"


# ------------------------------------------------------------------ audit events


def _attempt_event(record, moment, status, blocked_by, mode):
    digest = _digest(
        {
            "order_id": record.get("order_id"),
            "status": status,
            "mode": mode,
            "blocked_by": blocked_by,
            "order_digest": record.get("order_digest"),
        }
    )
    return {
        "type": "send_attempt",
        "ts": _iso_z(moment),
        "actor": "service:order_routing",
        "mode": mode if mode in MODES else PAPER,
        "order_id": record.get("order_id"),
        "trade_id": None,
        "event_id": f"route-{digest}",
        "payload": {
            "order_id": record.get("order_id"),
            "intent_ref": record.get("intent_ref"),
            "instrument": record.get("instrument"),
            "broker_symbol": record.get("broker_symbol"),
            "status": status,
            "mode": mode,
            "blocked_by": list(blocked_by),
            "order_digest": record.get("order_digest"),
            "confirmation_digest": (record.get("confirmation") or {}).get("digest")
            if isinstance(record.get("confirmation"), dict)
            else None,
            "request": record.get("request"),
            "source": "08_risk_execution/04_order_routing",
        },
    }


def _response_event(record, moment, mode):
    response = record.get("response") if isinstance(record.get("response"), dict) else {}
    digest = _digest(
        {
            "order_id": record.get("order_id"),
            "status": record.get("status"),
            "retcode": response.get("retcode"),
            "fill_id": (record.get("fill_ref") or {}).get("fill_id") if isinstance(record.get("fill_ref"), dict) else None,
        }
    )
    return {
        "type": "broker_response",
        "ts": _iso_z(moment),
        "actor": "service:order_routing",
        "mode": mode if mode in MODES else PAPER,
        "order_id": record.get("order_id"),
        "trade_id": None,
        "event_id": f"resp-{digest}",
        "payload": {
            "order_id": record.get("order_id"),
            "status": record.get("status"),
            "mode": mode,
            "retcode": response.get("retcode"),
            "retcode_text": response.get("retcode_text"),
            "broker_order": response.get("order"),
            "broker_deal": response.get("deal"),
            "simulated": response.get("simulated"),
            "fill_ref": record.get("fill_ref"),
            "source": "08_risk_execution/04_order_routing",
        },
    }


def _audit_call(audit_append, event, errors):
    if audit_append is None:
        return True
    try:
        audit_append(event)
        return True
    except Exception as exc:  # noqa: BLE001 — a ledger failure must not crash routing
        errors.append(f"{event.get('type')}: {exc}")
        return False


# ------------------------------------------------------------------ request build


def build_order_request(plan, mode, side_price, broker_config, policy):
    """MQL5 order_send request for a live market order, with SL/TP and magic."""
    instrument = plan.get("instrument")
    spec = {}
    if isinstance(broker_config, dict) and isinstance(broker_config.get("symbols"), dict):
        spec = broker_config["symbols"].get(instrument) or {}
    point = _num(spec.get("point"))
    if point is None or point <= 0:
        point = 10 ** (-int(spec.get("digits") or 5)) if isinstance(spec.get("digits"), int) else 0.00001
    deviation = int(math.ceil(policy.max_slippage_bps / 10000.0 * side_price / point)) if side_price and point else policy.deviation_points
    if deviation <= 0:
        deviation = policy.deviation_points
    lots = _num(plan.get("lots"))
    stop = _price(plan.get("stop"))
    take_profit = _price(plan.get("take_profit")) or 0.0
    return {
        "action": TRADE_ACTION_DEAL,
        "symbol": plan.get("broker_symbol"),
        "volume": lots,
        "type": ORDER_TYPE_BUY if plan.get("side") == LONG else ORDER_TYPE_SELL,
        "price": side_price,
        "sl": stop,
        "tp": take_profit,
        "deviation": deviation,
        "magic": policy.magic,
        "comment": plan.get("order_id"),
        "type_time": ORDER_TIME_GTC,
        "type_filling": policy.type_filling,
    }


# ------------------------------------------------------------------- evaluation


def _base_record(order_id, instrument, day, moment):
    return {
        "order_id": order_id,
        "intent_ref": None,
        "instrument": instrument,
        "broker_symbol": None,
        "as_of": str(day)[:10],
        "evaluated_at": moment.isoformat(),
        "available": True,
        "status": "blocked",
        "mode": PAPER,
        "blocked_by": [],
        "order_digest": None,
        "confirmation": None,
        "checks": [],
        "request": None,
        "response": None,
        "fill_ref": None,
        "plan": None,
        "inputs": {},
        "audit": {"attempt_event_id": None, "response_event_id": None, "errors": []},
        "spec": None,
        "limits": None,
        "digest": None,
    }


def _finalize(record, spec):
    record["blocked_by"] = _reason_sort(record["blocked_by"], spec.reason_priority)
    record["spec"] = spec.to_dict()
    record["limits"] = dict(LIMITS)
    payload = {key: value for key, value in record.items() if key != "digest"}
    record["digest"] = _digest(payload)
    return record


def route_order(
    plan,
    pre_trade,
    confirmation,
    mode_state,
    kill_switch,
    *,
    quote=None,
    broker_config=None,
    prior_route=None,
    bridge=None,
    audit_append=None,
    as_of=None,
    at=None,
    policy=None,
    spec=None,
):
    """Evaluate and route one 08.03 order plan. Pure aside from the injected audit callback and live bridge."""
    policy = policy or RoutingPolicy()
    spec = spec or RoutingSpec()

    day = str(as_of or (plan.get("as_of") if isinstance(plan, dict) else None) or "")[:10]
    if not day:
        raise ValueError("as_of date is required when the plan has no as_of")
    moment = _moment(day, at)
    moment_iso = _iso_z(moment)

    order_id = None
    if isinstance(plan, dict) and plan.get("order_id"):
        order_id = str(plan["order_id"])
    elif isinstance(pre_trade, dict) and pre_trade.get("order_id"):
        order_id = str(pre_trade["order_id"])
    else:
        order_id = "unknown"
    instrument = None
    if isinstance(plan, dict) and plan.get("instrument"):
        instrument = plan.get("instrument")
    elif isinstance(pre_trade, dict) and pre_trade.get("instrument"):
        instrument = pre_trade.get("instrument")

    record = _base_record(order_id, instrument, day, moment)
    if isinstance(plan, dict):
        record["intent_ref"] = plan.get("intent_ref")
        record["instrument"] = instrument
        record["broker_symbol"] = plan.get("broker_symbol")
        record["plan"] = {
            "order_id": plan.get("order_id"),
            "instrument": plan.get("instrument"),
            "broker_symbol": plan.get("broker_symbol"),
            "as_of": plan.get("as_of"),
            "status": plan.get("status"),
            "side": plan.get("side"),
            "order_type": plan.get("order_type"),
            "lots": plan.get("lots"),
            "entry": _price(plan.get("entry")),
            "stop": _price(plan.get("stop")),
            "take_profit": _price(plan.get("take_profit")),
            "digest": plan_digest(plan),
        }
    order_digest = plan_digest(plan) if isinstance(plan, dict) else None
    record["order_digest"] = order_digest
    lots = _num(plan.get("lots")) if isinstance(plan, dict) else None
    side = plan.get("side") if isinstance(plan, dict) else None
    plan_entry = _price(plan.get("entry")) if isinstance(plan, dict) else None

    checks = []
    blocked = []

    def fail(name, reason, detail, value=None, status="fail"):
        checks.append(_row(name, status, reason, detail, value))
        if reason:
            blocked.append(reason)
        return False

    def ok(name, detail, value=None, status="pass"):
        checks.append(_row(name, status, None, detail, value))
        return True

    # 1. order plan --------------------------------------------------------
    plan_ok, plan_reason, plan_detail = _plan_block(plan)
    if not plan_ok:
        fail("order_plan", plan_reason, plan_detail)
    else:
        ok("order_plan", plan_detail, order_digest)

    # 2. plan freshness ----------------------------------------------------
    fresh_ok, fresh_reason, fresh_detail = _plan_freshness(plan, day, moment, policy)
    if not fresh_ok:
        fail("plan_freshness", fresh_reason, fresh_detail)
    else:
        ok("plan_freshness", fresh_detail)

    # 3. pre-trade verdict ------------------------------------------------
    if not plan_ok:
        checks.append(_row("pretrade_verdict", "skip", None, "plan invalid — pretrade binding verify nahi hui"))
    else:
        pt_ok, pt_reason, pt_detail = _pretrade_block(pre_trade, order_id, lots)
        if not pt_ok:
            fail("pretrade_verdict", pt_reason, pt_detail)
        else:
            ok("pretrade_verdict", pt_detail, _num(pre_trade.get("approved_lots")))

    # 4. kill switch -------------------------------------------------------
    ks_ok, ks_reason, ks_detail = _kill_switch_block(kill_switch)
    if not ks_ok:
        fail("kill_switch", ks_reason, ks_detail)
    else:
        ok("kill_switch", ks_detail)

    # 5. mode gate ---------------------------------------------------------
    mode, mode_ok, mode_reason, mode_detail = _mode_block(mode_state, order_digest)
    record["mode"] = mode
    if not mode_ok:
        fail("mode_gate", mode_reason, mode_detail)
    else:
        ok("mode_gate", mode_detail, mode)

    # 6. HITL confirmation -------------------------------------------------
    conf_ok, conf_reason, conf_detail = check_confirmation(confirmation, order_digest, moment, policy)
    if isinstance(confirmation, dict):
        record["confirmation"] = {
            "order_id": confirmation.get("order_id"),
            "order_digest": confirmation.get("order_digest"),
            "confirmed_by": confirmation.get("confirmed_by"),
            "confirmed_at": confirmation.get("confirmed_at"),
            "expires_at": confirmation.get("expires_at"),
            "decision": confirmation.get("decision"),
            "note": confirmation.get("note"),
            "digest": confirmation.get("digest"),
            "valid": bool(conf_ok),
        }
    if not conf_ok:
        fail("confirmation", conf_reason, conf_detail)
    else:
        ok("confirmation", conf_detail, (confirmation or {}).get("digest"))

    # 7. broker config -----------------------------------------------------
    if not plan_ok:
        checks.append(_row("broker_config", "skip", None, "plan invalid — symbol/lots verify nahi hue"))
        cfg_ok = False
    else:
        cfg_ok, cfg_reason, cfg_detail = _broker_config_block(plan, broker_config, side, lots)
        if not cfg_ok:
            fail("broker_config", cfg_reason, cfg_detail)
        else:
            ok("broker_config", cfg_detail)

    # 8. quote -------------------------------------------------------------
    quote_ctx, quote_ok, quote_reason, quote_detail = _quote_block(quote, moment, policy)
    if not quote_ok:
        fail("quote", quote_reason, quote_detail, status="unavailable")
    else:
        ok("quote", quote_detail, quote_ctx)
    side_price = None
    if quote_ok and side in SIDES:
        side_price = quote_ctx["ask"] if side == LONG else quote_ctx["bid"]

    # 9. slippage ----------------------------------------------------------
    slippage_bps = None
    if not quote_ok or not plan_ok or side_price is None or plan_entry is None:
        checks.append(_row("slippage", "skip", None, "quote ya plan entry missing — slippage verify nahi hua"))
    else:
        slippage_bps = abs(side_price - plan_entry) / plan_entry * 10000.0
        if slippage_bps > policy.max_slippage_bps:
            fail(
                "slippage",
                "slippage_exceeded",
                f"side price {side_price} vs plan entry {plan_entry} = {slippage_bps:.2f} bps (max {policy.max_slippage_bps})",
                _round(slippage_bps, 4),
            )
        else:
            ok("slippage", f"{slippage_bps:.2f} bps <= {policy.max_slippage_bps} bps", _round(slippage_bps, 4))

    # 10. spread -----------------------------------------------------------
    if not quote_ok:
        checks.append(_row("spread", "skip", None, "quote missing — spread verify nahi hua"))
    else:
        spread_bps = quote_ctx.get("spread_bps")
        if spread_bps is None or spread_bps > policy.max_spread_bps:
            fail(
                "spread",
                "spread_too_wide",
                f"spread {spread_bps} bps (max {policy.max_spread_bps})",
                spread_bps,
            )
        else:
            ok("spread", f"{spread_bps} bps <= {policy.max_spread_bps} bps", spread_bps)

    # 11. idempotency ------------------------------------------------------
    prior_status = prior_route.get("status") if isinstance(prior_route, dict) else None
    prior_id = prior_route.get("order_id") if isinstance(prior_route, dict) else None
    if isinstance(prior_route, dict) and prior_status in ("sent", "simulated") and (
        prior_id is None or prior_id == order_id
    ):
        fail(
            "idempotency",
            "duplicate_routing",
            f"order {order_id} already routed (status={prior_status})",
            prior_status,
        )
    else:
        ok(
            "idempotency",
            "no prior sent/simulated route" if not isinstance(prior_route, dict) else f"prior status {prior_status!r}",
        )

    # 12. broker trade_allowed (live) --------------------------------------
    bs_ok, bs_reason, bs_detail, bs_status = _broker_status_block(mode_state, mode)
    if not bs_ok:
        fail("broker_status", bs_reason, bs_detail, status=bs_status if bs_status != "skip" else "unavailable")
    else:
        ok("broker_status", bs_detail, status=bs_status)

    # 13. broker bridge readiness (live) -----------------------------------
    if mode == PAPER:
        checks.append(_row("broker_bridge", "skip", None, "paper mode — broker call nahi"))
    elif bridge is None:
        fail("broker_bridge", "broker_unavailable", "MT5 bridge maujood nahi", status="unavailable")
    else:
        try:
            ready = bridge.ready()
        except Exception as exc:  # noqa: BLE001 — bridge errors fail closed
            ready = (False, str(exc))
        if isinstance(ready, tuple):
            ready_ok, ready_detail = bool(ready[0]), str(ready[1])
        else:
            ready_ok, ready_detail = bool(ready), "bridge ready"
        if not ready_ok:
            fail("broker_bridge", "broker_unavailable", ready_detail or "bridge ready nahi", status="unavailable")
        else:
            ok("broker_bridge", ready_detail or "bridge ready")

    record["checks"] = checks

    # ---------------- blocked path ---------------------------------------
    if blocked:
        record["status"] = "blocked"
        record["blocked_by"] = _reason_sort(blocked, spec.reason_priority)
        event = _attempt_event(record, moment, "blocked", record["blocked_by"], mode)
        if _audit_call(audit_append, event, record["audit"]["errors"]):
            record["audit"]["attempt_event_id"] = event["event_id"]
        record["inputs"] = {
            "plan": {"available": isinstance(plan, dict), "digest": order_digest},
            "pre_trade": {"available": isinstance(pre_trade, dict), "verdict": pre_trade.get("verdict") if isinstance(pre_trade, dict) else None},
            "confirmation": {"available": isinstance(confirmation, dict), "decision": confirmation.get("decision") if isinstance(confirmation, dict) else None},
            "mode_state": {"available": isinstance(mode_state, dict), "mode": mode},
            "kill_switch": {"available": isinstance(kill_switch, dict), "status": kill_switch.get("status") if isinstance(kill_switch, dict) else None},
            "broker_config": {"available": isinstance(broker_config, dict)},
            "quote": quote_ctx,
            "prior_route": {"available": isinstance(prior_route, dict), "status": prior_status},
        }
        return _finalize(record, spec)

    # ---------------- audit before send ----------------------------------
    attempt = _attempt_event(record, moment, "pending", [], mode)
    if not _audit_call(audit_append, attempt, record["audit"]["errors"]):
        record["status"] = "blocked"
        record["blocked_by"] = _reason_sort(["audit_unavailable"], spec.reason_priority)
        record["inputs"] = {
            "plan": {"available": True, "digest": order_digest},
            "confirmation": {"available": True, "decision": "approve"},
            "mode_state": {"available": isinstance(mode_state, dict), "mode": mode},
            "quote": quote_ctx,
            "audit": {"available": False, "errors": record["audit"]["errors"]},
        }
        return _finalize(record, spec)
    record["audit"]["attempt_event_id"] = attempt["event_id"]

    # ---------------- paper simulation -----------------------------------
    if mode == PAPER:
        fill_id = "simfill-" + _digest(
            {
                "order_id": order_id,
                "mode": PAPER,
                "lots": lots,
                "price": side_price,
                "quote_time": quote_ctx.get("time"),
            }
        )
        record["status"] = spec.status_simulated
        record["request"] = {
            "action": "simulate",
            "mode": PAPER,
            "order_id": order_id,
            "instrument": instrument,
            "broker_symbol": plan.get("broker_symbol"),
            "side": side,
            "order_type": "market",
            "volume": lots,
            "price": side_price,
            "stop": _price(plan.get("stop")),
            "take_profit": _price(plan.get("take_profit")),
            "quote_time": quote_ctx.get("time"),
            "broker_called": False,
        }
        record["response"] = {
            "simulated": True,
            "broker_called": False,
            "retcode": None,
            "retcode_text": None,
        }
        record["fill_ref"] = {
            "fill_id": fill_id,
            "mode": PAPER,
            "fill_basis": "simulated_quote",
            "price": side_price,
            "volume": lots,
            "order_id": order_id,
            "broker_symbol": plan.get("broker_symbol"),
            "quote_time": quote_ctx.get("time"),
            "bid": quote_ctx.get("bid"),
            "ask": quote_ctx.get("ask"),
            "spread_bps": quote_ctx.get("spread_bps"),
            "slippage_bps": _round(slippage_bps, 4),
            "broker_deal": None,
            "broker_order": None,
        }
        record["inputs"] = {
            "plan": {"available": True, "digest": order_digest},
            "pre_trade": {"available": True, "verdict": pre_trade.get("verdict"), "approved_lots": _num(pre_trade.get("approved_lots"))},
            "confirmation": {"available": True, "decision": "approve", "digest": (confirmation or {}).get("digest")},
            "mode_state": {"available": isinstance(mode_state, dict), "mode": mode},
            "kill_switch": {"available": isinstance(kill_switch, dict), "status": kill_switch.get("status") if isinstance(kill_switch, dict) else None},
            "broker_config": {"available": isinstance(broker_config, dict)},
            "quote": quote_ctx,
            "prior_route": {"available": isinstance(prior_route, dict), "status": prior_status},
        }
        response_event = _response_event(record, moment, mode)
        if _audit_call(audit_append, response_event, record["audit"]["errors"]):
            record["audit"]["response_event_id"] = response_event["event_id"]
        return _finalize(record, spec)

    # ---------------- live send ------------------------------------------
    request = build_order_request(plan, mode, side_price, broker_config, policy)
    record["request"] = request
    response_event_id = None
    try:
        response = bridge.send_order(request)
    except Exception as exc:  # noqa: BLE001 — a bridge exception is a failed send
        response = {"ok": False, "retcode": None, "unavailable": True, "error": str(exc)}
    if not isinstance(response, dict):
        response = {"ok": False, "retcode": None, "unavailable": True, "error": "order_send returned no result"}
    normalized = {
        "ok": bool(response.get("retcode") in policy.success_retcodes),
        "retcode": response.get("retcode"),
        "retcode_text": response.get("retcode_text"),
        "order": response.get("order"),
        "deal": response.get("deal"),
        "volume": response.get("volume"),
        "price": response.get("price"),
        "comment": response.get("comment"),
        "request_id": response.get("request_id"),
        "unavailable": bool(response.get("unavailable")),
        "error": response.get("error"),
    }
    record["response"] = normalized
    retcode = normalized["retcode"]
    if retcode is None:
        record["status"] = spec.status_rejected
        record["blocked_by"] = ["broker_unavailable"]
    elif retcode in policy.success_retcodes:
        record["status"] = spec.status_sent
        record["fill_ref"] = {
            "fill_id": f"deal-{normalized['deal']}" if normalized.get("deal") else f"order-{normalized.get('order')}",
            "mode": mode,
            "fill_basis": "broker_deal",
            "price": _num(normalized.get("price")),
            "volume": _num(normalized.get("volume")) if normalized.get("volume") is not None else lots,
            "order_id": order_id,
            "broker_symbol": plan.get("broker_symbol"),
            "broker_deal": normalized.get("deal"),
            "broker_order": normalized.get("order"),
            "retcode": retcode,
            "retcode_text": normalized.get("retcode_text"),
        }
    else:
        record["status"] = spec.status_rejected
        reasons = ["broker_rejected"]
        if retcode in TIMEOUT_RETCODES:
            reasons.append("broker_timeout")
        if retcode in TRADE_DISABLED_RETCODES:
            reasons.append("broker_trade_not_allowed")
        record["blocked_by"] = _reason_sort(reasons, spec.reason_priority)
    record["blocked_by"] = _reason_sort(record["blocked_by"], spec.reason_priority)
    record["inputs"] = {
        "plan": {"available": True, "digest": order_digest},
        "pre_trade": {"available": True, "verdict": pre_trade.get("verdict"), "approved_lots": _num(pre_trade.get("approved_lots"))},
        "confirmation": {"available": True, "decision": "approve", "digest": (confirmation or {}).get("digest")},
        "mode_state": {"available": isinstance(mode_state, dict), "mode": mode},
        "kill_switch": {"available": isinstance(kill_switch, dict), "status": kill_switch.get("status") if isinstance(kill_switch, dict) else None},
        "broker_config": {"available": isinstance(broker_config, dict)},
        "quote": quote_ctx,
        "prior_route": {"available": isinstance(prior_route, dict), "status": prior_status},
    }
    response_event = _response_event(record, moment, mode)
    if _audit_call(audit_append, response_event, record["audit"]["errors"]):
        response_event_id = response_event["event_id"]
    record["audit"]["response_event_id"] = response_event_id
    return _finalize(record, spec)
