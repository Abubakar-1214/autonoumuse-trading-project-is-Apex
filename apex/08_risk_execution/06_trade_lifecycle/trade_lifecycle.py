"""Trade lifecycle state machine — canonical order/trade states (08.06).

Contract: apex/08_risk_execution/06_trade_lifecycle/CONTEXT.md

Pure Python, zero LLM, deterministic. Every order and trade moves through one
fixed state table; an event that is not in the table is rejected and the state
is left untouched. The machine is pure: `apply_event(state, event)` never
mutates its input and returns a new state plus one transition record.

    order path   draft -> approved -> confirmed -> submitted -> accepted ->
                 partially_filled -> filled -> open (trade created) -> ...
    reject path  draft -> rejected, confirmed -> failed, submitted ->
                 rejected_by_broker / failed / expired, accepted/partially_filled
                 -> cancelled
    trade path   open -> partially_closed / closing / closed / stopped_out /
                 expired, partially_closed -> closing / closed / stopped_out,
                 closing -> closed

Three rules that never bend:

  * Legal transitions only — the table is fixed; anything else is
    `invalid_transition` and history records the refusal.
  * Idempotent — an event_id (or fill_id) already applied is a duplicate and
    changes nothing; replaying the same stream leaves the state identical.
  * Fail-closed — missing data is `unavailable` / null with a reason, never an
    invented number (account equity is not on disk, so P&L % of equity is null).

Every applied transition produces a `lifecycle_transition` audit event for
08.10 (`audit_events`); the caller appends it before treating the state as
committed.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timezone

UTC = timezone.utc

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)

MODES = ("paper", "micro_live", "live")

KINDS = ("order", "trade")

ORDER_STATES = (
    "draft",
    "approved",
    "rejected",
    "confirmed",
    "submitted",
    "accepted",
    "partially_filled",
    "filled",
    "cancelled",
    "rejected_by_broker",
    "expired",
    "failed",
)

TRADE_STATES = (
    "open",
    "partially_closed",
    "closing",
    "closed",
    "stopped_out",
    "expired",
)

STATES = ORDER_STATES + ("open", "partially_closed", "closing", "closed", "stopped_out")

TRANSITIONS = {
    "draft": ("approved", "rejected"),
    "approved": ("confirmed", "cancelled"),
    "confirmed": ("submitted", "failed"),
    "submitted": ("accepted", "rejected_by_broker", "failed", "expired"),
    "accepted": ("partially_filled", "filled", "cancelled", "expired"),
    "partially_filled": ("partially_filled", "filled", "cancelled"),
    "filled": ("open",),
    "open": ("partially_closed", "closing", "closed", "stopped_out", "expired"),
    "partially_closed": ("partially_closed", "closing", "closed", "stopped_out"),
    "closing": ("closing", "closed"),
    "rejected": (),
    "cancelled": (),
    "rejected_by_broker": (),
    "expired": (),
    "failed": (),
    "closed": (),
    "stopped_out": (),
}

TERMINAL_STATES = (
    "rejected",
    "cancelled",
    "rejected_by_broker",
    "expired",
    "failed",
    "closed",
    "stopped_out",
)

EVENT_TYPES = (
    "order_planned",
    "pretrade_verdict",
    "confirmation",
    "routing",
    "broker_response",
    "fill",
    "cancel",
    "expire",
    "close_request",
    "exit",
    "stop_hit",
)

EVENT_PRIORITY = {
    "order_planned": 0,
    "pretrade_verdict": 1,
    "confirmation": 2,
    "routing": 3,
    "broker_response": 4,
    "fill": 5,
    "close_request": 6,
    "exit": 7,
    "stop_hit": 8,
    "cancel": 9,
    "expire": 10,
}

CAVEATS = {
    "pure_python_zero_llm": "state machine is plain deterministic Python; no LLM builds, edits or advances a trade state",
    "deterministic_table": "allowed transitions are a fixed table; anything else is invalid_transition and the state is not changed",
    "idempotent": "an event_id already applied (or a fill_id already recorded) is a duplicate — no state change",
    "time_from_event": "no wall clock is read; as_of is the ts of the last applied event and events must be non-decreasing in time",
    "fail_closed": "missing data stays unavailable/null with a reason; numbers are never invented",
    "gave_up_state": "a rejected/duplicate/out-of-order event is written to history but never mutates state",
    "partial_fills": "fills accumulate by fill_id; filled only when cumulative lots reach the order lots within tolerance",
    "weighted_avg_entry": "entry price is the lot-weighted average of the order's fills",
    "trade_id_deterministic": "trade_id = trd- + first 16 hex of sha256(order_id); same order always yields the same trade id",
    "pnl_contract_size": "gross P&L = (exit - entry) * lots * contract_size * (+1 long / -1 short); contract_size comes from the broker config",
    "pnl_percent_equity": "equity is not captured on disk — P&L % of equity is null with equity_unavailable; notional % is given instead",
    "fees_unavailable": "commission schedule is not in the broker config; a fee row is null unless the fill/exit reports it",
    "predeclared_rules": "stop hit, expiry and invalidation are fixed predeclared rules; no discretionary hold",
    "audit_hook": "every applied transition yields a lifecycle_transition event for 08.10; a broken ledger blocks the commit",
    "point_in_time": "events are applied in timestamp order; an event earlier than as_of is refused as out_of_order",
}

RULES = (
    "stop_hit",
    "expiry_reached",
    "invalidation_reached",
    "no_discretionary_hold",
)


@dataclass(frozen=True)
class LifecycleSpec:
    version: str = "trade_lifecycle_v1"
    order_states: tuple = ORDER_STATES
    trade_states: tuple = TRADE_STATES
    event_types: tuple = EVENT_TYPES
    terminal_states: tuple = TERMINAL_STATES
    modes: tuple = MODES
    transitions: dict = None
    fill_tolerance_lots: float = 1e-9
    trade_id_prefix: str = "trd-"
    audit_actor: str = "service:trade_lifecycle"
    audit_event_type: str = "lifecycle_transition"

    def __post_init__(self):
        if self.transitions is None:
            object.__setattr__(
                self,
                "transitions",
                {state: tuple(targets) for state, targets in TRANSITIONS.items()},
            )

    def allowed(self, state):
        return self.transitions.get(state, ())

    def is_legal(self, from_state, to_state):
        if from_state is None:
            return to_state == "draft"
        return to_state in self.allowed(from_state)

    def to_dict(self):
        return {
            "version": self.version,
            "order_states": list(self.order_states),
            "trade_states": list(self.trade_states),
            "event_types": list(self.event_types),
            "terminal_states": list(self.terminal_states),
            "modes": list(self.modes),
            "transitions": {state: list(targets) for state, targets in self.transitions.items()},
            "fill_tolerance_lots": self.fill_tolerance_lots,
            "trade_id_prefix": self.trade_id_prefix,
            "audit_actor": self.audit_actor,
            "audit_event_type": self.audit_event_type,
            "event_priority": dict(EVENT_PRIORITY),
            "trade_management_rules": list(RULES),
        }


# --------------------------------------------------------------------- helpers


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _round(value, digits=8):
    return None if value is None else round(float(value), digits)


def _digest(payload):
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _parse_ts(value, end_of_day=False):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        bare = "T" not in text and " " not in text
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                dt = datetime.fromisoformat(text[:10])
                bare = True
            except ValueError:
                return None
        if bare and end_of_day:
            dt = dt.replace(hour=23, minute=59, second=59)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(value, end_of_day=True):
    parsed = _parse_ts(value, end_of_day=end_of_day)
    return _iso(parsed) if parsed is not None else None


def _price_of(value):
    if isinstance(value, dict):
        for key in ("price", "level", "value"):
            num = _num(value.get(key))
            if num is not None:
                return num
        return None
    return _num(value)


def _date(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return date(int(text[:4]), int(text[5:7]), int(text[8:10]))
    except (TypeError, ValueError):
        return None


def _expiry_date(expiry):
    if expiry is None:
        return None
    if isinstance(expiry, dict):
        for key in ("date", "expiry_date", "at"):
            parsed = _date(expiry.get(key))
            if parsed is not None:
                return parsed
        return None
    return _date(expiry)


def contract_size(instrument, broker_config):
    """Contract size from the broker config, else None (fail-closed)."""
    if not isinstance(broker_config, dict):
        return None
    symbols = broker_config.get("symbols")
    if not isinstance(symbols, dict):
        return None
    spec = symbols.get(instrument)
    if not isinstance(spec, dict):
        return None
    size = _num(spec.get("contract_size"))
    return size if size is not None and size > 0 else None


def _quote_currency(broker_config):
    if isinstance(broker_config, dict):
        currency = broker_config.get("account_currency")
        if isinstance(currency, str) and currency.strip():
            return currency.strip()
    return None


def trade_id_for(order_id, spec=None):
    spec = spec or LifecycleSpec()
    if not isinstance(order_id, str) or not order_id.strip():
        return None
    token = hashlib.sha256(order_id.strip().encode("utf-8")).hexdigest()[:16]
    return f"{spec.trade_id_prefix}{token}"


def normalise_event(event, spec=None):
    """(normalised event, error code or None). Unknown fields are kept."""
    spec = spec or LifecycleSpec()
    if not isinstance(event, dict):
        return None, "event_not_object"
    raw = dict(event)
    payload = raw.pop("payload", None)
    if isinstance(payload, dict):
        merged = dict(payload)
        merged.update(raw)
        raw = merged
    kind = raw.get("type")
    if kind not in spec.event_types:
        return None, "unknown_event_type"
    parsed = _parse_ts(raw.get("ts"), end_of_day=True)
    if parsed is None:
        return None, "invalid_ts"
    order_id = raw.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return None, "missing_order_id"
    mode = raw.get("mode") or "paper"
    if mode not in spec.modes:
        return None, "invalid_mode"
    trade_id = raw.get("trade_id")
    if trade_id is not None and not isinstance(trade_id, str):
        return None, "invalid_trade_id"
    norm = dict(raw)
    norm["type"] = kind
    norm["ts"] = _iso(parsed)
    norm["order_id"] = order_id.strip()
    norm["trade_id"] = trade_id.strip() if isinstance(trade_id, str) else None
    norm["mode"] = mode
    event_id = raw.get("event_id")
    if isinstance(event_id, str) and event_id.strip():
        norm["event_id"] = event_id.strip()
    else:
        body = {key: value for key, value in norm.items() if key != "event_id"}
        norm["event_id"] = "ev-" + _digest(body)
    return norm, None


# --------------------------------------------------------------- pure helpers


def stop_hit(direction, stop_price, price):
    """Hard stop: long at/below the stop, short at/above it. None when unknown."""
    stop = _num(stop_price)
    mark = _num(price)
    if stop is None or mark is None or direction not in SIDES:
        return None
    if direction == LONG:
        return mark <= stop
    return mark >= stop


def expiry_reached(expiry, as_of):
    """Expiry date reached (UTC calendar date). None when either is missing."""
    exp = _expiry_date(expiry)
    now = _date(as_of)
    if exp is None or now is None:
        return None
    return now >= exp


def invalidation_reached(direction, entry_price, invalidation, price):
    """Predeclared return threshold: e.g. return_pct -1.0 means -1% against us."""
    entry = _num(entry_price)
    mark = _num(price)
    block = invalidation if isinstance(invalidation, dict) else {}
    threshold = _num(block.get("return_pct"))
    if entry is None or mark is None or threshold is None or entry <= 0 or direction not in SIDES:
        return None
    if direction == LONG:
        return (mark / entry - 1.0) * 100.0 <= threshold
    return (1.0 - mark / entry) * 100.0 <= threshold


def management_status(state, price=None, as_of=None, spec=None):
    """Hard trade-management rules evaluated against a mark price / date."""
    if not isinstance(state, dict) or state.get("trade") is None:
        return {
            "available": False,
            "reason": "no open trade in this state",
            "stop_hit": None,
            "expiry_reached": None,
            "invalidation_reached": None,
            "action": None,
            "rules": list(RULES),
        }
    order = state.get("order") or {}
    direction = order.get("side")
    trade = state.get("trade") or {}
    entry = trade.get("entry_price")
    if isinstance(entry, dict):
        entry = _price_of(entry)
    stop_price = _price_of(order.get("stop"))
    hit = stop_hit(direction, stop_price, price)
    expired = expiry_reached(order.get("expiry"), as_of if as_of is not None else state.get("as_of"))
    invalidated = invalidation_reached(direction, entry, order.get("invalidation"), price)
    if hit is True:
        action = "stop_out"
    elif expired is True:
        action = "expire"
    elif invalidated is True:
        action = "stop_out"
    elif hit is None and expired is None and invalidated is None:
        action = None
    else:
        action = "hold"
    return {
        "available": True,
        "trade_id": state.get("trade_id"),
        "direction": direction,
        "entry_price": _num(entry),
        "stop_price": stop_price,
        "mark_price": _num(price),
        "stop_hit": hit,
        "expiry_reached": expired,
        "invalidation_reached": invalidated,
        "action": action,
        "rules": list(RULES),
    }


# ----------------------------------------------------------- state creation


def _new_state_from_plan(norm, spec):
    """Build the draft order state record from a normalised order_planned event."""
    order_id = norm["order_id"]
    instrument = norm.get("instrument")
    side = norm.get("side") or norm.get("direction")
    lots = _num(norm.get("lots"))
    ts = norm["ts"]
    event_id = norm["event_id"]
    stop_price = _price_of(norm.get("stop"))
    tp_price = _price_of(norm.get("take_profit"))
    entry_block = norm.get("entry")
    if isinstance(entry_block, dict):
        entry = dict(entry_block)
    elif _num(entry_block) is not None:
        entry = {"price": _num(entry_block)}
    else:
        entry = None
    order = {
        "order_id": order_id,
        "intent_ref": norm.get("intent_ref"),
        "instrument": instrument,
        "broker_symbol": norm.get("broker_symbol"),
        "side": side,
        "order_type": norm.get("order_type"),
        "strategy_id": norm.get("strategy_id"),
        "horizon": norm.get("horizon"),
        "lots": _round(lots),
        "original_lots": _round(lots),
        "approved_lots": None,
        "entry": entry,
        "stop": {"price": stop_price} if stop_price is not None else None,
        "take_profit": {"price": tp_price} if tp_price is not None else None,
        "invalidation": norm.get("invalidation"),
        "expiry": norm.get("expiry") if isinstance(norm.get("expiry"), dict) else (
            {"date": norm.get("expiry")} if norm.get("expiry") else None
        ),
        "mode": norm["mode"],
        "digest": norm.get("digest"),
        "fills": [],
        "fill_ids": [],
        "fills_total_lots": 0.0,
        "fills_value": 0.0,
        "avg_fill_price": None,
        "exits": [],
        "exit_ids": [],
    }
    state = {
        "order_id": order_id,
        "trade_id": None,
        "instrument": instrument,
        "as_of": ts,
        "state": "draft",
        "previous_state": None,
        "events": [],
        "order": order,
        "trade": None,
        "history": [],
        "spec": spec.to_dict(),
        "limits": dict(CAVEATS),
    }
    _record(state, norm, None, "draft", "applied", ts=ts)
    state["events"].append({"event_id": event_id, "type": "order_planned", "ts": ts, "from": None, "to": "draft"})
    return state


def _record(state, event, from_state, to_state, status, reason=None, detail=None, ts=None):
    order = state["order"]
    entry = {
        "seq": len(state["history"]) + 1,
        "ts": ts or state["as_of"],
        "event_id": event.get("event_id") if isinstance(event, dict) else None,
        "type": event.get("type") if isinstance(event, dict) else None,
        "from": from_state,
        "to": to_state,
        "status": status,
        "reason": reason,
        "detail": detail,
        "order_id": state["order_id"],
        "trade_id": state["trade_id"],
        "instrument": state["instrument"],
        "mode": order.get("mode") or "paper",
    }
    state["history"].append(entry)
    return entry


def _transition(state, target, norm, spec, detail=None):
    """Apply one table-checked transition; returns the history entry or None."""
    current = state["state"]
    if not spec.is_legal(current, target):
        return None
    entry = _record(state, norm, current, target, "applied", detail=detail, ts=norm["ts"])
    state["previous_state"] = current
    state["state"] = target
    state["as_of"] = norm["ts"]
    return entry


# ----------------------------------------------------------- state summaries


def _refresh_trade(state):
    trade = state.get("trade")
    if trade is None:
        return
    order = state["order"]
    exits = order.get("exits") or []
    closed_lots = sum(_num(row.get("lots")) or 0.0 for row in exits)
    priced = [row for row in exits if _num(row.get("price")) is not None]
    if exits and len(priced) == len(exits):
        total_lots = sum(_num(row["lots"]) for row in priced)
        exit_price = (
            sum(_num(row["price"]) * _num(row["lots"]) for row in priced) / total_lots
            if total_lots > 0
            else None
        )
    else:
        exit_price = None
    trade["state"] = state["state"]
    trade["closed_lots"] = _round(closed_lots)
    trade["remaining_lots"] = _round(trade["lots"] - closed_lots)
    trade["exit_price"] = _round(exit_price)
    if exits:
        trade["exit_reason"] = exits[-1].get("reason")
    if state["state"] in spec_terminal_states():
        trade["closed_at"] = state["as_of"]


def spec_terminal_states():
    return ("closed", "stopped_out", "expired")


def _fees_block(order):
    rows = list(order.get("fills") or []) + list(order.get("exits") or [])
    commissions = [row.get("commission") for row in rows]
    swaps = [row.get("swap") for row in rows]
    commission = round(sum(commissions), 8) if commissions and all(c is not None for c in commissions) else None
    swap = round(sum(swaps), 8) if swaps and all(s is not None for s in swaps) else None
    total = round(commission + swap, 8) if commission is not None and swap is not None else None
    return {
        "commission": commission,
        "swap": swap,
        "total": total,
        "available": total is not None,
        "commission_available": commission is not None,
        "swap_available": swap is not None,
        "basis": "reported on fills/exits" if total is not None else "commission schedule absent from broker config / not reported on fills — number not invented",
    }


def _pnl_block(order, broker_config):
    exits = order.get("exits") or []
    closed_lots = sum(_num(row.get("lots")) or 0.0 for row in exits)
    entry_price = _num(order.get("avg_fill_price"))
    side = order.get("side")
    sign = 1.0 if side == LONG else (-1.0 if side == SHORT else None)
    cs = contract_size(order.get("instrument"), broker_config)
    fees = _fees_block(order)
    gross = None
    unavailable = None
    if closed_lots <= 0:
        unavailable = "no closed lots yet"
    elif entry_price is None or entry_price <= 0:
        unavailable = "entry price unavailable"
    elif cs is None:
        unavailable = "contract size unavailable (broker config)"
    elif sign is None:
        unavailable = "side invalid"
    elif any(_num(row.get("price")) is None for row in exits):
        unavailable = "exit price unavailable"
    else:
        total = 0.0
        for row in exits:
            total += (_num(row["price"]) - entry_price) * _num(row["lots"]) * cs * sign
        gross = round(total, 6)
    notional = (
        round(entry_price * closed_lots * cs, 6)
        if gross is not None and entry_price and cs
        else None
    )
    net = round(gross - fees["total"], 6) if gross is not None and fees["available"] else None
    return {
        "gross": gross,
        "net": net,
        "fees_total": fees["total"],
        "closed_lots": _round(closed_lots),
        "currency": _quote_currency(broker_config),
        "pct_notional": round(gross / notional * 100.0, 6) if gross is not None and notional else None,
        "pct_equity": None,
        "equity_available": False,
        "equity_reason": "account equity is not captured on disk (MT5 account_info is live only)",
        "contract_size": cs,
        "unavailable_reason": unavailable,
    }


def trade_record(state, broker_config=None, spec=None):
    """Build the `apex.trade.record/v1` payload from an order state record."""
    spec = spec or LifecycleSpec()
    if not isinstance(state, dict) or state.get("trade_id") is None or state.get("trade") is None:
        return None
    order = state["order"]
    trade = state["trade"]
    fees = _fees_block(order)
    pnl = _pnl_block(order, broker_config)
    fills = [
        {
            "fill_id": row.get("fill_id"),
            "lots": row.get("lots"),
            "price": row.get("price"),
            "ts": row.get("ts"),
            "commission": row.get("commission"),
            "swap": row.get("swap"),
            "mode": row.get("mode"),
            "fill_basis": row.get("fill_basis"),
        }
        for row in order.get("fills") or []
    ]
    exits = [
        {
            "exit_id": row.get("exit_id"),
            "lots": row.get("lots"),
            "price": row.get("price"),
            "ts": row.get("ts"),
            "reason": row.get("reason"),
            "commission": row.get("commission"),
            "swap": row.get("swap"),
        }
        for row in order.get("exits") or []
    ]
    return {
        "trade_id": state["trade_id"],
        "order_id": state["order_id"],
        "instrument": state["instrument"],
        "direction": order.get("side"),
        "strategy_id": order.get("strategy_id"),
        "intent_ref": order.get("intent_ref"),
        "mode": order.get("mode") or "paper",
        "entry": {
            "price": _round(trade.get("entry_price")),
            "lots": trade.get("lots"),
            "value": _round(order.get("fills_value")),
            "fills": len(order.get("fills") or []),
        },
        "stop": order.get("stop"),
        "take_profit": order.get("take_profit"),
        "invalidation": order.get("invalidation"),
        "expiry": order.get("expiry"),
        "fills": fills,
        "exits": exits,
        "lots": trade.get("lots"),
        "remaining_lots": trade.get("remaining_lots"),
        "closed_lots": pnl["closed_lots"],
        "exit_price": trade.get("exit_price"),
        "exit_reason": trade.get("exit_reason"),
        "pnl": pnl,
        "fees": fees,
        "state": state["state"],
        "opened_at": trade.get("opened_at"),
        "closed_at": trade.get("closed_at"),
        "spec": spec.to_dict(),
        "limits": dict(CAVEATS),
    }


# ------------------------------------------------------------- state machine


def _reject(state, norm, reason, detail=None, ts=None):
    if state is None:
        return None, {
            "status": "rejected",
            "reason": reason,
            "detail": detail,
            "from": None,
            "to": None,
            "ts": ts or (norm or {}).get("ts"),
            "event_id": (norm or {}).get("event_id"),
            "type": (norm or {}).get("type"),
            "order_id": (norm or {}).get("order_id"),
            "trade_id": None,
            "instrument": None,
            "mode": (norm or {}).get("mode") or "paper",
        }
    entry = _record(state, norm or {}, state["state"], state["state"], "rejected", reason=reason, detail=detail, ts=ts)
    return state, entry


def _remember(state, norm):
    state["events"].append(
        {
            "event_id": norm["event_id"],
            "type": norm["type"],
            "ts": norm["ts"],
            "from": state["previous_state"],
            "to": state["state"],
        }
    )


def _open_trade(state, norm, broker_config, spec):
    order = state["order"]
    trade_id = state.get("trade_id") or trade_id_for(state["order_id"], spec)
    avg = _round(order.get("avg_fill_price"))
    lots = order.get("lots")
    state["trade_id"] = trade_id
    state["trade"] = {
        "trade_id": trade_id,
        "state": state["state"],
        "entry_price": avg,
        "lots": lots,
        "remaining_lots": lots,
        "closed_lots": 0.0,
        "opened_at": norm["ts"],
        "closed_at": None,
        "exit_price": None,
        "exit_reason": None,
    }
    entry = _transition(state, "open", norm, spec, detail={"trade_id": trade_id, "entry_price": avg})
    state["trade"]["state"] = state["state"]
    return entry


def _apply_fill(state, norm, broker_config, spec):
    current = state["state"]
    if current not in ("accepted", "partially_filled"):
        return _reject(state, norm, "invalid_transition", f"fill in state {current}")[1], []
    order = state["order"]
    fill_id = norm.get("fill_id")
    if not isinstance(fill_id, str) or not fill_id.strip():
        fill_id = "fill-" + _digest(
            {
                "order_id": state["order_id"],
                "ts": norm["ts"],
                "lots": norm.get("lots"),
                "price": norm.get("price"),
            }
        )
    fill_id = fill_id.strip()
    if fill_id in order["fill_ids"]:
        entry = _record(state, norm, current, current, "duplicate", reason="duplicate_fill", detail=fill_id)
        return entry, []
    lots = _num(norm.get("lots"))
    price = _num(norm.get("price"))
    if lots is None or lots <= 0 or price is None or price <= 0:
        return _reject(state, norm, "invalid_fill", "lots and price must be positive numbers")[1], []
    total = order["fills_total_lots"] + lots
    if total > order["lots"] + spec.fill_tolerance_lots:
        return _reject(state, norm, "overfill", f"cumulative {total} exceeds order lots {order['lots']}")[1], []
    order["fills"].append(
        {
            "fill_id": fill_id,
            "lots": _round(lots),
            "price": price,
            "ts": norm["ts"],
            "commission": _num(norm.get("commission")),
            "swap": _num(norm.get("swap")),
            "mode": norm.get("mode"),
            "fill_basis": norm.get("fill_basis") or "reported",
        }
    )
    order["fill_ids"].append(fill_id)
    order["fills_total_lots"] = _round(total)
    order["fills_value"] = round(order["fills_value"] + lots * price, 8)
    order["avg_fill_price"] = order["fills_value"] / order["fills_total_lots"]
    full = total >= order["lots"] - spec.fill_tolerance_lots
    entries = []
    if full:
        entry = _transition(state, "filled", norm, spec, detail={"fills_total_lots": order["fills_total_lots"]})
        if entry is None:
            return _reject(state, norm, "invalid_transition", f"fill cannot reach filled from {current}")[1], []
        entries.append(entry)
        opened = _open_trade(state, norm, broker_config, spec)
        if opened is not None:
            entries.append(opened)
    else:
        entry = _transition(state, "partially_filled", norm, spec, detail={"fills_total_lots": order["fills_total_lots"]})
        if entry is None:
            return _reject(state, norm, "invalid_transition", f"partial fill from {current}")[1], []
        entries.append(entry)
    state["as_of"] = norm["ts"]
    return None, entries


def _apply_exit(state, norm, broker_config, spec, reason):
    current = state["state"]
    if current not in ("open", "partially_closed", "closing"):
        return _reject(state, norm, "invalid_transition", f"exit in state {current}")[1]
    if state.get("trade") is None:
        return _reject(state, norm, "no_trade", "no open trade on this state")[1]
    order = state["order"]
    trade = state["trade"]
    remaining = trade.get("remaining_lots") or 0.0
    lots = _num(norm.get("lots"))
    if lots is None:
        lots = remaining if reason in ("stop", "expiry") else None
    if lots is None or lots <= 0:
        return _reject(state, norm, "invalid_exit_lots", "exit lots must be a positive number")[1]
    if lots > remaining + spec.fill_tolerance_lots:
        return _reject(state, norm, "overfill_exit", f"exit {lots} exceeds remaining {remaining}")[1]
    price = _num(norm.get("price"))
    if price is not None and price <= 0:
        return _reject(state, norm, "invalid_exit_price", "exit price must be positive")[1]
    if reason == "stop" and price is None:
        return _reject(state, norm, "missing_exit_price", "a stop exit needs the fill price")[1]
    exit_id = norm.get("exit_id") or norm.get("fill_id")
    if not isinstance(exit_id, str) or not exit_id.strip():
        exit_id = "exit-" + _digest(
            {"order_id": state["order_id"], "ts": norm["ts"], "lots": lots, "price": price, "reason": reason}
        )
    if exit_id.strip() in order["exit_ids"]:
        return _record(state, norm, current, current, "duplicate", reason="duplicate_exit", detail=exit_id.strip())
    left = remaining - lots
    if left <= spec.fill_tolerance_lots:
        if reason == "stop":
            target = "stopped_out"
        elif reason == "expiry":
            target = "expired"
        else:
            target = "closed"
    elif current == "closing":
        target = "closing"
    else:
        target = "partially_closed"
    if not spec.is_legal(current, target):
        return _reject(state, norm, "invalid_transition", f"{reason} exit cannot move {current} -> {target}")[1]
    order["exit_ids"].append(exit_id.strip())
    order["exits"].append(
        {
            "exit_id": exit_id.strip(),
            "lots": _round(lots),
            "price": price,
            "ts": norm["ts"],
            "reason": reason,
            "commission": _num(norm.get("commission")),
            "swap": _num(norm.get("swap")),
        }
    )
    entry = _transition(state, target, norm, spec, detail={"closed_lots": _round(sum(r["lots"] for r in order["exits"]))})
    if entry is None:
        return _reject(state, norm, "invalid_transition", f"{reason} exit cannot move {current} -> {target}")[1]
    _refresh_trade(state)
    return entry


def apply_event(state, event, broker_config=None, spec=None):
    """Apply one event. Returns (new_state, transition_record).

    The input state is never mutated. A rejected/duplicate event leaves the
    state unchanged apart from the history entry.
    """
    spec = spec or LifecycleSpec()
    norm, err = normalise_event(event, spec)
    if err is not None:
        return _reject(copy.deepcopy(state), norm, err, detail=str(event)[:120])

    new_state = copy.deepcopy(state)

    if new_state is None:
        if norm["type"] != "order_planned":
            return None, {
                "status": "rejected",
                "reason": "no_state",
                "detail": f"{norm['type']} requires an existing order state (order_planned first)",
                "from": None,
                "to": None,
                "ts": norm["ts"],
                "event_id": norm["event_id"],
                "type": norm["type"],
                "order_id": norm["order_id"],
                "trade_id": None,
                "instrument": norm.get("instrument"),
                "mode": norm.get("mode") or "paper",
            }
        instrument = norm.get("instrument")
        side = norm.get("side") or norm.get("direction")
        lots = _num(norm.get("lots"))
        if not isinstance(instrument, str) or not instrument.strip():
            return _reject(None, norm, "invalid_plan", "instrument is required")
        if side not in SIDES:
            return _reject(None, norm, "invalid_plan", f"side must be one of {SIDES}")
        if lots is None or lots <= 0:
            return _reject(None, norm, "invalid_plan", "lots must be a positive number")
        created = _new_state_from_plan(norm, spec)
        entry = created["history"][-1]
        return created, entry

    if norm["order_id"] != new_state["order_id"]:
        return _reject(new_state, norm, "order_id_mismatch", f"event order_id {norm['order_id']} != state {new_state['order_id']}")

    if any(row.get("event_id") == norm["event_id"] for row in new_state["events"]):
        entry = _record(new_state, norm, new_state["state"], new_state["state"], "duplicate", reason="duplicate_event", detail=norm["event_id"])
        return new_state, entry

    if norm["ts"] < new_state["as_of"]:
        return _reject(new_state, norm, "out_of_order", f"event ts {norm['ts']} earlier than as_of {new_state['as_of']}")

    kind = norm["type"]
    current = new_state["state"]

    if kind == "order_planned":
        return _reject(new_state, norm, "state_exists", "order already has a lifecycle state")

    if kind == "pretrade_verdict":
        verdict = norm.get("verdict")
        if verdict not in ("approved", "resized", "rejected"):
            return _reject(new_state, norm, "invalid_verdict", f"verdict {verdict!r}")
        target = "rejected" if verdict == "rejected" else "approved"
        if not spec.is_legal(current, target):
            return _reject(new_state, norm, "invalid_transition", f"pretrade verdict from {current}")
        if verdict == "resized":
            approved_lots = _num(norm.get("approved_lots"))
            if approved_lots is None or approved_lots <= 0:
                return _reject(new_state, norm, "invalid_resize", "resized verdict needs positive approved_lots")
            new_state["order"]["lots"] = _round(approved_lots)
            new_state["order"]["approved_lots"] = _round(approved_lots)
        elif verdict == "approved":
            approved_lots = _num(norm.get("approved_lots"))
            if approved_lots is not None and approved_lots > 0:
                new_state["order"]["approved_lots"] = _round(approved_lots)
        entry = _transition(new_state, target, norm, spec, detail={"verdict": verdict})
        if entry is None:
            return _reject(new_state, norm, "invalid_transition", f"pretrade verdict from {current}")
        _remember(new_state, norm)
        return new_state, entry

    if kind == "confirmation":
        decision = norm.get("decision")
        if decision in ("approve", "approved"):
            target = "confirmed"
        elif decision in ("reject", "rejected"):
            target = "cancelled"
        else:
            return _reject(new_state, norm, "invalid_decision", f"confirmation decision {decision!r}")
        entry = _transition(new_state, target, norm, spec, detail={"decision": decision, "confirmed_by": norm.get("confirmed_by")})
        if entry is None:
            return _reject(new_state, norm, "invalid_transition", f"confirmation from {current}")
        _remember(new_state, norm)
        return new_state, entry

    if kind == "routing":
        status = norm.get("status")
        if status in ("sent", "simulated"):
            target = "submitted"
        elif status in ("blocked", "rejected", "failed", "error"):
            target = "failed"
        else:
            return _reject(new_state, norm, "invalid_routing_status", f"routing status {status!r}")
        entry = _transition(new_state, target, norm, spec, detail={"routing_status": status})
        if entry is None:
            return _reject(new_state, norm, "invalid_transition", f"routing from {current}")
        _remember(new_state, norm)
        return new_state, entry

    if kind == "broker_response":
        result = norm.get("result") or norm.get("status")
        if result in ("accepted", "placed", "done", "filled"):
            target = "accepted"
        elif result in ("rejected", "rejected_by_broker"):
            target = "rejected_by_broker"
        elif result in ("failed", "error"):
            target = "failed"
        else:
            return _reject(new_state, norm, "invalid_broker_result", f"broker result {result!r}")
        entry = _transition(new_state, target, norm, spec, detail={"result": result})
        if entry is None:
            return _reject(new_state, norm, "invalid_transition", f"broker_response from {current}")
        _remember(new_state, norm)
        return new_state, entry

    if kind == "cancel":
        entry = _transition(new_state, "cancelled", norm, spec, detail={"reason": norm.get("reason")})
        if entry is None:
            return _reject(new_state, norm, "invalid_transition", f"cancel from {current}")
        _remember(new_state, norm)
        return new_state, entry

    if kind == "close_request":
        if current not in ("open", "partially_closed"):
            return _reject(new_state, norm, "invalid_transition", f"close_request from {current}")
        entry = _transition(new_state, "closing", norm, spec, detail={"reason": norm.get("reason")})
        if entry is None:
            return _reject(new_state, norm, "invalid_transition", f"close_request from {current}")
        _remember(new_state, norm)
        return new_state, entry

    if kind == "fill":
        entry, entries = _apply_fill(new_state, norm, broker_config, spec)
        if entry is not None:
            return new_state, entry
        if not entries:
            return _reject(new_state, norm, "invalid_transition", f"fill from {current}")
        _remember(new_state, norm)
        primary = dict(entries[-1])
        primary["chain"] = entries
        return new_state, primary

    if kind == "exit":
        reason = norm.get("reason") or "manual"
        if reason not in ("manual", "take_profit", "stop", "expiry", "signal", "close"):
            return _reject(new_state, norm, "invalid_exit_reason", f"exit reason {reason!r}")
        entry = _apply_exit(new_state, norm, broker_config, spec, reason)
        if entry is None or entry.get("status") != "applied":
            return new_state, entry
        _remember(new_state, norm)
        return new_state, entry

    if kind == "stop_hit":
        if current not in ("open", "partially_closed"):
            return _reject(new_state, norm, "invalid_transition", f"stop_hit from {current}")
        stop_price = _price_of(new_state["order"].get("stop"))
        mark = _num(norm.get("price"))
        if "price" not in norm and mark is None:
            mark = stop_price
        check = stop_hit(new_state["order"].get("side"), stop_price, mark)
        if check is False:
            return _reject(new_state, norm, "stop_not_hit", f"price {mark} is not through stop {stop_price}")
        exit_norm = dict(norm, lots=norm.get("lots", None), price=mark, reason="stop")
        entry = _apply_exit(new_state, exit_norm, broker_config, spec, "stop")
        if entry is None or entry.get("status") != "applied":
            return new_state, entry
        _remember(new_state, norm)
        return new_state, entry

    if kind == "expire":
        if current in ("submitted", "accepted"):
            entry = _transition(new_state, "expired", norm, spec, detail={"reason": norm.get("reason")})
            if entry is None:
                return _reject(new_state, norm, "invalid_transition", f"expire from {current}")
            _remember(new_state, norm)
            return new_state, entry
        if current in ("open", "partially_closed"):
            exit_norm = dict(norm, lots=None, price=_num(norm.get("price")), reason="expiry")
            entry = _apply_exit(new_state, exit_norm, broker_config, spec, "expiry")
            if entry is None or entry.get("status") != "applied":
                return new_state, entry
            _remember(new_state, norm)
            return new_state, entry
        return _reject(new_state, norm, "invalid_transition", f"expire from {current}")

    return _reject(new_state, norm, "unknown_event_type", kind)


def apply_events(state, events, broker_config=None, spec=None):
    """Apply events in the given order. Returns (state, transitions)."""
    spec = spec or LifecycleSpec()
    transitions = []
    current = state
    for event in events or []:
        current, transition = apply_event(current, event, broker_config=broker_config, spec=spec)
        transitions.append(transition)
    return current, transitions


def flatten_transitions(transitions):
    """Expand transition chains (a fill can move accepted -> filled -> open)."""
    rows = []
    for row in transitions or []:
        if not isinstance(row, dict):
            continue
        chain = row.get("chain")
        if isinstance(chain, list) and chain:
            rows.extend(chain)
        else:
            rows.append(row)
    return rows


def sort_events(events):
    """Deterministic order: ts, then event-type priority, then event_id."""
    def key(event):
        kind = event.get("type") if isinstance(event, dict) else None
        return (
            str(event.get("ts") or "") if isinstance(event, dict) else "",
            EVENT_PRIORITY.get(kind, 99),
            str(event.get("event_id") or "") if isinstance(event, dict) else "",
        )

    return sorted(events or [], key=key)


# ------------------------------------------------------------- audit hook


def audit_events(transitions, spec=None):
    """Build 08.10 `lifecycle_transition` events for applied transitions."""
    spec = spec or LifecycleSpec()
    out = []
    for row in flatten_transitions(transitions):
        if not isinstance(row, dict) or row.get("status") != "applied":
            continue
        payload = {
            "order_id": row.get("order_id"),
            "trade_id": row.get("trade_id"),
            "instrument": row.get("instrument"),
            "from": row.get("from"),
            "to": row.get("to"),
            "event_id": row.get("event_id"),
            "event_type": row.get("type"),
            "reason": row.get("reason"),
            "source": "08_risk_execution/06_trade_lifecycle",
        }
        event_id = "life-" + _digest(
            {
                "order_id": payload["order_id"],
                "trade_id": payload["trade_id"],
                "event_id": payload["event_id"],
                "from": payload["from"],
                "to": payload["to"],
            }
        )
        out.append(
            {
                "type": spec.audit_event_type,
                "ts": row.get("ts"),
                "actor": spec.audit_actor,
                "mode": row.get("mode") or "paper",
                "order_id": row.get("order_id"),
                "trade_id": row.get("trade_id"),
                "payload": payload,
                "event_id": event_id,
            }
        )
    return out


# ------------------------------------------------- source record adapters


def event_from_order_plan(plan):
    """08.03 planned order record -> order_planned event."""
    if not isinstance(plan, dict) or plan.get("status") != "planned":
        return None
    order_id = plan.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return None
    ts = plan.get("as_of") or plan.get("planned_at")
    if ts is None:
        return None
    intent = plan.get("intent") if isinstance(plan.get("intent"), dict) else {}
    return {
        "type": "order_planned",
        "ts": ts,
        "order_id": order_id,
        "mode": plan.get("mode") or "paper",
        "instrument": plan.get("instrument"),
        "side": plan.get("side") or plan.get("direction"),
        "lots": plan.get("lots"),
        "entry": plan.get("entry"),
        "stop": plan.get("stop"),
        "take_profit": plan.get("take_profit"),
        "expiry": plan.get("expiry"),
        "intent_ref": plan.get("intent_ref"),
        "broker_symbol": plan.get("broker_symbol"),
        "order_type": plan.get("order_type"),
        "strategy_id": plan.get("strategy_id") or intent.get("strategy_id"),
        "horizon": plan.get("horizon") or intent.get("horizon"),
        "invalidation": plan.get("invalidation") or intent.get("invalidation"),
        "digest": plan.get("digest"),
    }


def event_from_pretrade(record):
    """08.01 evaluated pretrade record -> pretrade_verdict event."""
    if not isinstance(record, dict) or record.get("status") != "evaluated":
        return None
    order_id = record.get("order_id")
    verdict = record.get("verdict")
    if not isinstance(order_id, str) or not order_id.strip() or verdict is None:
        return None
    ts = record.get("evaluated_at") or record.get("as_of")
    if ts is None:
        return None
    return {
        "type": "pretrade_verdict",
        "ts": ts,
        "order_id": order_id,
        "verdict": verdict,
        "approved_lots": record.get("approved_lots"),
        "reason_codes": record.get("reason_codes"),
        "evaluated_at": record.get("evaluated_at"),
    }


def event_from_confirmation(record):
    """08.04 confirmation record -> confirmation event."""
    if not isinstance(record, dict):
        return None
    order_id = record.get("order_id")
    decision = record.get("decision")
    ts = record.get("confirmed_at") or record.get("ts")
    if not isinstance(order_id, str) or not order_id.strip() or decision is None or ts is None:
        return None
    return {
        "type": "confirmation",
        "ts": ts,
        "order_id": order_id,
        "decision": decision,
        "confirmed_by": record.get("confirmed_by"),
        "order_digest": record.get("order_digest"),
        "mode": record.get("mode") or "paper",
    }


def event_from_routing(record):
    """08.04 routing record -> routing event."""
    if not isinstance(record, dict):
        return None
    order_id = record.get("order_id")
    status = record.get("status")
    ts = record.get("evaluated_at") or record.get("sent_at") or record.get("routed_at") or record.get("as_of")
    if not isinstance(order_id, str) or not order_id.strip() or not status or ts is None:
        return None
    return {
        "type": "routing",
        "ts": ts,
        "order_id": order_id,
        "status": status,
        "mode": record.get("mode") or "paper",
    }


def event_from_fill(fill):
    """08.05 fill record -> fill event."""
    if not isinstance(fill, dict):
        return None
    order_id = fill.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return None
    ts = fill.get("deal_time") or fill.get("fill_time") or fill.get("ts")
    if ts is None:
        return None
    return {
        "type": "fill",
        "ts": ts,
        "order_id": order_id,
        "fill_id": fill.get("fill_id"),
        "lots": fill.get("lots"),
        "price": fill.get("price"),
        "commission": fill.get("commission"),
        "swap": fill.get("swap"),
        "mode": fill.get("mode") or "paper",
        "fill_basis": fill.get("fill_basis"),
    }
