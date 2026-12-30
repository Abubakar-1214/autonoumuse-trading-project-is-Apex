"""Order construction — turn a 07.10 trade intent into a broker-ready order plan (08.03).

Contract: apex/08_risk_execution/03_order_construction/CONTEXT.md

Pure Python, zero LLM, deterministic. A trade intent from Layer 07 carries a
proposal (direction, notional, risk_pct, stop_bps, expiry days) — not a price,
not lots, not a broker symbol. This component builds the concrete order plan:

  * broker symbol from the exness broker config (EURUSD -> EURUSDm; canonical
    symbol never reaches the broker)
  * entry price from a live quote (long pays the ask, short receives the bid);
    no quote -> `price_unavailable`, a price is never invented
  * lots from approved sizing: explicit `size.lots`, else notional /
    (contract_size * entry), floored to `volume_step`; below `volume_min` ->
    `lot_below_min`; above `volume_max` -> capped with reason `lot_above_max`
  * stop price from the 07.07 `stop_bps`: entry * (1 -/+ bps/10000), rounded to
    broker `digits`, and verified still on the protective side after rounding
  * expiry date from the trading-day calendar (weekday skip; holiday calendar
    not loaded -> flagged, never claimed)
  * deterministic `order_id` (idempotency key): sha256 over the canonical tuple
    (instrument, horizon, direction, strategy_id, as_of, intent_digest) — the
    same intent always yields the same id, so a retry cannot become a second
    order.

Fail-closed: a check that cannot be verified is `unavailable` and blocks the
plan. Account equity does not exist on disk, so the risk_pct cross-check stays
`unavailable` and no number is invented.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP

UTC = timezone.utc

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)


@dataclass(frozen=True)
class OrderConstructionPolicy:
    version: str = "order_construction_v1"
    default_order_type: str = "market"
    allowed_order_types: tuple = ("market", "limit")
    max_source_age_days: int = 7
    max_quote_age_seconds: int = 60
    order_id_prefix: str = "ord-"
    order_id_hex_len: int = 16
    expiry_rule: str = "trading_days_weekday"
    protect_stop_after_rounding: bool = True

    def to_dict(self):
        return {
            "version": self.version,
            "default_order_type": self.default_order_type,
            "allowed_order_types": list(self.allowed_order_types),
            "max_source_age_days": self.max_source_age_days,
            "max_quote_age_seconds": self.max_quote_age_seconds,
            "order_id_prefix": self.order_id_prefix,
            "order_id_hex_len": self.order_id_hex_len,
            "expiry_rule": self.expiry_rule,
            "protect_stop_after_rounding": self.protect_stop_after_rounding,
        }

    def digest(self):
        return _digest(self.to_dict())


@dataclass(frozen=True)
class OrderConstructionSpec:
    long_entry_side: str = "ask"
    short_entry_side: str = "bid"
    entry_types: tuple = ("next_bar_close", "market", "limit")
    statuses: tuple = (
        "planned",
        "no_intents",
        "price_unavailable",
        "lot_below_min",
        "lot_invalid",
        "stop_unavailable",
        "expiry_missing",
        "intent_invalid",
        "broker_config_unavailable",
        "unavailable",
    )
    reason_priority: tuple = (
        "intent_unavailable",
        "intent_stale",
        "intent_future",
        "no_intent",
        "instrument_mismatch",
        "direction_invalid",
        "intent_invalid",
        "broker_config_unavailable",
        "broker_symbol_missing",
        "broker_spec_invalid",
        "quote_unavailable",
        "quote_invalid",
        "quote_stale",
        "stop_unavailable",
        "stop_rounding_collapse",
        "lot_missing",
        "lot_invalid",
        "lot_above_max",
        "step_rounded",
        "lot_below_min",
        "expiry_missing",
        "order_type_invalid",
    )
    order_id_fields: tuple = (
        "instrument",
        "horizon",
        "direction",
        "strategy_id",
        "as_of",
        "intent_digest",
    )

    def to_dict(self):
        return {
            "long_entry_side": self.long_entry_side,
            "short_entry_side": self.short_entry_side,
            "entry_types": list(self.entry_types),
            "statuses": list(self.statuses),
            "reason_priority": list(self.reason_priority),
            "order_id_fields": list(self.order_id_fields),
            "expiry_rule": "business days (Mon-Fri); holiday calendar not loaded -> flagged",
            "stop_side": "long stop below entry, short stop above entry",
            "lot_rounding": "floor to volume_step; cap at volume_max",
        }

    def digest(self):
        return _digest(self.to_dict())


CAVEATS = {
    "pure_python_zero_llm": "order construction is plain deterministic Python; no LLM builds or edits an order",
    "plan_only": "the record is an order plan (draft); 04_order_routing sends it after HITL confirmation",
    "fail_closed": "a check that cannot be verified is unavailable and the plan is not built",
    "no_invented_price": "entry comes from a quote; without a quote the status is price_unavailable",
    "broker_symbol": "the broker symbol comes from the broker config; the canonical symbol never reaches the broker",
    "stop_from_bps": "stop price = entry * (1 -/+ stop_bps/10000), rounded to broker digits and re-checked on the protective side",
    "lots_from_sizing": "explicit size.lots wins, else notional / (contract_size * entry), floored to volume_step, capped at volume_max",
    "lot_below_min": "a lot size under volume_min is rejected, never rounded up",
    "control_never_rounds_up": "position size is never inflated to satisfy a minimum",
    "idempotency": "order_id = sha256 of (instrument, horizon, direction, strategy_id, as_of, intent_digest); same intent -> same id",
    "expiry_calendar": "expiry skips Sat/Sun; holidays are not loaded and that is flagged, not claimed",
    "risk_pct_check": "account equity is not captured on disk, so the risk_pct cross-check stays unavailable; number not invented",
    "no_look_ahead": "only records dated on or before as_of are read; future-dated or stale inputs are refused",
}


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return number
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return number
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
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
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


def _fresh_date(value, day, max_days):
    if value is None:
        return False, "source date missing"
    src = _date(value)
    ref = _date(day)
    if src is None or ref is None:
        return False, "source date unparseable"
    if src > ref:
        return False, f"source dated {src} is after {ref} (future)"
    age = (ref - src).days
    if age > max_days:
        return False, f"source dated {src} is {age} days old (max {max_days})"
    return True, None


def _round_digits(value, digits):
    try:
        dec = Decimal(str(value))
        quantum = Decimal(1).scaleb(-int(digits))
        return float(dec.quantize(quantum, rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _floor_step(value, step):
    try:
        dec = Decimal(str(value))
        step_dec = Decimal(str(step))
        steps = (dec / step_dec).to_integral_value(rounding=ROUND_FLOOR)
        return float(steps * step_dec)
    except (InvalidOperation, ValueError, ZeroDivisionError, TypeError):
        return None


def intent_ref(instrument, intent, day):
    """The reference key that links a 07.10 intent to its plan (and to 08.01)."""
    if isinstance(intent, dict) and intent.get("intent_ref"):
        return str(intent["intent_ref"])
    horizon = intent.get("horizon") if isinstance(intent, dict) else None
    strategy_id = intent.get("strategy_id") if isinstance(intent, dict) else None
    direction = intent.get("direction") if isinstance(intent, dict) else None
    return f"{instrument}|{horizon or '?'}|{strategy_id or '?'}|{direction or '?'}|{day}"


def intent_digest(intent):
    return _digest(intent if isinstance(intent, dict) else {})


def order_id_for(instrument, intent, day):
    """Deterministic idempotency key over the canonical intent tuple."""
    intent = intent if isinstance(intent, dict) else {}
    payload = {
        "instrument": instrument,
        "horizon": intent.get("horizon"),
        "direction": intent.get("direction"),
        "strategy_id": intent.get("strategy_id"),
        "as_of": day,
        "intent_digest": intent_digest(intent),
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return "ord-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def broker_spec(instrument, broker_config):
    """(spec, reason) for one instrument from the broker config; fail-closed."""
    if not isinstance(broker_config, dict):
        return None, "broker_config_unavailable"
    symbols = broker_config.get("symbols")
    if not isinstance(symbols, dict):
        return None, "broker_config_unavailable"
    sym = symbols.get(instrument)
    if not isinstance(sym, dict):
        return None, "broker_symbol_missing"
    broker_symbol = sym.get("broker_symbol")
    digits = sym.get("digits")
    contract_size = _num(sym.get("contract_size"))
    volume_min = _num(sym.get("volume_min"))
    volume_step = _num(sym.get("volume_step"))
    volume_max = _num(sym.get("volume_max"))
    valid_digits = isinstance(digits, int) and not isinstance(digits, bool) and 0 <= digits <= 8
    if (
        not isinstance(broker_symbol, str)
        or not broker_symbol
        or not valid_digits
        or contract_size is None
        or contract_size <= 0
        or volume_min is None
        or volume_min <= 0
        or volume_step is None
        or volume_step <= 0
        or volume_max is None
        or volume_max < volume_min
    ):
        return None, "broker_spec_invalid"
    return {
        "broker": broker_config.get("broker"),
        "server": broker_config.get("server"),
        "account_currency": broker_config.get("account_currency"),
        "broker_symbol": broker_symbol,
        "digits": digits,
        "point": _num(sym.get("point")),
        "contract_size": contract_size,
        "volume_min": volume_min,
        "volume_step": volume_step,
        "volume_max": volume_max,
        "spread_points_observed": _num(sym.get("spread_points_observed")),
    }, None


def quote_price(quote, side, moment=None, policy=None):
    """(entry_price, context, reason) from a live quote; long pays ask, short bid."""
    policy = policy or OrderConstructionPolicy()
    if not isinstance(quote, dict):
        return None, {"available": False, "reason": "quote missing — MT5 symbol_info_tick() not captured"}, "quote_unavailable"
    bid = _num(quote.get("bid"))
    ask = _num(quote.get("ask"))
    if bid is None or ask is None or bid <= 0 or ask <= 0:
        return None, {"available": False, "reason": "quote bid/ask missing or non-positive"}, "quote_invalid"
    if ask < bid:
        return None, {"available": False, "reason": f"quote ask {ask} below bid {bid}"}, "quote_invalid"
    raw_time = quote.get("time") if quote.get("time") is not None else (
        quote.get("as_of") if quote.get("as_of") is not None else quote.get("ts")
    )
    ts = _parse_dt(raw_time)
    age_seconds = None
    if ts is not None and moment is not None:
        age_seconds = (moment - ts).total_seconds()
        if age_seconds < -1.0:
            return None, {
                "available": False,
                "bid": bid,
                "ask": ask,
                "time": ts.isoformat(),
                "reason": f"quote timestamp is {-age_seconds:.1f}s in the future",
            }, "quote_stale"
        if age_seconds > policy.max_quote_age_seconds:
            return None, {
                "available": False,
                "bid": bid,
                "ask": ask,
                "time": ts.isoformat(),
                "age_seconds": round(age_seconds, 1),
                "reason": f"quote is {age_seconds:.1f}s old (max {policy.max_quote_age_seconds}s)",
            }, "quote_stale"
    price = ask if side == LONG else bid
    context = {
        "available": True,
        "bid": bid,
        "ask": ask,
        "time": ts.isoformat() if ts else None,
        "age_seconds": round(age_seconds, 3) if age_seconds is not None else None,
        "timestamp_available": ts is not None,
        "side_taken": "ask" if side == LONG else "bid",
        "price": price,
    }
    return price, context, None


def compute_lots(intent, spec, entry, entry_basis):
    """(lots, basis, raw, reasons) — lot size within broker limits."""
    size = intent.get("size") if isinstance(intent.get("size"), dict) else {}
    explicit = _num(size.get("lots"))
    if explicit is not None and explicit > 0:
        raw = explicit
        basis = "intent.size.lots"
    else:
        notional = _num(size.get("notional"))
        if notional is None or notional <= 0:
            return None, None, None, ["lot_missing"]
        if entry is None or entry <= 0:
            return None, None, None, ["quote_unavailable"]
        raw = notional / (spec["contract_size"] * entry)
        basis = "notional / (contract_size * entry)"
    if raw <= 0:
        return None, basis, raw, ["lot_invalid"]
    lots = _floor_step(raw, spec["volume_step"])
    if lots is None:
        return None, basis, raw, ["lot_invalid"]
    reasons = []
    if lots < spec["volume_min"] - 1e-9:
        return lots, basis, raw, ["lot_below_min"]
    if lots > spec["volume_max"] + 1e-9:
        capped = _floor_step(spec["volume_max"], spec["volume_step"])
        if capped is None or capped < spec["volume_min"] - 1e-9:
            return None, basis, raw, ["lot_invalid"]
        lots = capped
        reasons.append("lot_above_max")
    if abs(lots - raw) > 1e-9:
        reasons.append("step_rounded")
    return lots, basis, raw, reasons


def compute_stop(entry, side, stop_bps, digits, policy=None):
    """(stop_price, reason) — price stop from stop_bps, rounded to broker digits."""
    policy = policy or OrderConstructionPolicy()
    if entry is None or entry <= 0 or stop_bps is None or stop_bps <= 0:
        return None, "stop_unavailable"
    if side == LONG:
        raw = entry * (1.0 - stop_bps / 10000.0)
    else:
        raw = entry * (1.0 + stop_bps / 10000.0)
    if raw <= 0:
        return None, "stop_unavailable"
    price = _round_digits(raw, digits)
    if price is None or price <= 0:
        return None, "stop_unavailable"
    if policy.protect_stop_after_rounding:
        if side == LONG and not price < entry:
            return None, "stop_rounding_collapse"
        if side == SHORT and not price > entry:
            return None, "stop_rounding_collapse"
    return price, None


def compute_take_profit(entry, side, intent, digits):
    """Optional take-profit price from an intent target_bps; else None."""
    tp_bps = None
    if isinstance(intent, dict):
        if intent.get("take_profit_bps") is not None:
            tp_bps = _num(intent.get("take_profit_bps"))
        invalidation = intent.get("invalidation")
        if tp_bps is None and isinstance(invalidation, dict):
            tp_bps = _num(invalidation.get("take_profit_bps"))
    if tp_bps is None or tp_bps <= 0 or entry is None or entry <= 0:
        return None
    raw = entry * (1.0 + tp_bps / 10000.0) if side == LONG else entry * (1.0 - tp_bps / 10000.0)
    if raw <= 0:
        return None
    return _round_digits(raw, digits)


def expiry_date_for(day_str, days, holidays=None):
    """(date_iso, source) — as_of + N business days, skipping Sat/Sun."""
    base = _date(day_str)
    if base is None or days is None:
        return None, None
    count = int(days)
    if count <= 0:
        return None, None
    try:
        from trading_calendar import add_business_days as _cal_add
    except Exception:
        _cal_add = None
    if _cal_add is not None:
        return _cal_add(base, count, None, holidays).isoformat(), "trading_calendar.add_business_days"
    current = base
    added = 0
    while added < count:
        current = current + timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current.isoformat(), "local_weekday_skip"


def _reason_sort(codes, priority):
    order_of = {code: index for index, code in enumerate(priority)}
    unique = []
    for code in codes:
        if code and code not in unique:
            unique.append(code)
    unique.sort(key=lambda item: (order_of.get(item, len(order_of)), item))
    return unique


STATUS_FOR_REASON = {
    "intent_unavailable": "unavailable",
    "intent_stale": "unavailable",
    "intent_future": "unavailable",
    "no_intent": "no_intents",
    "instrument_mismatch": "intent_invalid",
    "direction_invalid": "intent_invalid",
    "intent_invalid": "intent_invalid",
    "order_type_invalid": "intent_invalid",
    "broker_config_unavailable": "broker_config_unavailable",
    "broker_symbol_missing": "broker_config_unavailable",
    "broker_spec_invalid": "broker_config_unavailable",
    "quote_unavailable": "price_unavailable",
    "quote_invalid": "price_unavailable",
    "quote_stale": "price_unavailable",
    "stop_unavailable": "stop_unavailable",
    "stop_rounding_collapse": "stop_unavailable",
    "lot_missing": "lot_invalid",
    "lot_invalid": "lot_invalid",
    "lot_below_min": "lot_below_min",
    "expiry_missing": "expiry_missing",
}

BLOCKING_REASONS = (
    "intent_unavailable",
    "intent_stale",
    "intent_future",
    "no_intent",
    "instrument_mismatch",
    "direction_invalid",
    "intent_invalid",
    "order_type_invalid",
    "broker_config_unavailable",
    "broker_symbol_missing",
    "broker_spec_invalid",
    "quote_unavailable",
    "quote_invalid",
    "quote_stale",
    "stop_unavailable",
    "stop_rounding_collapse",
    "lot_missing",
    "lot_invalid",
    "lot_below_min",
    "expiry_missing",
)


def _check(name, status, reason=None, detail=None, value=None):
    return {
        "name": name,
        "status": status,
        "reason": reason,
        "detail": detail,
        "value": value,
    }


def _base_record(order_id, intent_ref_value, instrument, day, available, status):
    return {
        "order_id": order_id,
        "intent_ref": intent_ref_value,
        "instrument": instrument,
        "broker_symbol": None,
        "as_of": day,
        "available": available,
        "status": status,
        "side": None,
        "order_type": None,
        "horizon": None,
        "direction": None,
        "strategy_id": None,
        "lots": None,
        "notional": None,
        "entry": None,
        "stop": None,
        "take_profit": None,
        "expiry": None,
        "risk": None,
        "reason_codes": [],
        "checks": [],
        "intent": None,
        "broker": None,
        "inputs": {},
        "digest": None,
        "spec": None,
        "limits": None,
    }


def _finalize(record, spec, policy):
    record["reason_codes"] = _reason_sort(record["reason_codes"], spec.reason_priority)
    blocking = [code for code in record["reason_codes"] if code in BLOCKING_REASONS]
    if blocking:
        record["status"] = STATUS_FOR_REASON.get(blocking[0], "intent_invalid")
    elif record["status"] != "no_intents":
        record["status"] = "planned"
    record["spec"] = spec.to_dict()
    record["limits"] = dict(CAVEATS)
    payload = {key: value for key, value in record.items() if key != "digest"}
    record["digest"] = _digest(payload)
    return record


def construct_order(
    instrument,
    day,
    intent,
    broker_config=None,
    quote=None,
    cost=None,
    at=None,
    policy=None,
    spec=None,
    holidays=None,
):
    """Evaluate one 07.10 intent into one order-plan record."""
    policy = policy or OrderConstructionPolicy()
    spec = spec or OrderConstructionSpec()
    day_str = str(day)[:10]
    moment = _moment(day_str, at)
    intent = intent if isinstance(intent, dict) else {}
    inst = instrument or (intent.get("instrument") if isinstance(intent, dict) else None)
    base_ref = intent_ref(inst, intent, day_str)
    order_id = order_id_for(inst, intent, day_str) if isinstance(intent, dict) and intent else f"invalid-{inst}-{day_str}"
    record = _base_record(order_id, base_ref, inst, day_str, True, "intent_invalid")
    reasons = []
    checks = []

    # 0. intent shape ------------------------------------------------------
    direction = intent.get("direction")
    size = intent.get("size") if isinstance(intent.get("size"), dict) else None
    invalidation = intent.get("invalidation") if isinstance(intent.get("invalidation"), dict) else None
    expiry_block = intent.get("expiry") if isinstance(intent.get("expiry"), dict) else None
    entry_block = intent.get("entry") if isinstance(intent.get("entry"), dict) else None
    intent_instrument = intent.get("instrument")
    if intent_instrument is not None and inst is not None and intent_instrument != inst:
        reasons.append("instrument_mismatch")
        checks.append(_check("intent", "fail", "instrument_mismatch",
                             f"intent instrument {intent_instrument!r} != {inst!r}"))
    if direction not in SIDES:
        reasons.append("direction_invalid")
        checks.append(_check("intent", "fail", "direction_invalid", f"direction {direction!r} not long/short"))
    if size is None:
        reasons.append("intent_invalid")
        checks.append(_check("intent", "fail", "intent_invalid", "intent has no size block"))
    elif not reasons:
        checks.append(_check("intent", "pass", None, f"{direction} intent for {inst}"))

    record["side"] = direction if direction in SIDES else None
    record["direction"] = record["side"]
    record["horizon"] = intent.get("horizon")
    record["strategy_id"] = intent.get("strategy_id")
    record["intent"] = {
        "horizon": intent.get("horizon"),
        "days": intent.get("days"),
        "direction": direction,
        "strategy_id": intent.get("strategy_id"),
        "action": intent.get("action"),
        "size": size,
        "invalidation": invalidation,
        "expiry": expiry_block,
        "entry": entry_block,
        "intent_digest": intent_digest(intent),
    }

    # 1. order type --------------------------------------------------------
    entry_type = entry_block.get("type") if isinstance(entry_block, dict) else None
    order_type = None
    limit_price = None
    if entry_type == "limit":
        limit_price = _num(entry_block.get("price")) if isinstance(entry_block, dict) else None
        if limit_price is not None and limit_price > 0:
            order_type = "limit"
        else:
            reasons.append("order_type_invalid")
            checks.append(_check("order_type", "fail", "order_type_invalid", "limit intent has no limit price"))
    else:
        order_type = policy.default_order_type
    if order_type not in policy.allowed_order_types:
        reasons.append("order_type_invalid")
        order_type = None
    if order_type is not None and "order_type_invalid" not in reasons:
        checks.append(_check("order_type", "pass", None, f"order type {order_type}"))
    record["order_type"] = order_type
    if entry_type is not None and entry_type not in spec.entry_types:
        reasons.append("order_type_invalid")
        checks.append(_check("order_type", "fail", "order_type_invalid",
                             f"entry type {entry_type!r} not in {list(spec.entry_types)}"))
        record["order_type"] = None

    # 2. broker spec -------------------------------------------------------
    bspec, breason = broker_spec(inst, broker_config)
    if bspec is None:
        reasons.append(breason)
        checks.append(_check("broker", "fail", breason, f"broker config unusable for {inst}: {breason}"))
        record["broker"] = None
    else:
        record["broker_symbol"] = bspec["broker_symbol"]
        record["broker"] = bspec
        checks.append(_check("broker", "pass", None, f"{inst} -> {bspec['broker_symbol']} ({bspec['contract_size']} contract)"))

    # 3. quote -> entry price ---------------------------------------------
    entry = None
    quote_ctx = None
    if record["side"] in SIDES:
        entry, quote_ctx, qreason = quote_price(quote, record["side"], moment, policy)
        if qreason is not None:
            reasons.append(qreason)
            checks.append(_check("quote", "unavailable", qreason, "entry price not available — number not invented"))
        else:
            checks.append(_check("quote", "pass", None,
                                 f"{record['side']} entry {entry} from quote ({quote_ctx['side_taken']})"))
    else:
        quote_ctx = {"available": False, "reason": "side invalid; entry not selectable"}
    if entry is not None and order_type == "limit" and limit_price is not None:
        entry = limit_price
        if quote_ctx is not None:
            quote_ctx = {**quote_ctx, "price": limit_price, "limit_price": limit_price}

    # 4. stop price from stop_bps -----------------------------------------
    stop_bps = _num(invalidation.get("stop_bps")) if isinstance(invalidation, dict) else None
    stop_price = None
    if entry is None or stop_bps is None or stop_bps <= 0:
        reasons.append("stop_unavailable")
        checks.append(_check("stop", "unavailable", "stop_unavailable",
                             "entry price or invalidation.stop_bps missing — stop price cannot be built"))
    elif bspec is None:
        reasons.append("stop_unavailable" if "broker_spec_invalid" in reasons else "stop_unavailable")
        checks.append(_check("stop", "unavailable", "stop_unavailable", "broker digits unavailable"))
    else:
        stop_price, sreason = compute_stop(entry, record["side"], stop_bps, bspec["digits"], policy)
        if sreason is not None:
            reasons.append(sreason)
            checks.append(_check("stop", "fail", sreason,
                                 f"{record['side']} stop from {stop_bps} bps could not be placed on the protective side"))
        else:
            checks.append(_check("stop", "pass", None,
                                 f"{record['side']} stop {stop_price} = entry {entry} +/- {stop_bps} bps (digits {bspec['digits']})"))

    # 5. lots --------------------------------------------------------------
    lots = None
    lots_basis = None
    lots_raw = None
    if bspec is not None and entry is not None and record["side"] in SIDES:
        lots, lots_basis, lots_raw, lot_reasons = compute_lots(intent, bspec, entry, "quote")
        for code in lot_reasons:
            reasons.append(code)
        if lots is None and lot_reasons:
            checks.append(_check("lots", "fail", lot_reasons[0], "lot size could not be computed within broker limits"))
        elif lots is not None:
            if any(r in BLOCKING_REASONS for r in lot_reasons):
                checks.append(_check("lots", "fail", lot_reasons[0], f"lots {lots} below volume_min {bspec['volume_min']}"))
            else:
                note = f"lots {lots} from {lots_basis} (raw {round(lots_raw, 10) if lots_raw is not None else None})"
                if "lot_above_max" in lot_reasons:
                    note += f"; capped at volume_max {bspec['volume_max']}"
                checks.append(_check("lots", "pass" if "lot_above_max" not in lot_reasons else "warn",
                                     "lot_above_max" if "lot_above_max" in lot_reasons else None, note))
    elif bspec is None:
        reasons.append("lot_invalid")
        checks.append(_check("lots", "unavailable", "broker_config_unavailable", "broker spec unavailable; lot size cannot be computed"))
    else:
        checks.append(_check("lots", "unavailable", "quote_unavailable" if quote_ctx and not quote_ctx.get("available") else None,
                             "entry price unavailable; lot size cannot be computed from notional"))

    # 6. expiry ------------------------------------------------------------
    expiry_days = None
    if isinstance(expiry_block, dict):
        expiry_days = _num(expiry_block.get("days"))
    if expiry_days is None:
        expiry_days = _num(intent.get("days"))
    expiry = None
    exp_reason = None
    if expiry_days is None or expiry_days <= 0:
        reasons.append("expiry_missing")
        exp_reason = "expiry_missing"
        checks.append(_check("expiry", "fail", "expiry_missing", "intent has no expiry.days"))
    else:
        exp_day, exp_source = expiry_date_for(day_str, expiry_days, holidays)
        if exp_day is None:
            reasons.append("expiry_missing")
            exp_reason = "expiry_missing"
            checks.append(_check("expiry", "fail", "expiry_missing", "expiry date could not be computed"))
        else:
            expiry = {
                "date": exp_day,
                "days": int(expiry_days),
                "rule": policy.expiry_rule,
                "calendar_source": exp_source,
                "holidays_loaded": holidays is not None,
            }
            checks.append(_check("expiry", "pass", None,
                                 f"expiry {exp_day} = {day_str} + {int(expiry_days)} business days ({exp_source}; holidays_loaded={holidays is not None})"))

    # 7. notional / risk ---------------------------------------------------
    notional = None
    risk = None
    if lots is not None and bspec is not None and entry is not None:
        notional = round(lots * bspec["contract_size"] * entry, 4)
        stop_distance = round(abs(entry - stop_price), 10) if stop_price is not None else None
        risk_per_lot = round(stop_distance * bspec["contract_size"], 4) if stop_distance is not None else None
        risk_amount = round(risk_per_lot * lots, 4) if risk_per_lot is not None else None
        risk = {
            "stop_distance_price": stop_distance,
            "stop_bps_requested": stop_bps,
            "stop_bps_effective": round(stop_distance / entry * 10000.0, 4) if stop_distance is not None else None,
            "risk_per_lot": risk_per_lot,
            "risk_amount": risk_amount,
            "currency": bspec.get("account_currency"),
            "risk_pct": None,
            "risk_pct_available": False,
            "risk_pct_reason": "account equity is not captured on disk — risk_pct cross-check unavailable; number not invented",
        }

    record["lots"] = lots
    record["notional"] = notional
    record["entry"] = (
        {
            "type": order_type,
            "price": entry,
            "bid": quote_ctx.get("bid") if quote_ctx else None,
            "ask": quote_ctx.get("ask") if quote_ctx else None,
            "quote_time": quote_ctx.get("time") if quote_ctx else None,
            "source": "quote" if quote_ctx and quote_ctx.get("available") else None,
        }
        if entry is not None
        else None
    )
    record["stop"] = (
        {"price": stop_price, "bps": stop_bps, "digits": bspec["digits"] if bspec else None}
        if stop_price is not None
        else None
    )
    take_profit_price = (
        compute_take_profit(entry, record["side"], intent, bspec["digits"])
        if (entry is not None and bspec is not None and record["side"] in SIDES)
        else None
    )
    record["take_profit"] = (
        {"price": take_profit_price} if take_profit_price is not None else None
    )
    record["expiry"] = expiry
    record["risk"] = risk
    record["checks"] = checks
    record["reason_codes"] = reasons
    record["inputs"] = {
        "broker_config": {"available": broker_config is not None},
        "quote": quote_ctx or {"available": False},
        "cost": {
            "available": isinstance(cost, dict),
            "as_of": cost.get("as_of") if isinstance(cost, dict) else None,
            "estimated": cost.get("estimated") if isinstance(cost, dict) else None,
        },
    }
    return _finalize(record, spec, policy)


def order_plans(
    instrument,
    day,
    decision=None,
    broker_config=None,
    quote=None,
    cost=None,
    at=None,
    policy=None,
    spec=None,
    holidays=None,
):
    """All order-plan records for one instrument on one day.

    * 07.10 record missing / stale / unreadable -> one `unavailable` record
    * decision `no_trade` or `intents: []` -> one `no_intents` record
    * otherwise one record per proposed intent
    """
    policy = policy or OrderConstructionPolicy()
    spec = spec or OrderConstructionSpec()
    day_str = str(day)[:10]
    moment = _moment(day_str, at)

    if not isinstance(decision, dict):
        record = _base_record(
            f"unavailable-{instrument}-{day_str}",
            None,
            instrument,
            day_str,
            False,
            "unavailable",
        )
        record["reason_codes"] = ["intent_unavailable"]
        record["inputs"] = {"decision": {"available": False, "as_of": None}}
        record["evaluated_at"] = moment.isoformat()
        return [_finalize(record, spec, policy)]

    fresh, reason = _fresh_date(decision.get("as_of"), day_str, policy.max_source_age_days)
    if not fresh or decision.get("available") is False:
        code = "intent_unavailable" if decision.get("available") is False and fresh else (
            "intent_future" if reason and "future" in reason else "intent_stale"
        )
        record = _base_record(
            f"unavailable-{instrument}-{day_str}",
            None,
            instrument,
            day_str,
            False,
            "unavailable",
        )
        record["reason_codes"] = [code]
        record["inputs"] = {
            "decision": {"available": False, "as_of": decision.get("as_of"), "reason": reason}
        }
        record["evaluated_at"] = moment.isoformat()
        return [_finalize(record, spec, policy)]

    inst = decision.get("instrument") or instrument
    intents = decision.get("intents") if isinstance(decision.get("intents"), list) else []
    if decision.get("decision") != "propose" or not intents:
        record = _base_record(
            f"no_intents-{inst}-{day_str}",
            None,
            inst,
            day_str,
            True,
            "no_intents",
        )
        record["reason_codes"] = ["no_intent"]
        record["inputs"] = {
            "decision": {
                "available": True,
                "as_of": decision.get("as_of"),
                "decision": decision.get("decision"),
                "intents": 0,
            }
        }
        record["evaluated_at"] = moment.isoformat()
        return [_finalize(record, spec, policy)]

    records = []
    for intent in intents:
        if not isinstance(intent, dict):
            continue
        records.append(
            construct_order(
                inst,
                day_str,
                intent,
                broker_config=broker_config,
                quote=quote,
                cost=cost,
                at=at,
                policy=policy,
                spec=spec,
                holidays=holidays,
            )
        )
    return records
