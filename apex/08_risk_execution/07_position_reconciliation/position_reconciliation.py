"""Position reconciliation — internal expected book vs broker positions.

Contract: apex/08_risk_execution/07_position_reconciliation/CONTEXT.md

Pure Python, zero LLM. Compares the internal expected position book (08.06 open
trades / 08.05 fills) with the broker's actual positions and open orders
(MT5 live capture), and emits the account snapshot Layer 07 / 08 consumers ask
for.

Status values:
    clean        books matched (or paper book only and broker flat)
    mismatch     one or more differences — alert + kill switch trip
    no_book      internal book and broker book both empty, no open orders
    unavailable  broker snapshot missing/stale/disconnected or internal record unreadable

Fail-closed: a broker bridge that did not answer is never read as "flat", and
an internal record that cannot be parsed is never read as "no position".
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

UTC = timezone.utc

LONG = "long"
SHORT = "short"

OPEN_STATES = ("open", "partially_closed", "closing")
CLOSED_STATES = ("closed", "stopped_out", "expired", "cancelled")

LIMITS = {
    "broker_is_truth": "broker positions/account come from the live MT5 bridge or an explicit snapshot file; a bridge that did not answer is unavailable, never flat",
    "internal_is_expected": "internal book is 08.06 trade records in an open state; fills without lifecycle trades make the internal book unverifiable",
    "paper_not_compared": "paper positions live only in the internal book; they are reported separately and never compared with broker positions",
    "symbol_mapping": "broker symbols (EURUSDm / XAUUSDm) map to canonical instruments via the broker config; an unmapped broker symbol is a mismatch",
    "lots_tolerance": "lots difference is tolerated up to volume_step * lots_tolerance_steps (0.5 step default)",
    "entry_tolerance": "entry difference is tolerated up to entry_tolerance_bps (5 bps default) on the broker entry",
    "margin_level_definition": "margin_level_pct is null when margin_used is 0 — MT5 reports 0.0 on a flat account, which is undefined, not a 0% level",
    "account_fields_not_invented": "day_pnl_pct, drawdown_pct and peak_equity stay null unless the capture carries them (account_info() does not)",
    "no_credentials": "account snapshot carries whitelisted numbers only — login, server credentials and balances stay out of the record except the whitelisted fields",
    "mismatch_trips_kill_switch": "a mismatch record carries alert.trigger reconciliation_mismatch; the run tool arms 08.08 kill switch with the same recon record",
    "no_look_ahead": "broker snapshot as_of must not be in the future and must be fresh (<= max_broker_age_minutes); stale snapshots are refused",
}


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _first_num(*candidates):
    for candidate in candidates:
        number = _num(candidate)
        if number is not None:
            return number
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
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


@dataclass(frozen=True)
class ReconSpec:
    entry_tolerance_bps: float = 5.0
    lots_tolerance_steps: float = 0.5
    default_volume_step: float = 0.01
    max_broker_age_minutes: int = 60
    default_mode: str = "paper"
    modes: tuple = ("paper", "micro_live", "live")

    def to_dict(self):
        return spec_summary(self)


def spec_summary(spec):
    return {
        "entry_tolerance_bps": spec.entry_tolerance_bps,
        "lots_tolerance_steps": spec.lots_tolerance_steps,
        "default_volume_step": spec.default_volume_step,
        "max_broker_age_minutes": spec.max_broker_age_minutes,
        "default_mode": spec.default_mode,
        "modes": list(spec.modes),
        "statuses": ["clean", "mismatch", "no_book", "unavailable"],
        "writes": {
            "recon": "recon/<date>.json",
            "account": "recon/account/<date>.json",
        },
    }


def _digest(payload):
    body = {
        key: value
        for key, value in payload.items()
        if key not in ("digest", "schema", "schema_version")
    }
    blob = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _labeled(items):
    """Accept [(label, record), ...] or plain records (label = #index)."""
    for index, item in enumerate(items or []):
        if (
            isinstance(item, (tuple, list))
            and len(item) == 2
            and isinstance(item[0], str)
        ):
            yield item[0], item[1]
        else:
            yield f"#{index}", item


# ------------------------------------------------------------------ symbols


def symbol_maps(broker_config):
    """(canonical -> broker_symbol, UPPER symbol -> canonical) from broker config."""
    to_broker, to_canonical = {}, {}
    symbols = broker_config.get("symbols") if isinstance(broker_config, dict) else None
    if isinstance(symbols, dict):
        for canonical, block in symbols.items():
            if not isinstance(canonical, str) or not canonical.strip():
                continue
            canonical_name = canonical.strip()
            to_canonical[canonical_name.upper()] = canonical_name
            if isinstance(block, dict):
                broker_symbol = block.get("broker_symbol")
                if isinstance(broker_symbol, str) and broker_symbol.strip():
                    to_broker[canonical_name] = broker_symbol.strip()
                    to_canonical[broker_symbol.strip().upper()] = canonical_name
    return to_broker, to_canonical


def _canonical(symbol, to_canonical):
    if not isinstance(symbol, str) or not symbol.strip():
        return None
    return to_canonical.get(symbol.strip().upper())


def _normalize_direction(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if float(value).is_integer():
            code = int(value)
            if code == 0:
                return LONG
            if code == 1:
                return SHORT
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("long", "buy", "b", "0"):
            return LONG
        if text in ("short", "sell", "s", "1"):
            return SHORT
    return None


def _trade_mode(value, default):
    if value is None or (isinstance(value, str) and not value.strip()):
        base = default if isinstance(default, str) else "paper"
        text = base.strip().lower()
    elif isinstance(value, str):
        text = value.strip().lower()
    else:
        return None
    if text == "paper":
        return "paper"
    if text in ("live", "micro_live"):
        return "live"
    return None


def volume_step(instrument, broker_config, spec=None):
    spec = spec or ReconSpec()
    symbols = broker_config.get("symbols") if isinstance(broker_config, dict) else None
    if isinstance(symbols, dict):
        block = symbols.get(instrument)
        if isinstance(block, dict):
            step = _num(block.get("volume_step"))
            if step is not None and step > 0:
                return step
    return spec.default_volume_step


def lots_tolerance(instrument, broker_config, spec=None):
    spec = spec or ReconSpec()
    return round(volume_step(instrument, broker_config, spec) * spec.lots_tolerance_steps, 10)


# --------------------------------------------------------------- internal book


def _parse_trade(label, record, to_canonical, default_mode):
    """(position, error). Closed trade -> (None, None); unreadable -> error."""
    if not isinstance(record, dict):
        return None, f"{label}: record is not a JSON object"
    state = record.get("state") or record.get("trade_state") or record.get("status")
    if not isinstance(state, str) or not state.strip():
        return None, f"{label}: state missing"
    state_text = state.strip().lower()
    if state_text in CLOSED_STATES:
        return None, None
    if state_text not in OPEN_STATES:
        return None, f"{label}: unknown trade state {state!r}"
    instrument = _canonical(record.get("instrument") or record.get("symbol"), to_canonical)
    if instrument is None:
        return None, f"{label}: instrument unmapped"
    direction = _normalize_direction(record.get("direction") or record.get("side"))
    if direction is None:
        return None, f"{label}: direction missing or invalid"
    entry_block = record.get("entry") if isinstance(record.get("entry"), dict) else {}
    lots = _first_num(
        record.get("remaining_lots"),
        record.get("lots"),
        record.get("volume"),
        record.get("filled_lots"),
        entry_block.get("remaining_lots"),
        entry_block.get("lots"),
        entry_block.get("filled_lots"),
        entry_block.get("volume"),
    )
    if lots is None or lots <= 0:
        return None, f"{label}: lots missing or non-positive"
    entry = _first_num(
        record.get("entry_price"),
        record.get("avg_price"),
        record.get("price"),
        entry_block.get("avg_price"),
        entry_block.get("entry_price"),
        entry_block.get("price"),
        record.get("entry") if not isinstance(record.get("entry"), dict) else None,
    )
    if entry is None or entry <= 0:
        return None, f"{label}: entry price missing or non-positive"
    mode = _trade_mode(record.get("mode"), default_mode)
    if mode is None:
        return None, f"{label}: invalid mode {record.get('mode')!r}"
    ticket = record.get("broker_ticket")
    if ticket is None:
        ticket = record.get("ticket")
    ticket = str(ticket).strip() if ticket is not None and str(ticket).strip() else None
    trade_id = record.get("trade_id") or label
    return {
        "instrument": instrument,
        "direction": direction,
        "lots": round(lots, 8),
        "entry": round(entry, 10),
        "mode": mode,
        "trade_id": str(trade_id),
        "ticket": ticket,
    }, None


def aggregate_positions(positions):
    buckets = {}
    for pos in positions or []:
        key = (pos["instrument"], pos["direction"])
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "instrument": pos["instrument"],
                "direction": pos["direction"],
                "lots": 0.0,
                "notional": 0.0,
                "trade_ids": [],
                "tickets": [],
            }
            buckets[key] = bucket
        bucket["lots"] += pos["lots"]
        bucket["notional"] += pos["lots"] * pos["entry"]
        if pos.get("trade_id") and pos["trade_id"] not in bucket["trade_ids"]:
            bucket["trade_ids"].append(pos["trade_id"])
        if pos.get("ticket") and pos["ticket"] not in bucket["tickets"]:
            bucket["tickets"].append(pos["ticket"])
    out = []
    for key in sorted(buckets):
        bucket = buckets[key]
        lots = bucket["lots"]
        out.append(
            {
                "instrument": bucket["instrument"],
                "direction": bucket["direction"],
                "lots": round(lots, 8),
                "entry": round(bucket["notional"] / lots, 10) if lots > 0 else None,
                "trade_ids": bucket["trade_ids"],
                "tickets": bucket["tickets"],
            }
        )
    return out


def internal_book(trades, fills, broker_config, default_mode="paper", spec=None):
    spec = spec or ReconSpec()
    _, to_canonical = symbol_maps(broker_config)
    positions = []
    unreadable = []
    trades_seen = 0
    for label, record in _labeled(trades):
        trades_seen += 1
        position, error = _parse_trade(label, record, to_canonical, default_mode)
        if error:
            unreadable.append(error)
        elif position is not None:
            positions.append(position)
    fills_seen = sum(1 for _, record in _labeled(fills) if record is not None)
    reason = None
    if unreadable:
        reason = "internal trade record(s) unreadable: " + "; ".join(unreadable[:3])
    if fills_seen and trades_seen == 0:
        reason = "fills exist without lifecycle trade records — internal position book cannot be verified"
    live = aggregate_positions([pos for pos in positions if pos["mode"] == "live"])
    paper = aggregate_positions([pos for pos in positions if pos["mode"] == "paper"])
    return {
        "available": reason is None,
        "trades_seen": trades_seen,
        "fills_seen": fills_seen,
        "open_trades": len(positions),
        "live_positions": live,
        "paper_positions": paper,
        "unreadable": unreadable,
        "reason": reason,
    }


def internal_open_orders(routing_records):
    """Live sent routing orders that should still be open at the broker."""
    orders = []
    for label, record in _labeled(routing_records):
        if not isinstance(record, dict):
            continue
        if str(record.get("status") or "").strip().lower() != "sent":
            continue
        if _trade_mode(record.get("mode"), "live") != "live":
            continue
        response = record.get("response") if isinstance(record.get("response"), dict) else {}
        ticket = (
            record.get("broker_ticket")
            or response.get("ticket")
            or response.get("order")
            or record.get("ticket")
        )
        orders.append(
            {
                "order_id": record.get("order_id") or label,
                "ticket": str(ticket).strip() if ticket is not None and str(ticket).strip() else None,
                "instrument": record.get("instrument"),
            }
        )
    return orders


# ----------------------------------------------------------------- broker book


def broker_book(snapshot, broker_config, now, spec=None):
    spec = spec or ReconSpec()
    base = {
        "available": False,
        "source": None,
        "as_of": None,
        "age_minutes": None,
        "connected": None,
        "positions": [],
        "orders": [],
        "positions_count": None,
        "orders_count": None,
        "orders_available": False,
        "unmapped": [],
        "reason": None,
    }
    if snapshot is None:
        base["reason"] = "no broker snapshot (live MT5 capture not provided)"
        return base
    if not isinstance(snapshot, dict):
        base["reason"] = "broker snapshot is not a JSON object"
        return base
    base["source"] = snapshot.get("source") or "broker_snapshot"
    if snapshot.get("available") is False:
        base["reason"] = snapshot.get("reason") or "broker snapshot marked unavailable"
        return base
    as_of = snapshot.get("as_of") or snapshot.get("captured_at")
    stamp, now_ts = _parse_ts(as_of), _parse_ts(now)
    if stamp is None or now_ts is None:
        base["reason"] = "broker snapshot has no usable as_of"
        return base
    base["as_of"] = as_of
    age = (now_ts - stamp).total_seconds() / 60.0
    base["age_minutes"] = round(age, 2)
    if age < -1.0:
        base["reason"] = f"broker snapshot dated {as_of} is in the future of {now}"
        return base
    if age > spec.max_broker_age_minutes:
        base["reason"] = (
            f"broker snapshot stale: {round(age, 1)} min > {spec.max_broker_age_minutes} min"
        )
        return base
    if isinstance(snapshot.get("connected"), bool):
        base["connected"] = snapshot["connected"]
    if snapshot.get("connected") is False:
        base["reason"] = "broker terminal not connected"
        return base
    rows = snapshot.get("positions")
    if not isinstance(rows, list):
        base["reason"] = "broker positions list missing — cannot assume flat"
        return base
    _, to_canonical = symbol_maps(broker_config)
    positions, unmapped = [], []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            base["reason"] = f"broker position row {index} is not an object"
            return base
        direction_raw = row.get("direction")
        if direction_raw is None:
            direction_raw = row.get("side")
        if direction_raw is None:
            direction_raw = row.get("type")
        direction = _normalize_direction(direction_raw)
        lots = _first_num(row.get("volume"), row.get("lots"), row.get("volume_current"))
        entry = _first_num(row.get("price_open"), row.get("entry"), row.get("price"))
        if direction is None or lots is None or lots <= 0:
            base["reason"] = f"broker position row {index} malformed (direction/lots)"
            return base
        if entry is None or entry <= 0:
            base["reason"] = f"broker position row {index} missing entry price"
            return base
        ticket = row.get("ticket")
        ticket = str(ticket).strip() if ticket is not None and str(ticket).strip() else None
        raw_symbol = row.get("symbol") or row.get("instrument")
        instrument = _canonical(raw_symbol, to_canonical)
        position = {
            "instrument": instrument,
            "direction": direction,
            "lots": round(lots, 8),
            "entry": round(entry, 10),
            "ticket": ticket,
        }
        if instrument is None:
            unmapped.append(
                {
                    "symbol": raw_symbol,
                    "direction": direction,
                    "lots": round(lots, 8),
                    "entry": round(entry, 10),
                    "ticket": ticket,
                }
            )
        else:
            positions.append(position)

    orders = []
    orders_raw = snapshot.get("orders")
    if isinstance(orders_raw, list):
        base["orders_available"] = True
        for order in orders_raw:
            if not isinstance(order, dict):
                continue
            ticket = order.get("ticket")
            if ticket is None:
                ticket = order.get("order")
            symbol = order.get("symbol") or order.get("instrument")
            orders.append(
                {
                    "ticket": str(ticket).strip() if ticket is not None and str(ticket).strip() else None,
                    "symbol": str(symbol) if symbol is not None else None,
                    "instrument": _canonical(symbol, to_canonical),
                    "type": order.get("type"),
                    "volume": _first_num(
                        order.get("volume_current"), order.get("volume"), order.get("lots")
                    ),
                }
            )

    base.update(
        {
            "available": True,
            "positions": aggregate_positions(positions),
            "orders": orders,
            "positions_count": len(rows),
            "orders_count": len(orders) if base["orders_available"] else None,
            "unmapped": unmapped,
        }
    )
    return base


# ------------------------------------------------------------ account snapshot


def account_snapshot(snapshot, now, spec=None):
    spec = spec or ReconSpec()
    base = {
        "as_of": None,
        "available": False,
        "source": None,
        "connected": None,
        "currency": None,
        "leverage": None,
        "balance": None,
        "equity": None,
        "margin_used": None,
        "free_margin": None,
        "margin_level_pct": None,
        "margin_level_basis": None,
        "floating_pnl": None,
        "day_pnl_pct": None,
        "drawdown_pct": None,
        "peak_equity": None,
        "positions_count": None,
        "orders_count": None,
        "reason": None,
        "spec": spec_summary(spec),
        "limits": dict(LIMITS),
    }
    if not isinstance(snapshot, dict):
        base["reason"] = "no broker snapshot (live MT5 capture not provided)"
        return base
    base["source"] = snapshot.get("source") or "broker_snapshot"
    if snapshot.get("available") is False:
        base["reason"] = snapshot.get("reason") or "broker snapshot marked unavailable"
        return base
    as_of = snapshot.get("as_of") or snapshot.get("captured_at")
    stamp, now_ts = _parse_ts(as_of), _parse_ts(now)
    if stamp is None or now_ts is None:
        base["reason"] = "broker snapshot has no usable as_of"
        return base
    age = (now_ts - stamp).total_seconds() / 60.0
    if age < -1.0:
        base["reason"] = f"broker snapshot dated {as_of} is in the future of {now}"
        return base
    if age > spec.max_broker_age_minutes:
        base["reason"] = (
            f"broker snapshot stale: {round(age, 1)} min > {spec.max_broker_age_minutes} min"
        )
        return base
    base["as_of"] = as_of
    if isinstance(snapshot.get("connected"), bool):
        base["connected"] = snapshot["connected"]
    account = snapshot.get("account")
    if not isinstance(account, dict):
        base["reason"] = "broker account_info missing"
        return base
    if account.get("available") is False:
        base["reason"] = account.get("reason") or "broker account marked unavailable"
        return base
    equity = _first_num(account.get("equity"))
    balance = _first_num(account.get("balance"))
    if equity is None or balance is None or equity < 0 or balance < 0:
        base["reason"] = "broker account equity/balance missing"
        return base
    margin_used = _first_num(account.get("margin_used"), account.get("margin"))
    free_margin = _first_num(account.get("free_margin"), account.get("margin_free"))
    reported_level = _first_num(account.get("margin_level_pct"), account.get("margin_level"))
    if margin_used is not None and margin_used > 0:
        if reported_level is not None and reported_level > 0:
            margin_level, level_basis = reported_level, "reported by broker"
        else:
            margin_level = equity / margin_used * 100.0
            level_basis = "computed equity / margin_used * 100"
    elif margin_used == 0:
        margin_level = None
        level_basis = "undefined when margin_used is 0 (no open exposure)"
    else:
        margin_level = None
        level_basis = "margin_used missing"
    floating = _first_num(account.get("profit"), account.get("floating_pnl"))
    if floating is None:
        floating = round(equity - balance, 4)
    positions = snapshot.get("positions")
    orders = snapshot.get("orders")
    base.update(
        {
            "available": True,
            "reason": "account snapshot captured from the broker",
            "currency": account.get("currency") if isinstance(account.get("currency"), str) else None,
            "leverage": _num(account.get("leverage")),
            "balance": round(balance, 4),
            "equity": round(equity, 4),
            "margin_used": round(margin_used, 4) if margin_used is not None else None,
            "free_margin": round(free_margin, 4) if free_margin is not None else None,
            "margin_level_pct": round(margin_level, 4) if margin_level is not None else None,
            "margin_level_basis": level_basis,
            "floating_pnl": round(floating, 4),
            "day_pnl_pct": _num(account.get("day_pnl_pct")),
            "drawdown_pct": _num(account.get("drawdown_pct")),
            "peak_equity": _num(account.get("peak_equity")),
            "positions_count": len(positions) if isinstance(positions, list) else None,
            "orders_count": len(orders) if isinstance(orders, list) else None,
        }
    )
    return base


# ------------------------------------------------------------------ comparison


def compare_books(expected, actual, unmapped, broker_config, spec=None):
    """Per (instrument, direction): expected internal vs actual broker positions."""
    spec = spec or ReconSpec()
    exp = {(row["instrument"], row["direction"]): row for row in expected or []}
    act = {(row["instrument"], row["direction"]): row for row in actual or []}
    matches, mismatches = [], []
    for instrument, direction in sorted(set(exp) | set(act)):
        e = exp.get((instrument, direction))
        a = act.get((instrument, direction))
        lot_tol = lots_tolerance(instrument, broker_config, spec)
        row = {
            "instrument": instrument,
            "direction": direction,
            "expected_lots": e["lots"] if e else 0.0,
            "actual_lots": a["lots"] if a else 0.0,
            "expected_entry": e["entry"] if e else None,
            "actual_entry": a["entry"] if a else None,
            "tolerance_lots": lot_tol,
            "entry_tolerance_bps": spec.entry_tolerance_bps,
            "expected_trades": list(e["trade_ids"]) if e else [],
            "expected_tickets": list(e["tickets"]) if e else [],
            "broker_tickets": list(a["tickets"]) if a else [],
        }
        if e is None:
            mismatches.append(
                dict(
                    row,
                    kind="unknown_at_broker",
                    diff_lots=round(a["lots"], 8),
                    entry_diff_bps=None,
                    basis=f"broker holds {a['lots']} lots {direction} {instrument} that the internal book does not expect",
                )
            )
            continue
        if a is None:
            mismatches.append(
                dict(
                    row,
                    kind="missing_at_broker",
                    diff_lots=round(-e["lots"], 8),
                    entry_diff_bps=None,
                    basis=f"internal book expects {e['lots']} lots {direction} {instrument} but broker holds none",
                )
            )
            continue
        diff_lots = round(a["lots"] - e["lots"], 8)
        if abs(diff_lots) > lot_tol:
            mismatches.append(
                dict(
                    row,
                    kind="lots_mismatch",
                    diff_lots=diff_lots,
                    entry_diff_bps=None,
                    basis=f"lots expected {e['lots']} vs broker {a['lots']} (diff {diff_lots}, tolerance {lot_tol})",
                )
            )
            continue
        if e["entry"] is None or a["entry"] is None or a["entry"] <= 0:
            mismatches.append(
                dict(
                    row,
                    kind="entry_unavailable",
                    diff_lots=diff_lots,
                    entry_diff_bps=None,
                    basis="entry price missing on one side",
                )
            )
            continue
        entry_bps = abs(a["entry"] - e["entry"]) / a["entry"] * 10000.0
        if entry_bps > spec.entry_tolerance_bps:
            mismatches.append(
                dict(
                    row,
                    kind="entry_mismatch",
                    diff_lots=diff_lots,
                    entry_diff_bps=round(entry_bps, 4),
                    basis=f"entry expected {e['entry']} vs broker {a['entry']} ({round(entry_bps, 4)} bps > {spec.entry_tolerance_bps} bps)",
                )
            )
            continue
        shared = set(e["tickets"]) & set(a["tickets"])
        if e["tickets"] and a["tickets"] and not shared:
            mismatches.append(
                dict(
                    row,
                    kind="ticket_mismatch",
                    diff_lots=diff_lots,
                    entry_diff_bps=round(entry_bps, 4),
                    basis=f"internal ticket(s) {e['tickets']} do not match broker ticket(s) {a['tickets']}",
                )
            )
            continue
        matches.append(
            dict(
                row,
                entry_diff_bps=round(entry_bps, 4),
                linked_by="broker_ticket" if shared else "instrument+direction",
            )
        )
    for row in unmapped or []:
        mismatches.append(
            {
                "kind": "unmapped_broker_symbol",
                "instrument": row.get("symbol"),
                "direction": row.get("direction"),
                "expected_lots": 0.0,
                "actual_lots": row.get("lots"),
                "expected_entry": None,
                "actual_entry": row.get("entry"),
                "tolerance_lots": None,
                "entry_tolerance_bps": spec.entry_tolerance_bps,
                "expected_trades": [],
                "expected_tickets": [],
                "broker_tickets": [row["ticket"]] if row.get("ticket") else [],
                "entry_diff_bps": None,
                "diff_lots": row.get("lots"),
                "basis": f"broker symbol {row.get('symbol')!r} has no canonical mapping in the broker config",
            }
        )
    return matches, mismatches


def _order_mismatches(broker, internal_orders, spec):
    mismatches = []
    internal_tickets = {order["ticket"] for order in internal_orders if order.get("ticket")}
    for order in broker.get("orders") or []:
        ticket = order.get("ticket")
        if ticket and ticket in internal_tickets:
            continue
        mismatches.append(
            {
                "kind": "unknown_order_at_broker",
                "instrument": order.get("instrument") or order.get("symbol"),
                "direction": None,
                "expected_lots": 0.0,
                "actual_lots": order.get("volume"),
                "expected_entry": None,
                "actual_entry": None,
                "tolerance_lots": None,
                "entry_tolerance_bps": spec.entry_tolerance_bps,
                "expected_trades": [],
                "expected_tickets": [],
                "broker_tickets": [ticket] if ticket else [],
                "entry_diff_bps": None,
                "diff_lots": order.get("volume"),
                "basis": f"broker has open order ticket {ticket} that no live sent routing record explains",
            }
        )
    return mismatches


# --------------------------------------------------------------------- record


def reconcile(
    *,
    as_of,
    now,
    mode="paper",
    trades=None,
    fills=None,
    routing_orders=None,
    broker_snapshot=None,
    broker_config=None,
    spec=None,
):
    spec = spec or ReconSpec()
    mode_text = mode.strip().lower() if isinstance(mode, str) and mode.strip() else spec.default_mode
    if mode_text not in spec.modes:
        mode_text = spec.default_mode
    internal = internal_book(trades, fills, broker_config, mode_text, spec)
    broker = broker_book(broker_snapshot, broker_config, now, spec)
    account = account_snapshot(broker_snapshot, now, spec)
    internal_orders = internal_open_orders(routing_orders or [])

    tolerances = {
        "lots_tolerance_steps": spec.lots_tolerance_steps,
        "default_volume_step": spec.default_volume_step,
        "entry_tolerance_bps": spec.entry_tolerance_bps,
        "max_broker_age_minutes": spec.max_broker_age_minutes,
        "per_instrument": {},
    }
    symbols = broker_config.get("symbols") if isinstance(broker_config, dict) else None
    if isinstance(symbols, dict):
        for instrument in sorted(symbols):
            tolerances["per_instrument"][instrument] = {
                "volume_step": volume_step(instrument, broker_config, spec),
                "lots_tolerance": lots_tolerance(instrument, broker_config, spec),
            }

    if not broker["available"]:
        status, available = "unavailable", False
        matches, mismatches = [], []
        reason = f"broker unavailable: {broker['reason']}"
    elif not internal["available"]:
        status, available = "unavailable", False
        matches, mismatches = [], []
        reason = f"internal book unavailable: {internal['reason']}"
    else:
        matches, mismatches = compare_books(
            internal["live_positions"],
            broker["positions"],
            broker["unmapped"],
            broker_config,
            spec,
        )
        mismatches.extend(_order_mismatches(broker, internal_orders, spec))
        book_empty = (
            not internal["live_positions"]
            and not internal["paper_positions"]
            and not broker["positions"]
            and not broker["unmapped"]
            and not broker["orders"]
        )
        if mismatches:
            status, available = "mismatch", True
            kinds = ", ".join(sorted({row["kind"] for row in mismatches}))
            reason = f"{len(mismatches)} mismatch(es): {kinds}"
        elif book_empty:
            status, available = "no_book", True
            reason = "internal book empty and broker flat (0 positions, 0 open orders) — nothing to reconcile"
        else:
            status, available = "clean", True
            reason = (
                f"{len(internal['live_positions'])} live / {len(internal['paper_positions'])} paper internal position(s) "
                f"vs {len(broker['positions'])} broker position(s); {len(matches)} match(es), no mismatches"
            )

    alert = {
        "raised": status == "mismatch",
        "trigger": "reconciliation_mismatch",
        "severity": "critical" if status == "mismatch" else None,
        "count": len(mismatches),
    }
    payload = {
        "as_of": as_of,
        "available": available,
        "status": status,
        "mode": mode_text,
        "mismatch_count": len(mismatches),
        "account": account,
        "internal": {
            "available": internal["available"],
            "trades_seen": internal["trades_seen"],
            "fills_seen": internal["fills_seen"],
            "open_trades": internal["open_trades"],
            "live_positions": internal["live_positions"],
            "paper_positions": internal["paper_positions"],
            "unreadable": internal["unreadable"],
            "reason": internal["reason"],
        },
        "broker": broker,
        "matches": matches,
        "mismatches": mismatches,
        "alert": alert,
        "tolerances": tolerances,
        "internal_open_orders": internal_orders,
        "reason": reason,
        "spec": spec_summary(spec),
        "limits": dict(LIMITS),
    }
    payload["digest"] = _digest(payload)
    return payload


def read_record(path):
    """Consumer read: returns the recon record or raises on corrupt/tampered file."""
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError("reconciliation record is not a JSON object")
    if record.get("digest") and _digest(record) != record.get("digest"):
        raise ValueError("reconciliation record digest mismatch (corrupt or tampered)")
    return record
