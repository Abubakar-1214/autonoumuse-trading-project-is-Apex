"""Fill tracking — read broker deals (MT5), link to orders, measure slippage (08.05).

Contract: apex/08_risk_execution/05_fill_tracking/CONTEXT.md

Pure Python, zero LLM, deterministic. After 08.04 has sent (or simulated) an
order, this component records what actually filled:

  * one fill record per broker deal (MT5 `history_deals_get` shape) or paper
    fill (`fill_basis: broker_deal` / `simulated_quote`) — ticket, lots, price,
    time, commission/swap (null when absent, never zero), slippage vs the
    requested price, latency from send
  * link: explicit order_id, deal comment carrying the order_id, or magic
    (only when it maps to exactly one known order); an unmatched deal is kept
    and flagged `orphan_fill`, never silently dropped
  * partial fills: several deals for one order accumulate; the order is
    `filled` only when cumulative entry lots reach the order lots within one
    broker `volume_step`, and never when the order lots are unknown
  * idempotent: `fill_id` is unique — the same deal read twice is one fill
  * execution quality (slippage distribution, realised vs 07.06 cost model,
    reject count, latency) is recorded separately for Layer 09

Fail-closed: broker deals are live-only and no capture exists on disk today.
When expected orders exist but no deals source does, the report is
`deals_unavailable` and the orders are `unknown` for reconciliation — it never
claims "no fills". With no orders and no deals the honest answer is `no_fills`,
and nothing is invented.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

UTC = timezone.utc

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)

MODES = ("paper", "micro_live", "live")
FILL_BASES = ("broker_deal", "simulated_quote")
BROKER_DEAL = "broker_deal"
SIMULATED_QUOTE = "simulated_quote"


@dataclass(frozen=True)
class FillTrackingPolicy:
    version: str = "fill_tracking_v1"
    max_source_age_days: int = 7
    max_clock_skew_seconds: int = 60
    volume_tolerance_steps: float = 0.5
    fallback_tolerance_lots: float = 1e-6
    default_deal_mode: str = "live"
    default_simulated_mode: str = "paper"
    slippage_sign_convention: str = "positive = cost"
    statuses: tuple = ("no_fills", "filled", "partial", "deals_unavailable")
    order_statuses: tuple = ("filled", "partial", "pending", "unknown", "overfilled")

    def to_dict(self):
        return {
            "version": self.version,
            "max_source_age_days": self.max_source_age_days,
            "max_clock_skew_seconds": self.max_clock_skew_seconds,
            "volume_tolerance_steps": self.volume_tolerance_steps,
            "fallback_tolerance_lots": self.fallback_tolerance_lots,
            "default_deal_mode": self.default_deal_mode,
            "default_simulated_mode": self.default_simulated_mode,
            "slippage_sign_convention": self.slippage_sign_convention,
            "statuses": list(self.statuses),
            "order_statuses": list(self.order_statuses),
        }

    def digest(self):
        return _digest(self.to_dict())


@dataclass(frozen=True)
class FillTrackingSpec:
    fill_bases: tuple = FILL_BASES
    mt5_deal_types: tuple = ("0=buy", "1=sell")
    mt5_deal_entries: tuple = ("0=in", "1=out", "2=inout", "3=out_by")
    link_bases: tuple = ("explicit", "comment", "magic", "none")
    fee_keys: tuple = ("commission", "swap", "fee")

    def to_dict(self):
        return {
            "fill_bases": list(self.fill_bases),
            "mt5_deal_types": list(self.mt5_deal_types),
            "mt5_deal_entries": list(self.mt5_deal_entries),
            "link_bases": list(self.link_bases),
            "fee_keys": list(self.fee_keys),
            "statuses": ["no_fills", "filled", "partial", "deals_unavailable"],
            "order_statuses": ["filled", "partial", "pending", "unknown", "overfilled"],
            "slippage_formula": "buy: (fill - requested) / requested * 10000; sell: (requested - fill) / requested * 10000 (positive = cost)",
            "partial_fill_rule": "filled when cumulative entry lots >= order lots - volume_step tolerance; partial otherwise",
            "idempotency": "fill_id unique; a duplicate read is skipped, never double counted",
        }

    def digest(self):
        return _digest(self.to_dict())


CAVEATS = {
    "pure_python_zero_llm": "fill tracking is plain deterministic Python; no LLM reads, edits or fabricates fills",
    "deals_source": "broker deals come from MT5 history_deals_get (live only); no capture exists on disk yet — unavailable, never zero",
    "fail_closed": "a fill state that cannot be verified is unavailable or unknown; nothing is assumed filled",
    "no_invented_fees": "missing commission/swap fields stay null with fee_basis unavailable; zero is never assumed",
    "no_invented_slippage": "without a requested price slippage_bps is null with a reason; zero is never assumed",
    "slippage_sign": "slippage_bps positive means cost: a buy filled above the requested price, or a sell filled below it",
    "idempotent": "fill_id is unique — the same deal re-read (or re-loaded from the log) is skipped, never double counted",
    "partial_fills": "cumulative entry lots vs order lots within one volume_step; filled is never claimed when order lots are unknown",
    "orphan_fill": "a deal that matches no known order is kept and flagged orphan_fill — it is not dropped",
    "paper_separate": "paper simulated fills are tagged fill_basis=simulated_quote and mode=paper; they are never mixed into live aggregates",
    "no_look_ahead": "deal time comes from the deal itself; no wall clock, no generated timestamp",
    "latency_basis": "latency is deal time minus order send time from the routing record; missing send time -> null with a reason",
    "execution_quality": "grades are measurement only (slippage, cost model comparison, rejects) — a future Layer 09 input",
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


def _round(value, digits=8):
    if value is None:
        return None
    return round(float(value), digits)


def _digest(payload):
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 0:
            return None
        seconds = float(value) / 1000.0 if value > 1e11 else float(value)
        try:
            return datetime.fromtimestamp(seconds, UTC)
        except (OverflowError, OSError, ValueError):
            return None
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


def _iso(dt):
    if dt is None:
        return None
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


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


def _round_digits(value, digits):
    try:
        dec = Decimal(str(value))
        quantum = Decimal(1).scaleb(-int(digits))
        return float(dec.quantize(quantum, rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return None


# --------------------------------------------------------------- broker maps

def _symbol_maps(broker_config):
    """broker symbol / canonical symbol -> canonical instrument."""
    mapping = {}
    if isinstance(broker_config, dict) and isinstance(broker_config.get("symbols"), dict):
        for instrument, spec in broker_config["symbols"].items():
            if not instrument:
                continue
            mapping.setdefault(str(instrument), instrument)
            mapping.setdefault(str(instrument).upper(), instrument)
            if isinstance(spec, dict):
                symbol = spec.get("broker_symbol")
                if isinstance(symbol, str) and symbol:
                    mapping.setdefault(symbol, instrument)
                    mapping.setdefault(symbol.upper(), instrument)
    return mapping


def broker_spec_for(instrument, broker_config):
    """Broker spec row for one canonical instrument (or None)."""
    if not isinstance(broker_config, dict):
        return None
    symbols = broker_config.get("symbols")
    if not isinstance(symbols, dict):
        return None
    spec = symbols.get(instrument)
    return spec if isinstance(spec, dict) else None


def canonical_instrument(symbol, broker_config):
    if not isinstance(symbol, str) or not symbol:
        return None
    mapping = _symbol_maps(broker_config)
    return mapping.get(symbol) or mapping.get(symbol.upper())


def volume_step_for(instrument, broker_config):
    spec = broker_spec_for(instrument, broker_config)
    if spec is None:
        return None
    step = _num(spec.get("volume_step"))
    return step if step and step > 0 else None


# ------------------------------------------------------------------ parsing

_SIDE_MAP = {
    "buy": LONG,
    "long": LONG,
    "deal_type_buy": LONG,
    "sell": SHORT,
    "short": SHORT,
    "deal_type_sell": SHORT,
}

_ENTRY_MAP = {
    0: "in",
    1: "out",
    2: "inout",
    3: "out_by",
}

_ENTRY_TEXT = {
    "in": "in",
    "entry_in": "in",
    "deal_entry_in": "in",
    "out": "out",
    "entry_out": "out",
    "deal_entry_out": "out",
    "inout": "inout",
    "in_out": "inout",
    "entry_inout": "inout",
    "deal_entry_inout": "inout",
    "out_by": "out_by",
    "entry_out_by": "out_by",
    "deal_entry_out_by": "out_by",
}


def _side(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value == 0:
            return LONG
        if value == 1:
            return SHORT
        return None
    return _SIDE_MAP.get(str(value).strip().lower())


def _entry_kind(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _ENTRY_MAP.get(int(value))
    return _ENTRY_TEXT.get(str(value).strip().lower())


def _fill_side(raw):
    for key in ("side", "deal_type", "type"):
        if key not in raw:
            continue
        value = raw[key]
        if key == "type" and isinstance(value, str) and value.strip().lower() not in _SIDE_MAP:
            continue
        side = _side(value)
        if side is not None:
            return side
    return None


def _fill_time(raw):
    for key in ("deal_time", "time_iso", "fill_time", "ts"):
        parsed = _parse_dt(raw.get(key))
        if parsed is not None:
            return parsed
    if _num(raw.get("time")) is not None:
        parsed = _parse_dt(raw.get("time"))
        if parsed is not None:
            return parsed
    if _num(raw.get("time_msc")) is not None:
        parsed = _parse_dt(_num(raw.get("time_msc")))
        if parsed is not None:
            return parsed
    for key in ("time_ms", "deal_time_ms", "timestamp_ms"):
        value = _num(raw.get(key))
        if value is not None:
            parsed = _parse_dt(value)
            if parsed is not None:
                return parsed
    return None


def _fill_basis(raw):
    declared = raw.get("fill_basis")
    if declared in FILL_BASES:
        return declared
    if any(key in raw for key in ("ticket", "position_id", "entry", "magic", "symbol")):
        return BROKER_DEAL
    if raw.get("broker_deal") is not None:
        return BROKER_DEAL
    if raw.get("simulated") or raw.get("quote_time") is not None or raw.get("mode") == "paper":
        return SIMULATED_QUOTE
    return None


def normalize_order(raw, broker_config=None):
    """Normalise one order source (routing record, plan, or explicit order) for linking."""
    if not isinstance(raw, dict):
        return None, "order_invalid"
    order_id = raw.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        return None, "order_id_missing"
    order_id = order_id.strip()
    request = raw.get("request") if isinstance(raw.get("request"), dict) else {}

    side = None
    for candidate in (raw.get("side"), request.get("side"), raw.get("direction")):
        side = _side(candidate)
        if side is not None:
            break
    if side is None:
        for candidate in (request.get("type"), raw.get("type")):
            if (
                isinstance(candidate, (int, float))
                and not isinstance(candidate, bool)
                and int(candidate) in (0, 1)
            ):
                side = _side(int(candidate))
                break

    lots = None
    for candidate in (raw.get("lots"), request.get("volume"), request.get("lots"), raw.get("volume")):
        number = _num(candidate)
        if number is not None and number > 0:
            lots = number
            break

    requested = None
    entry_block = raw.get("entry") if isinstance(raw.get("entry"), dict) else None
    candidates = [raw.get("requested_price")]
    if "price" in raw:
        candidates.append(raw.get("price"))
    if request:
        candidates.extend([request.get("price"), request.get("requested_price")])
    if entry_block is not None:
        candidates.append(entry_block.get("price"))
    for candidate in candidates:
        number = _num(candidate)
        if number is not None and number > 0:
            requested = number
            break

    instrument = raw.get("instrument")
    broker_symbol = raw.get("broker_symbol") or raw.get("symbol")
    if not broker_symbol and request:
        broker_symbol = request.get("symbol") or request.get("broker_symbol")
    if not instrument and isinstance(broker_symbol, str):
        instrument = canonical_instrument(broker_symbol, broker_config)
    if instrument and not broker_symbol:
        spec = broker_spec_for(instrument, broker_config)
        if spec is not None and isinstance(spec.get("broker_symbol"), str):
            broker_symbol = spec["broker_symbol"]

    sent_at = None
    sent_basis = None
    for key in ("sent_at", "submitted_at", "evaluated_at"):
        parsed = _parse_dt(raw.get(key))
        if parsed is not None:
            sent_at = parsed
            sent_basis = key
            break

    mode = raw.get("mode") if raw.get("mode") in MODES else None
    magic = raw.get("magic")
    if magic is None and request:
        magic = request.get("magic")
    status = raw.get("status") if isinstance(raw.get("status"), str) else None

    return {
        "order_id": order_id,
        "instrument": instrument,
        "broker_symbol": broker_symbol,
        "side": side,
        "lots": lots,
        "requested_price": requested,
        "sent_at": sent_at,
        "sent_at_basis": sent_basis,
        "mode": mode,
        "magic": magic,
        "status": status,
    }, None


def link_order(raw, orders_map):
    """(order_id, link_basis, matched) — explicit id, deal comment, or unique magic."""
    explicit = raw.get("order_id")
    if isinstance(explicit, str) and explicit.strip():
        oid = explicit.strip()
        return oid, "explicit", oid in orders_map
    comment = raw.get("comment")
    if isinstance(comment, str) and comment.strip():
        text = comment.strip()
        if text in orders_map:
            return text, "comment", True
        matches = [oid for oid in orders_map if oid and oid in text]
        if len(matches) == 1:
            return matches[0], "comment", True
        if len(matches) > 1:
            return None, "comment", False
        for token in text.replace(";", " ").replace(",", " ").split():
            if token.startswith("ord-"):
                return token, "comment", token in orders_map
    magic = raw.get("magic")
    if magic is not None:
        magic_matches = [oid for oid, order in orders_map.items() if order.get("magic") == magic]
        if len(magic_matches) == 1:
            return magic_matches[0], "magic", True
    return None, "none", False


def _normalize_fill_id(raw, fill_basis, order_id, deal_dt, lots, price):
    fill_id = raw.get("fill_id")
    if isinstance(fill_id, str) and fill_id.strip():
        return fill_id.strip()
    ticket = raw.get("ticket")
    if ticket is not None and str(ticket).strip():
        return f"deal-{str(ticket).strip()}"
    broker_deal = raw.get("broker_deal")
    if broker_deal is not None and str(broker_deal).strip():
        return f"deal-{str(broker_deal).strip()}"
    if fill_basis == SIMULATED_QUOTE or order_id:
        return "fill-" + _digest(
            {
                "order_id": order_id,
                "deal_time": _iso(deal_dt),
                "lots": lots,
                "price": price,
                "fill_basis": fill_basis,
            }
        )
    return None


def slippage_bps(fill_price, requested_price, side):
    """Slippage in bps of the requested price; positive = cost."""
    fill = _num(fill_price)
    requested = _num(requested_price)
    if fill is None or requested is None or fill <= 0 or requested <= 0:
        return None
    direction = _side(side)
    if direction == LONG:
        raw = (fill - requested) / requested * 10000.0
    elif direction == SHORT:
        raw = (requested - fill) / requested * 10000.0
    else:
        return None
    return round(raw, 4)


def build_fill(raw, orders_map=None, broker_config=None, policy=None):
    """Build one fill record from a broker deal or paper fill. (fill, reject)."""
    policy = policy or FillTrackingPolicy()
    orders_map = orders_map or {}

    def _reject(reason, detail=None):
        return None, {
            "reason": reason,
            "detail": detail,
            "index": raw.get("__index") if isinstance(raw, dict) else None,
        }

    if not isinstance(raw, dict):
        return _reject("fill_not_object", "fill input must be an object")
    basis = _fill_basis(raw)
    if basis is None:
        return _reject("fill_basis_unknown", "cannot tell broker_deal from simulated_quote")

    deal_dt = _fill_time(raw)
    if deal_dt is None:
        return _reject("deal_time_missing", "fill has no parseable deal time")
    lots = None
    for key in ("volume", "lots"):
        number = _num(raw.get(key))
        if number is not None and number > 0:
            lots = number
            break
    if lots is None:
        return _reject("volume_invalid", "fill volume/lots missing or non-positive")
    price = _num(raw.get("price"))
    if price is None or price <= 0:
        return _reject("price_invalid", "fill price missing or non-positive")

    symbol = raw.get("symbol") or raw.get("broker_symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        symbol = None
    instrument = raw.get("instrument")
    if not isinstance(instrument, str) or not instrument.strip():
        instrument = None
    if instrument is None and symbol is not None:
        instrument = canonical_instrument(symbol, broker_config)
    if instrument is not None and symbol is None:
        spec = broker_spec_for(instrument, broker_config)
        if spec is not None and isinstance(spec.get("broker_symbol"), str):
            symbol = spec["broker_symbol"]

    side = _fill_side(raw)
    entry_kind = _entry_kind(raw.get("entry"))
    if entry_kind is None and isinstance(raw.get("deal_entry"), str):
        entry_kind = _entry_kind(raw.get("deal_entry"))
    if entry_kind is None and basis == SIMULATED_QUOTE:
        entry_kind = "in"

    order_id, link_basis, order_matched = link_order(raw, orders_map)
    order = orders_map.get(order_id) if order_id else None
    if order_id is None and link_basis == "comment":
        link_basis = "ambiguous_comment"

    flags = []
    if order is None:
        flags.append("orphan_fill")
    if side is None:
        flags.append("side_unknown")
    if instrument is None:
        flags.append("instrument_unknown")
    if entry_kind is None:
        flags.append("entry_unknown")

    mode = raw.get("mode") if raw.get("mode") in MODES else None
    if order is not None:
        if order.get("instrument") and instrument is not None and order["instrument"] != instrument:
            flags.append("instrument_mismatch")
        if order.get("mode") and mode is not None and order["mode"] != mode:
            flags.append("mode_mismatch")
        instrument = instrument or order.get("instrument")
        symbol = symbol or order.get("broker_symbol")
        side = side or order.get("side")
        if mode is None:
            mode = order.get("mode")
    if mode is None:
        mode = policy.default_deal_mode if basis == BROKER_DEAL else policy.default_simulated_mode

    requested = _num(raw.get("requested_price"))
    if requested is not None and requested <= 0:
        requested = None
    if requested is None and order is not None and entry_kind == "in":
        requested = order.get("requested_price")

    if entry_kind != "in":
        slip = None
        slip_reason = "not_entry_deal"
    elif requested is None:
        slip = None
        slip_reason = "requested_price_unavailable"
    elif side is None:
        slip = None
        slip_reason = "side_unavailable"
    else:
        slip = slippage_bps(price, requested, side)
        slip_reason = None if slip is not None else "slippage_unavailable"

    sent_at = order.get("sent_at") if order is not None else _parse_dt(raw.get("sent_at"))
    sent_at_basis = order.get("sent_at_basis") if order is not None else ("sent_at" if sent_at else None)
    latency_ms = None
    latency_reason = None
    if sent_at is not None:
        delta_ms = (deal_dt - sent_at).total_seconds() * 1000.0
        if delta_ms < -policy.max_clock_skew_seconds * 1000.0:
            latency_reason = "deal_before_send"
            flags.append("deal_before_send")
        else:
            latency_ms = max(0, int(round(delta_ms)))
    else:
        latency_reason = "sent_at_unavailable"

    fees = {}
    fee_basis = {"source": basis, "note": "missing fee fields stay null (unavailable); zero is never assumed"}
    for key in ("commission", "swap", "fee"):
        value = _num(raw.get(key)) if key in raw else None
        fees[key] = value
        fee_basis[key] = "provided" if value is not None else "unavailable"
    if any(fee_basis[key] == "unavailable" for key in ("commission", "swap", "fee")):
        flags.append("fee_unavailable")

    fill_id = _normalize_fill_id(raw, basis, order_id, deal_dt, lots, price)
    if fill_id is None:
        return _reject("fill_id_missing", "no fill_id, deal ticket or broker deal reference")

    if order_id is None:
        orphan_reason = "unlinked_fill"
    elif order is None or not order_matched:
        orphan_reason = "orphan_fill"
    else:
        orphan_reason = None

    retcode = raw.get("retcode")
    if isinstance(retcode, bool) or (retcode is not None and not isinstance(retcode, (int, str))):
        retcode = None

    fill = {
        "fill_id": fill_id,
        "order_id": order_id,
        "mode": mode,
        "instrument": instrument,
        "broker_symbol": symbol,
        "side": side,
        "lots": _round(lots, 8),
        "price": price,
        "commission": fees["commission"],
        "swap": fees["swap"],
        "fee": fees["fee"],
        "fee_basis": fee_basis,
        "deal_time": _iso(deal_dt),
        "retcode": retcode,
        "status": "filled",
        "slippage_bps": slip,
        "slippage_reason": slip_reason,
        "requested_price": requested,
        "fill_basis": basis,
        "deal_entry": entry_kind,
        "linked": order is not None,
        "link_basis": link_basis,
        "orphan": order is None,
        "orphan_reason": orphan_reason,
        "latency_ms": latency_ms,
        "latency_reason": latency_reason,
        "sent_at": _iso(sent_at),
        "sent_at_basis": sent_at_basis,
        "broker_deal": raw.get("ticket") if raw.get("ticket") is not None else raw.get("broker_deal"),
        "broker_order": raw.get("order") if raw.get("order") is not None else raw.get("broker_order"),
        "position_id": raw.get("position_id"),
        "comment": raw.get("comment") if isinstance(raw.get("comment"), str) else None,
        "magic": raw.get("magic") if raw.get("magic") is not None else None,
        "flags": sorted(set(flags)),
    }
    return fill, None


# ------------------------------------------------------------------ aggregate

def _slippage_stats(values):
    if not values:
        return {
            "n": 0,
            "mean_bps": None,
            "median_bps": None,
            "p95_bps": None,
            "worst_bps": None,
            "best_bps": None,
        }
    ordered = sorted(values)
    n = len(ordered)
    p95_index = max(0, min(n - 1, int(math.ceil(0.95 * n)) - 1))
    return {
        "n": n,
        "mean_bps": round(sum(ordered) / n, 4),
        "median_bps": round(statistics.median(ordered), 4),
        "p95_bps": round(ordered[p95_index], 4),
        "worst_bps": round(ordered[-1], 4),
        "best_bps": round(ordered[0], 4),
    }


def _weighted_average(pairs):
    total_weight = sum(weight for _, weight in pairs)
    if total_weight <= 0:
        return None
    return round(sum(value * weight for value, weight in pairs) / total_weight, 4)


def aggregate_orders(fills, orders, broker_config=None, policy=None, deals_available=True):
    """Per-order aggregates (always one row per expected order and per linked fill)."""
    policy = policy or FillTrackingPolicy()
    orders_by_id = {o["order_id"]: o for o in orders}
    grouped = {}
    for fill in fills:
        oid = fill.get("order_id")
        if oid is None:
            continue
        grouped.setdefault(oid, []).append(fill)

    rows = []
    for oid in sorted(set(orders_by_id) | set(grouped)):
        order = orders_by_id.get(oid)
        order_fills = sorted(
            grouped.get(oid, []), key=lambda f: (f.get("deal_time") or "", f.get("fill_id") or "")
        )
        entry_fills = [f for f in order_fills if f.get("deal_entry") == "in"]
        filled_lots = round(sum(f["lots"] for f in entry_fills), 8)
        order_lots = order.get("lots") if order is not None else None
        instrument = (order or {}).get("instrument") or next(
            (f.get("instrument") for f in order_fills if f.get("instrument")), None
        )
        broker_symbol = (order or {}).get("broker_symbol") or next(
            (f.get("broker_symbol") for f in order_fills if f.get("broker_symbol")), None
        )
        mode = (order or {}).get("mode")
        if mode is None:
            mode = next((f.get("mode") for f in order_fills if f.get("mode")), None)
        side = (order or {}).get("side") or next(
            (f.get("side") for f in entry_fills if f.get("side")), None
        )
        step = volume_step_for(instrument, broker_config) if instrument else None
        flags = []

        if order is None:
            flags.append("orphan_fill")
        if not deals_available:
            status = "unknown"
            flags.append("deals_unavailable")
        elif not order_fills:
            if order_lots is None or order_lots <= 0:
                status = "unknown"
                flags.append("order_lots_unavailable")
            else:
                status = "pending"
        elif order_lots is None or order_lots <= 0:
            status = "partial"
            flags.append("order_lots_unavailable")
        else:
            tolerance = step if step is not None else policy.fallback_tolerance_lots
            tolerance = tolerance * policy.volume_tolerance_steps
            if filled_lots > order_lots + tolerance:
                status = "overfilled"
                flags.append("overfill")
            elif filled_lots >= order_lots - tolerance:
                status = "filled"
            else:
                status = "partial"
        if order_fills and not entry_fills:
            flags.append("no_entry_fills")
        if any(f.get("deal_entry") is None for f in order_fills):
            flags.append("entry_unknown_fill")

        if order_fills:
            weights = sum(f["lots"] for f in entry_fills)
            avg_price = (
                round(sum(f["price"] * f["lots"] for f in entry_fills) / weights, 8)
                if weights > 0
                else None
            )
            slips = [
                (f["slippage_bps"], f["lots"])
                for f in entry_fills
                if f.get("slippage_bps") is not None
            ]
            avg_slippage = _weighted_average(slips) if slips else None
        else:
            avg_price = None
            avg_slippage = None

        requested_price = (order or {}).get("requested_price")
        if requested_price is None:
            requested_price = next(
                (f.get("requested_price") for f in entry_fills if f.get("requested_price") is not None),
                None,
            )
        remaining = None
        if order_lots is not None and order_lots > 0:
            remaining = round(max(order_lots - filled_lots, 0.0), 8)
        overfill = None
        if order_lots is not None and order_lots > 0:
            overfill = round(max(filled_lots - order_lots, 0.0), 8)

        rows.append(
            {
                "order_id": oid,
                "known_order": order is not None,
                "instrument": instrument,
                "broker_symbol": broker_symbol,
                "mode": mode,
                "side": side,
                "order_lots": _round(order_lots, 8) if order_lots is not None else None,
                "filled_lots": filled_lots,
                "remaining_lots": remaining,
                "overfill_lots": overfill,
                "fill_count": len(order_fills),
                "entry_fill_count": len(entry_fills),
                "avg_fill_price": avg_price,
                "requested_price": requested_price,
                "slippage_bps": avg_slippage,
                "first_fill_time": order_fills[0].get("deal_time") if order_fills else None,
                "last_fill_time": order_fills[-1].get("deal_time") if order_fills else None,
                "status": status,
                "complete": status == "filled",
                "unknown": status == "unknown",
                "orphan": order is None,
                "flags": sorted(set(flags)),
            }
        )
    return rows


def _report_status(fills, by_order, deals_available, expected_orders):
    """(status, reason) for a day report."""
    if not deals_available and not fills:
        if expected_orders:
            return "deals_unavailable", "deals_unavailable_for_expected_orders"
        return "no_fills", "no_orders_and_no_deals_source"
    if not fills:
        return "no_fills", "no_fills_recorded"
    unlinked = any(f.get("order_id") is None for f in fills)
    if unlinked:
        return "partial", "unlinked_fills_present"
    if any(row["status"] != "filled" for row in by_order):
        return "partial", "some_orders_not_filled"
    return "filled", "all_orders_filled"


def _inputs_summary(deals, orders, fills, existing_fills, costs, broker_config):
    return {
        "broker_config": {"available": isinstance(broker_config, dict)},
        "deals": {
            "available": deals is not None,
            "count": len(deals) if isinstance(deals, list) else 0,
            "source": "broker_deal_capture",
        },
        "orders": {"count": len(orders) if isinstance(orders, list) else 0},
        "fills_input": {"count": len(fills) if isinstance(fills, list) else 0},
        "existing_fills": {"count": len(existing_fills) if isinstance(existing_fills, list) else 0},
        "cost_models": {
            "available": [inst for inst, rec in (costs or {}).items() if isinstance(rec, dict)],
            "missing": [inst for inst in ("EURUSD", "XAUUSD") if inst not in (costs or {})],
        },
    }


def _merge_and_dedupe(raw_fills, existing_fills):
    merged = {}
    existing_count = 0
    for fill in existing_fills or []:
        if isinstance(fill, dict) and isinstance(fill.get("fill_id"), str) and fill["fill_id"].strip():
            merged[fill["fill_id"].strip()] = fill
            existing_count += 1
    duplicates = 0
    new_fill_ids = []
    for fill in raw_fills:
        fid = fill["fill_id"]
        if fid in merged:
            duplicates += 1
            continue
        merged[fid] = fill
        new_fill_ids.append(fid)
    ordered = sorted(merged.values(), key=lambda f: (f.get("deal_time") or "", f.get("fill_id") or ""))
    return ordered, new_fill_ids, existing_count, duplicates


def build_report(
    as_of,
    *,
    deals=None,
    orders=None,
    fills=None,
    existing_fills=None,
    broker_config=None,
    costs=None,
    policy=None,
    spec=None,
    at=None,
):
    """Build the day fill report. `deals=None` means the deals source is unavailable."""
    policy = policy or FillTrackingPolicy()
    spec = spec or FillTrackingSpec()
    day = str(as_of)[:10]
    moment = _moment(day, at)

    orders_norm = []
    order_rejects = []
    seen_orders = set()
    for index, raw in enumerate(orders or []):
        record, reason = normalize_order(raw, broker_config)
        if record is None:
            order_rejects.append({"index": index, "source": "order", "reason": reason, "detail": None})
            continue
        if record["order_id"] in seen_orders:
            continue
        seen_orders.add(record["order_id"])
        orders_norm.append(record)
    expected_orders = [
        o for o in orders_norm if o.get("status") not in ("blocked", "rejected", "rejected_by_broker")
    ]
    orders_map = {o["order_id"]: o for o in expected_orders}

    raw_fills = []
    rejects = list(order_rejects)
    if deals is not None:
        for index, raw in enumerate(deals):
            if isinstance(raw, dict):
                raw = {**raw, "__index": index}
            fill, reject = build_fill(raw, orders_map, broker_config, policy)
            if reject is not None:
                rejects.append({"source": "deal", **reject})
            else:
                raw_fills.append(fill)
    for index, raw in enumerate(fills or []):
        if isinstance(raw, dict):
            raw = {**raw, "__index": index}
        fill, reject = build_fill(raw, orders_map, broker_config, policy)
        if reject is not None:
            rejects.append({"source": "fill", **reject})
        else:
            raw_fills.append(fill)

    all_fills, new_fill_ids, existing_count, duplicates = _merge_and_dedupe(
        raw_fills, existing_fills
    )
    deals_available = deals is not None or bool(all_fills)
    by_order = aggregate_orders(
        all_fills, expected_orders, broker_config=broker_config, policy=policy,
        deals_available=deals_available,
    )

    status, reason = _report_status(all_fills, by_order, deals_available, bool(expected_orders))
    available = deals is not None or bool(all_fills)

    mode_counts = {}
    for fill in all_fills:
        key = fill.get("mode") or "unknown"
        mode_counts[key] = mode_counts.get(key, 0) + 1

    entry_slips = [f["slippage_bps"] for f in all_fills if f.get("slippage_bps") is not None]
    order_lots_values = [row["order_lots"] for row in by_order if row.get("order_lots") is not None]
    summary = {
        "fills": len(all_fills),
        "fills_new": len(new_fill_ids),
        "fills_existing": existing_count,
        "duplicates_skipped": duplicates,
        "fills_rejected": sum(1 for r in rejects if r.get("source") in ("deal", "fill")),
        "orders_expected": len(expected_orders),
        "orders_in_report": len(by_order),
        "filled_orders": sum(1 for r in by_order if r["status"] == "filled"),
        "partial_orders": sum(1 for r in by_order if r["status"] == "partial"),
        "pending_orders": sum(1 for r in by_order if r["status"] == "pending"),
        "unknown_orders": sum(1 for r in by_order if r["status"] == "unknown"),
        "overfilled_orders": sum(1 for r in by_order if r["status"] == "overfilled"),
        "orphan_fills": sum(1 for f in all_fills if f.get("orphan")),
        "unlinked_fills": sum(1 for f in all_fills if f.get("order_id") is None),
        "filled_lots": round(sum(row["filled_lots"] for row in by_order), 8),
        "order_lots": round(sum(order_lots_values), 8) if order_lots_values else None,
        "modes": mode_counts,
        "slippage": _slippage_stats(entry_slips),
        "fees_complete": all(
            f.get("commission") is not None and f.get("swap") is not None for f in all_fills
        )
        if all_fills
        else None,
    }

    report = {
        "as_of": day,
        "scope": "day",
        "available": available,
        "status": status,
        "reason": reason,
        "fills": all_fills,
        "by_order": by_order,
        "summary": summary,
        "rejected": rejects,
        "inputs": _inputs_summary(deals, orders, fills, existing_fills, costs, broker_config),
        "evaluated_at": moment.isoformat(),
        "spec": spec.to_dict(),
        "limits": dict(CAVEATS),
    }
    payload = {key: value for key, value in report.items() if key != "digest"}
    report["digest"] = _digest(payload)
    return report


def order_report(row, fills, day, policy=None, spec=None):
    """Aggregate report for one order (`fills/<order_id>.json`)."""
    policy = policy or FillTrackingPolicy()
    spec = spec or FillTrackingSpec()
    order_fills = [f for f in fills if f.get("order_id") == row["order_id"]]
    status_map = {
        "filled": "filled",
        "partial": "partial",
        "overfilled": "partial",
        "pending": "no_fills",
        "unknown": "deals_unavailable",
    }
    status = status_map.get(row["status"], "no_fills")
    reason = {
        "filled": "order_filled",
        "partial": "order_partially_filled",
        "overfilled": "order_overfilled",
        "pending": "no_fill_yet",
        "unknown": "fill_state_unknown",
    }.get(row["status"], "fill_state_unknown")
    summary = {
        "order_id": row["order_id"],
        "order_lots": row["order_lots"],
        "filled_lots": row["filled_lots"],
        "remaining_lots": row["remaining_lots"],
        "fill_count": row["fill_count"],
        "avg_fill_price": row["avg_fill_price"],
        "slippage_bps": row["slippage_bps"],
        "flags": list(row.get("flags") or []),
    }
    record = {
        "as_of": str(day)[:10],
        "scope": "order",
        "order_id": row["order_id"],
        "instrument": row["instrument"],
        "broker_symbol": row["broker_symbol"],
        "available": True,
        "status": status,
        "order_status": row["status"],
        "reason": reason,
        "fills": order_fills,
        "by_order": [row],
        "summary": summary,
        "spec": spec.to_dict(),
        "limits": dict(CAVEATS),
    }
    payload = {key: value for key, value in record.items() if key != "digest"}
    record["digest"] = _digest(payload)
    return record


def execution_quality(as_of, fills, orders=None, costs=None, rejected=None, policy=None, spec=None):
    """Execution quality grade for one day (`grades/<date>.json`)."""
    policy = policy or FillTrackingPolicy()
    spec = spec or FillTrackingSpec()
    day = str(as_of)[:10]
    fills = [f for f in (fills or []) if isinstance(f, dict)]
    orders = [o for o in (orders or []) if isinstance(o, dict)]

    all_slips = [f["slippage_bps"] for f in fills if f.get("slippage_bps") is not None]
    instruments = sorted({f.get("instrument") for f in fills if f.get("instrument")})
    per_instrument = {}
    modeled_bps = {}
    realized_mean = {}
    excess_bps = {}

    for instrument in instruments:
        rows = [f for f in fills if f.get("instrument") == instrument]
        slips = [f["slippage_bps"] for f in rows if f.get("slippage_bps") is not None]
        stats = _slippage_stats(slips)
        commissions = [f.get("commission") for f in rows]
        commission_complete = all(value is not None for value in commissions)
        commission_total = (
            round(sum(float(value) for value in commissions), 6) if commission_complete else None
        )
        swaps = [f.get("swap") for f in rows]
        swap_complete = all(value is not None for value in swaps)
        swap_total = round(sum(float(value) for value in swaps), 6) if swap_complete else None
        model = (costs or {}).get(instrument)
        model_slip = None
        if isinstance(model, dict) and isinstance(model.get("base"), dict):
            model_slip = _num(model["base"].get("slippage_bps"))
        excess = None
        if model_slip is not None and stats["mean_bps"] is not None:
            excess = round(stats["mean_bps"] - model_slip, 4)
        if model_slip is not None:
            modeled_bps[instrument] = model_slip
        if stats["mean_bps"] is not None:
            realized_mean[instrument] = stats["mean_bps"]
        if excess is not None:
            excess_bps[instrument] = excess
        modes = {}
        for f in rows:
            key = f.get("mode") or "unknown"
            modes[key] = modes.get(key, 0) + 1
        per_instrument[instrument] = {
            "fills": len(rows),
            "entry_fills": sum(1 for f in rows if f.get("deal_entry") == "in"),
            "slippage": stats,
            "modes": modes,
            "commission_total": commission_total,
            "commission_complete": commission_complete,
            "swap_total": swap_total,
            "swap_complete": swap_complete,
            "modeled_slippage_bps": model_slip,
            "excess_vs_model_bps": excess,
        }

    reject_rows = [r for r in (rejected or []) if isinstance(r, dict)]
    deal_rejects = [r for r in reject_rows if r.get("source") in ("deal", "fill")]
    broker_rejects = [o for o in orders if o.get("status") in ("rejected", "rejected_by_broker")]
    blocked_routes = [o for o in orders if o.get("status") == "blocked"]
    rejects = {
        "count": len(deal_rejects) + len(broker_rejects),
        "deal_rejects": len(deal_rejects),
        "broker_rejects": len(broker_rejects),
        "blocked_routes": len(blocked_routes),
        "details": deal_rejects[:10],
    }

    latencies = [f["latency_ms"] for f in fills if f.get("latency_ms") is not None]
    latency = {
        "n": len(latencies),
        "median_ms": round(statistics.median(latencies), 1) if latencies else None,
        "max_ms": max(latencies) if latencies else None,
        "min_ms": min(latencies) if latencies else None,
    }

    model_available = bool(modeled_bps)
    quality = {
        "as_of": day,
        "available": True,
        "status": "graded" if fills else "no_fills",
        "fills": len(fills),
        "slippage": _slippage_stats(all_slips),
        "cost_vs_model": {
            "available": model_available,
            "modeled_slippage_bps": modeled_bps,
            "realized_mean_bps": realized_mean,
            "excess_bps": excess_bps,
            "reason": None if model_available else "cost_model_unavailable",
        },
        "rejects": rejects,
        "latency": latency,
        "per_instrument": per_instrument,
        "reason": "fills_graded" if fills else "no_fills_to_grade",
        "spec": spec.to_dict(),
        "limits": dict(CAVEATS),
    }
    payload = {key: value for key, value in quality.items() if key != "digest"}
    quality["digest"] = _digest(payload)
    return quality


def load_fill_log(path):
    """Read existing fill lines (JSONL); unreadable lines are ignored, not invented."""
    from pathlib import Path

    target = Path(path)
    if not target.exists():
        return []
    rows = []
    try:
        for line in target.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and isinstance(record.get("fill_id"), str):
                rows.append(record)
    except OSError:
        return []
    return rows
