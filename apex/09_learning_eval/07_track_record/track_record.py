"""Track record — paper / live track record from fills and trade lifecycle records (09.07).

Contract: apex/09_learning_eval/07_track_record/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. This module reports what
actually happened — fills (08.05), trade lifecycle records (08.06), account
snapshots (08.07), mode state (08.09), the audit trail (08.10) and decision
briefs (07.10) — and answers the plain question: "is there a paper or live
track record, and what does it say?" Five rules never bend:

    mode split        paper, micro_live and live are counted separately and
                      never summed; every record carries its mode
    honest zero       0 fills and 0 trades -> status no_track_record and
                      realized_pnl null; no number is invented
    minimum sample    fewer than min_trades (default 30) closed trades ->
                      insufficient_sample and every performance metric null
    equity honestly    one account snapshot is one point: peak and drawdown
                      stay null until at least two points exist
    no look-ahead     every reader slices at as_of (fill deal_time, trade
                      opened_at/closed_at, snapshot date, mode state as_of,
                      audit ts, decision date, replay as_of); future records
                      are ignored, never clamped
    no gate authority this module only reports; it never promotes, approves
                      or changes live behaviour — 08.09 and a human own that

Today on disk: 0 fills, 0 trades, 1 account snapshot (equity 5,826,362.00
USD, one point) and mode `paper` — so the honest answer is `no_track_record`.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path

from records import (
    TRACKRECORD_DAY,
    TRACKRECORD_INDEX,
    TRACKRECORD_STRATEGY,
    stamp,
    validate,
)

MODES = ("paper", "micro_live", "live")
LIVE_MODES = ("micro_live", "live")
TERMINAL_TRADE_STATES = ("closed", "stopped_out", "expired")
OPEN_TRADE_STATES = ("open", "partially_closed", "closing")
DAY_STATUSES = ("no_track_record", "insufficient_sample", "reporting")
STRATEGY_STATUSES = ("reporting", "insufficient_sample", "no_history")
UNASSIGNED = "unassigned"

FILLS_DIR = Path("08_risk_execution/05_fill_tracking/fills")
TRADES_DIR = Path("08_risk_execution/06_trade_lifecycle/trades")
STATE_DIR = Path("08_risk_execution/06_trade_lifecycle/state")
ACCOUNT_DIR = Path("08_risk_execution/07_position_reconciliation/recon/account")
MODE_STATE = Path("08_risk_execution/09_mode_gate/state/mode.json")
AUDIT_DIR = Path("08_risk_execution/10_audit/audit")
DECISION_DIR = Path("07_strategy/10_decision_gate/decision")
LIBRARY_DIR = Path("07_strategy/04_strategy_library/library")
REPLAY_DIR = Path("09_learning_eval/03_backtest_replay/replays")
OUTPUT_DIR = Path("09_learning_eval/07_track_record")

LIMITS = {
    "mode_split": "paper, micro_live and live counters are separate dicts and separate strategy files; paper and live are never summed",
    "honest_zero": "0 fills and 0 trades -> status no_track_record, realized_pnl null; no number is invented",
    "minimum_sample": "performance metrics are null unless closed trades in that strategy/mode reach min_trades (default 30)",
    "equity_points": "one account snapshot is one point; peak equity and drawdown_pct stay null until at least two points exist",
    "no_look_ahead": "every source is sliced at as_of (deal_time, opened_at, closed_at, snapshot date, mode state as_of, audit ts, decision date, replay as_of); future records are ignored",
    "no_gate_authority": "this record is read-only evidence; it never promotes, approves or changes a strategy, limit, mode or live behaviour",
    "missing_is_null": "a missing pnl / fee / slippage value stays null with a reason; zero is never assumed",
    "derived_view": "the day record is derived from point-in-time sources; the same inputs produce the same record and a duplicate write is skipped",
}


@dataclass(frozen=True)
class TrackRecordSpec:
    version: str = "track_record_v1"
    min_trades: int = 30
    modes: tuple = MODES
    live_modes: tuple = LIVE_MODES
    terminal_states: tuple = TERMINAL_TRADE_STATES
    open_states: tuple = OPEN_TRADE_STATES
    day_statuses: tuple = DAY_STATUSES
    strategy_statuses: tuple = STRATEGY_STATUSES

    def to_dict(self):
        return {
            "version": self.version,
            "min_trades": self.min_trades,
            "modes": list(self.modes),
            "live_modes": list(self.live_modes),
            "terminal_states": list(self.terminal_states),
            "open_states": list(self.open_states),
            "day_statuses": list(self.day_statuses),
            "strategy_statuses": list(self.strategy_statuses),
            "metrics": [
                "net_edge_bps",
                "hit_rate",
                "max_drawdown_bps",
                "avg_slippage_bps",
            ],
        }

    def digest(self):
        return sha256_hex(canonical_json(self.to_dict()))[:16]


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if math.isnan(number) or math.isinf(number):
            return None
        return number
    return None


def _round(value, digits=4):
    if value is None:
        return None
    return round(float(value), digits)


def _date_of(value):
    """First 10 chars of an ISO timestamp/date, if it really is a date."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    head = value[:10]
    if head[4] != "-" or head[7] != "-":
        return None
    if not (head[:4].isdigit() and head[5:7].isdigit() and head[8:10].isdigit()):
        return None
    try:
        _date.fromisoformat(head)
    except ValueError:
        return None
    return head


def _read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _rel(root, path):
    try:
        return Path(path).relative_to(Path(root)).as_posix()
    except ValueError:
        return Path(path).as_posix()


def _empty_mode_counts(modes=MODES):
    return {mode: 0 for mode in modes}


# ---------------------------------------------------------------------- loaders


def _normalise_fill(raw):
    mode = raw.get("mode") if raw.get("mode") in MODES else None
    deal_time = raw.get("deal_time") or raw.get("ts")
    entry = raw.get("deal_entry")
    if isinstance(entry, str):
        entry = entry.strip().lower()
    return {
        "fill_id": raw.get("fill_id"),
        "order_id": raw.get("order_id"),
        "mode": mode,
        "instrument": raw.get("instrument"),
        "side": raw.get("side"),
        "lots": _num(raw.get("lots")),
        "price": _num(raw.get("price")),
        "commission": _num(raw.get("commission")),
        "swap": _num(raw.get("swap")),
        "deal_time": deal_time,
        "deal_entry": entry,
        "slippage_bps": _num(raw.get("slippage_bps")),
        "fill_basis": raw.get("fill_basis"),
        "linked": raw.get("linked"),
        "orphan": raw.get("orphan") is True,
    }


def load_fills(apex_root, as_of):
    """Fill records from fills/*.jsonl whose deal_time date is on or before as_of."""
    folder = Path(apex_root) / FILLS_DIR
    fills = []
    files = []
    problems = []
    if folder.exists():
        for path in sorted(folder.glob("*.jsonl")):
            files.append(path.name)
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                problems.append({"file": path.name, "line": None, "reason": "unreadable"})
                continue
            for lineno, raw in enumerate(lines, 1):
                if not raw.strip():
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    problems.append({"file": path.name, "line": lineno, "reason": "invalid_json"})
                    continue
                if not isinstance(row, dict):
                    problems.append({"file": path.name, "line": lineno, "reason": "fill_not_object"})
                    continue
                if not row.get("fill_id"):
                    problems.append({"file": path.name, "line": lineno, "reason": "fill_id_missing"})
                    continue
                deal_day = _date_of(row.get("deal_time") or row.get("ts"))
                if deal_day is None:
                    problems.append({"file": path.name, "line": lineno, "reason": "deal_time_missing"})
                    continue
                if deal_day > as_of:
                    continue
                fill = _normalise_fill(row)
                if fill["mode"] is None:
                    problems.append({"file": path.name, "line": lineno, "reason": "mode_invalid"})
                fills.append(fill)
    fills.sort(key=lambda item: (str(item["deal_time"]), str(item["fill_id"])))
    return fills, {"files": files, "problems": problems}


def _normalise_trade(raw, source, as_of, spec):
    trade_id = raw.get("trade_id") or source.stem
    opened_at = raw.get("opened_at")
    closed_at = raw.get("closed_at")
    opened_day = _date_of(opened_at)
    closed_day = _date_of(closed_at)
    state = raw.get("state")
    mode = raw.get("mode") if raw.get("mode") in spec.modes else None
    closed_by_as_of = closed_day is not None and closed_day <= as_of
    if closed_by_as_of:
        state_at_as_of = state if state in spec.terminal_states else "closed"
    else:
        state_at_as_of = state if state in spec.open_states else "open"
    entry = raw.get("entry") if isinstance(raw.get("entry"), dict) else {}
    pnl_raw = raw.get("pnl") if isinstance(raw.get("pnl"), dict) else {}
    pnl = {
        "gross": _num(pnl_raw.get("gross")),
        "net": _num(pnl_raw.get("net")),
        "fees_total": _num(pnl_raw.get("fees_total")),
        "currency": pnl_raw.get("currency"),
        "contract_size": _num(pnl_raw.get("contract_size")),
    }
    fills = []
    for row in raw.get("fills") or []:
        if isinstance(row, dict):
            fills.append(
                {
                    "fill_id": row.get("fill_id"),
                    "lots": _num(row.get("lots")),
                    "price": _num(row.get("price")),
                    "ts": row.get("ts"),
                }
            )
    return {
        "trade_id": trade_id,
        "order_id": raw.get("order_id"),
        "instrument": raw.get("instrument"),
        "direction": raw.get("direction"),
        "strategy_id": raw.get("strategy_id") if isinstance(raw.get("strategy_id"), str) and raw.get("strategy_id") else None,
        "mode": mode,
        "opened_at": opened_at,
        "closed_at": closed_at,
        "state_at_as_of": state_at_as_of,
        "closed_by_as_of": closed_by_as_of,
        "entry_price": _num(entry.get("price")),
        "entry_lots": _num(entry.get("lots")),
        "lots": _num(raw.get("lots")),
        "closed_lots": _num(raw.get("closed_lots")),
        "exit_price": _num(raw.get("exit_price")),
        "exit_reason": raw.get("exit_reason"),
        "pnl": pnl,
        "fills": fills,
        "raw_state": state,
        "source": source.name,
        "opened_day": opened_day,
        "closed_day": closed_day,
    }


def load_trades(apex_root, as_of, spec=None):
    """Trade records from trades/*.json that were opened on or before as_of."""
    spec = spec or TrackRecordSpec()
    folder = Path(apex_root) / TRADES_DIR
    trades = []
    files = []
    problems = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            record = _read_json(path)
            files.append(path.name)
            if not isinstance(record, dict):
                problems.append({"file": path.name, "reason": "invalid_json"})
                continue
            trade = _normalise_trade(record, path, as_of, spec)
            if trade["opened_day"] is None:
                problems.append({"file": path.name, "reason": "opened_at_missing"})
                continue
            if trade["opened_day"] > as_of:
                continue
            if trade["mode"] is None:
                problems.append({"file": path.name, "reason": "mode_invalid"})
            if trade["raw_state"] in spec.terminal_states and trade["closed_day"] is None:
                trade["closed_without_timestamp"] = True
            else:
                trade["closed_without_timestamp"] = False
            trades.append(trade)
    trades.sort(key=lambda item: (str(item["opened_at"]), str(item["trade_id"])))
    return trades, {"files": files, "problems": problems}


def load_lifecycle_states(apex_root, as_of, spec=None):
    """Open lifecycle state records (state/<order_id>.json) as of as_of."""
    spec = spec or TrackRecordSpec()
    folder = Path(apex_root) / STATE_DIR
    states = []
    files = []
    problems = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            record = _read_json(path)
            files.append(path.name)
            if not isinstance(record, dict):
                problems.append({"file": path.name, "reason": "invalid_json"})
                continue
            state_as_of = record.get("as_of")
            state_day = _date_of(state_as_of)
            if state_day is not None and state_day > as_of:
                continue
            trade = record.get("trade") if isinstance(record.get("trade"), dict) else {}
            trade_id = record.get("trade_id") or trade.get("trade_id")
            if not trade_id:
                continue
            state = record.get("state")
            if state not in spec.open_states:
                continue
            order = record.get("order") if isinstance(record.get("order"), dict) else {}
            mode = order.get("mode") if order.get("mode") in spec.modes else None
            states.append(
                {
                    "trade_id": trade_id,
                    "order_id": record.get("order_id") or path.stem,
                    "mode": mode,
                    "state": state,
                    "as_of": state_as_of,
                    "source": path.name,
                }
            )
    return states, {"files": files, "problems": problems}


def load_account_snapshots(apex_root, as_of):
    """Account snapshots (recon/account/<date>.json) dated on or before as_of."""
    folder = Path(apex_root) / ACCOUNT_DIR
    snapshots = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            stem_day = _date_of(path.stem)
            if stem_day is None or stem_day > as_of:
                continue
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            doc_day = _date_of(doc.get("as_of"))
            if doc_day is not None and doc_day > as_of:
                continue
            snapshots.append(
                {
                    "date": stem_day,
                    "as_of": doc.get("as_of"),
                    "equity": _num(doc.get("equity")),
                    "currency": doc.get("currency"),
                    "available": doc.get("available") is not False,
                    "source": _rel(apex_root, path),
                }
            )
    snapshots.sort(key=lambda item: (item["date"], str(item["as_of"] or "")))
    return snapshots


def load_mode_state(apex_root, as_of):
    doc = _read_json(Path(apex_root) / MODE_STATE)
    if not isinstance(doc, dict):
        return {"available": False, "mode": None, "reason": "mode_state_missing", "as_of": None}
    mode_as_of = doc.get("as_of")
    mode_day = _date_of(mode_as_of)
    if mode_day is not None and mode_day > as_of:
        return {
            "available": False,
            "mode": None,
            "reason": "mode_state_after_as_of",
            "as_of": mode_as_of,
        }
    mode = doc.get("mode")
    if mode not in MODES:
        return {"available": False, "mode": None, "reason": "mode_invalid", "as_of": mode_as_of}
    return {
        "available": True,
        "mode": mode,
        "live_allowed": bool(doc.get("live_allowed")),
        "reason": None,
        "as_of": mode_as_of,
    }


def load_audit_counts(apex_root, as_of):
    folder = Path(apex_root) / AUDIT_DIR
    events = 0
    by_type = {}
    fill_events = 0
    trade_events = 0
    files = []
    if folder.exists():
        for path in sorted(folder.glob("*.jsonl")):
            files.append(path.name)
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for raw in lines:
                if not raw.strip():
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                ts_day = _date_of(row.get("ts"))
                if ts_day is None or ts_day > as_of:
                    continue
                event_type = str(row.get("type") or "unknown")
                events += 1
                by_type[event_type] = by_type.get(event_type, 0) + 1
                if "fill" in event_type:
                    fill_events += 1
                if "trade" in event_type or event_type == "lifecycle_transition":
                    trade_events += 1
    return {
        "events": events,
        "by_type": dict(sorted(by_type.items())),
        "fill_events": fill_events,
        "trade_events": trade_events,
        "files": files,
    }


def load_decisions(apex_root, as_of):
    folder = Path(apex_root) / DECISION_DIR
    items = []
    by_decision = {}
    intents_total = 0
    if folder.exists():
        for instrument_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
            for path in sorted(instrument_dir.glob("*.json")):
                day = _date_of(path.stem)
                if day is None or day > as_of:
                    continue
                doc = _read_json(path)
                if not isinstance(doc, dict):
                    continue
                doc_day = _date_of(doc.get("as_of"))
                if doc_day is not None and doc_day > as_of:
                    continue
                decision = doc.get("decision") or "unknown"
                intents = doc.get("intents") if isinstance(doc.get("intents"), list) else []
                intents_total += len(intents)
                by_decision[decision] = by_decision.get(decision, 0) + 1
                items.append(
                    {
                        "instrument": doc.get("instrument") or instrument_dir.name,
                        "as_of": doc.get("as_of") or day,
                        "decision": decision,
                        "reason": doc.get("reason"),
                        "intents": len(intents),
                        "source": _rel(apex_root, path),
                    }
                )
    items.sort(key=lambda item: (str(item["as_of"]), str(item["instrument"])))
    return {
        "records": len(items),
        "by_decision": dict(sorted(by_decision.items())),
        "intents": intents_total,
        "latest_as_of": items[-1]["as_of"] if items else None,
        "items": items,
    }


def load_replays(apex_root, as_of):
    """Completed 09.03 replays whose as_of is on or before as_of."""
    folder = Path(apex_root) / REPLAY_DIR
    replays = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            if path.name == "index.json":
                continue
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            replay_day = _date_of(doc.get("as_of"))
            if replay_day is None or replay_day > as_of:
                continue
            if doc.get("status") != "completed":
                continue
            metrics = doc.get("metrics") if isinstance(doc.get("metrics"), dict) else {}
            replays.append(
                {
                    "replay_id": doc.get("replay_id") or path.stem,
                    "strategy_id": doc.get("strategy_id"),
                    "hypothesis_id": doc.get("hypothesis_id"),
                    "instrument": doc.get("instrument"),
                    "as_of": doc.get("as_of"),
                    "net_edge_bps": _num(metrics.get("net_edge_bps")),
                    "source": _rel(apex_root, path),
                }
            )
    replays.sort(key=lambda item: (str(item["as_of"]), str(item["replay_id"])))
    return replays


def load_library(apex_root):
    folder = Path(apex_root) / LIBRARY_DIR
    index = _read_json(folder / "index.json") or {}
    specs = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            if path.name == "index.json":
                continue
            doc = _read_json(path)
            if isinstance(doc, dict):
                specs.append(doc)
    state = index.get("library_state") if isinstance(index, dict) else None
    if state is None:
        state = "empty" if not specs else "specs"
    return {"state": state, "total": len(specs), "specs": specs}


# ------------------------------------------------------------ metric helpers


def _trade_metrics(trade):
    pnl = trade["pnl"]
    gross = pnl.get("gross")
    net = pnl.get("net")
    fees = pnl.get("fees_total")
    contract_size = pnl.get("contract_size")
    entry_price = trade.get("entry_price")
    closed_lots = trade.get("closed_lots")
    notional = None
    if (
        entry_price is not None
        and closed_lots is not None
        and contract_size is not None
        and entry_price > 0
        and closed_lots > 0
        and contract_size > 0
    ):
        notional = entry_price * closed_lots * contract_size
    gross_bps = (gross / notional * 10000.0) if (gross is not None and notional) else None
    net_bps = (net / notional * 10000.0) if (net is not None and notional) else None
    return {
        "gross": gross,
        "net": net,
        "fees_total": fees,
        "currency": pnl.get("currency"),
        "notional": notional,
        "gross_bps": gross_bps,
        "net_bps": net_bps,
        "hit": (net > 0) if net is not None else None,
    }


def _max_drawdown_bps(series):
    cumulative = 0.0
    peak = 0.0
    worst = 0.0
    for value in series:
        cumulative += value
        if cumulative > peak:
            peak = cumulative
        drawdown = peak - cumulative
        if drawdown > worst:
            worst = drawdown
    return worst


def equity_block(snapshots):
    points = [s for s in snapshots if s.get("available") and s.get("equity") is not None]
    if not points:
        return {
            "value": None,
            "currency": None,
            "basis": None,
            "points": 0,
            "as_of": None,
            "source": None,
            "peak_equity": None,
            "drawdown_pct": None,
            "available": False,
            "reason": "no_account_snapshot",
        }
    latest = points[-1]
    series = [p["equity"] for p in points]
    peak = max(series)
    enough = len(series) >= 2
    drawdown_pct = None
    if enough and peak > 0:
        drawdown_pct = round((peak - latest["equity"]) / peak * 100.0, 6)
    return {
        "value": latest["equity"],
        "currency": latest["currency"],
        "basis": "account_snapshot",
        "points": len(points),
        "as_of": latest["as_of"],
        "source": latest["source"],
        "peak_equity": peak if enough else None,
        "drawdown_pct": drawdown_pct,
        "available": True,
        "reason": None if enough else "need_at_least_2_equity_points",
    }


def realized_pnl_block(closed_trades, spec=None):
    """Per-mode realized P&L sums from closed trade records; None when nothing closed."""
    spec = spec or TrackRecordSpec()
    if not closed_trades:
        return None
    block = {}
    for mode in spec.modes:
        rows = [t for t in closed_trades if t["mode"] == mode]
        if not rows:
            block[mode] = {
                "available": False,
                "closed_trades": 0,
                "gross": None,
                "net": None,
                "fees_total": None,
                "currency": None,
                "reason": "no_closed_trades",
            }
            continue
        metrics = [_trade_metrics(t) for t in rows]
        grosses = [m["gross"] for m in metrics]
        nets = [m["net"] for m in metrics]
        fees = [m["fees_total"] for m in metrics]
        currencies = sorted({m["currency"] for m in metrics if m["currency"]})
        gross_ok = all(v is not None for v in grosses)
        net_ok = all(v is not None for v in nets)
        fees_ok = all(v is not None for v in fees)
        single_currency = len(currencies) == 1
        sums_ok = gross_ok and single_currency
        reason = None
        if not gross_ok:
            reason = "pnl_unavailable"
        elif not single_currency:
            reason = "mixed_currency" if len(currencies) > 1 else "currency_unavailable"
        block[mode] = {
            "available": sums_ok,
            "closed_trades": len(rows),
            "gross": round(sum(grosses), 6) if sums_ok else None,
            "fees_total": round(sum(fees), 6) if sums_ok and fees_ok else None,
            "net": round(sum(nets), 6) if sums_ok and net_ok else None,
            "currency": currencies[0] if single_currency else None,
            "reason": reason,
        }
    return block


# ----------------------------------------------------------- strategy records


def compare_backtest(strategy_id, sample_ok, live_net_edge_bps, replays):
    """Live vs 09.03 replay delta for one strategy, or unavailable with a reason."""
    if not sample_ok:
        return {"available": False, "reason": "insufficient_sample"}
    if live_net_edge_bps is None:
        return {"available": False, "reason": "live_metric_unavailable"}
    matches = [r for r in (replays or []) if r.get("strategy_id") == strategy_id]
    if not matches:
        return {"available": False, "reason": "no_replay_for_strategy"}
    replay = sorted(matches, key=lambda r: (str(r["as_of"]), str(r["replay_id"])))[-1]
    replay_edge = replay.get("net_edge_bps")
    if replay_edge is None:
        return {
            "available": False,
            "reason": "replay_net_edge_unavailable",
            "replay_id": replay["replay_id"],
        }
    delta = round(live_net_edge_bps - replay_edge, 4)
    return {
        "available": True,
        "replay_id": replay["replay_id"],
        "replay_as_of": replay["as_of"],
        "replay_hypothesis_id": replay.get("hypothesis_id"),
        "replay_source": replay.get("source"),
        "live_net_edge_bps": live_net_edge_bps,
        "replay_net_edge_bps": replay_edge,
        "delta_bps": delta,
        "live_better": delta > 0,
    }


def _strategy_record(strategy_id, mode, rows, as_of, spec, fills_by_id, replays):
    closed = [t for t in rows if t["closed_by_as_of"]]
    open_rows = [t for t in rows if not t["closed_by_as_of"]]
    ordered = sorted(closed, key=lambda t: (str(t["closed_at"] or ""), str(t["trade_id"])))
    per_trade = [_trade_metrics(t) for t in ordered]
    n_closed = len(ordered)
    sample_ok = n_closed >= spec.min_trades

    net_series = [p["net_bps"] for p in per_trade]
    net_complete = bool(net_series) and all(v is not None for v in net_series)

    net_edge_bps = None
    hit_rate = None
    max_drawdown_bps = None
    avg_slippage_bps = None
    fill_ids = []
    slips = []
    for trade in ordered:
        for row in trade["fills"]:
            fid = row.get("fill_id")
            if fid and fid not in fill_ids:
                fill_ids.append(fid)
            fill = fills_by_id.get(fid) if fid else None
            if fill is None:
                continue
            if fill.get("deal_entry") not in (None, "in"):
                continue
            if fill.get("slippage_bps") is not None:
                slips.append(fill["slippage_bps"])

    metrics_reason = None
    if not sample_ok:
        metrics_reason = "insufficient_sample"
    elif not net_complete:
        metrics_reason = "pnl_unavailable"
    else:
        net_edge_bps = _round(sum(net_series) / len(net_series), 4)
        hit_rate = _round(sum(1 for v in net_series if v > 0) / len(net_series), 4)
        max_drawdown_bps = _round(_max_drawdown_bps(net_series), 4)
        if slips:
            avg_slippage_bps = _round(sum(slips) / len(slips), 4)
        else:
            metrics_reason = "slippage_unavailable"

    if not rows:
        status = "no_history"
    elif not sample_ok:
        status = "insufficient_sample"
    else:
        status = "reporting"

    notionals = [p["notional"] for p in per_trade]
    notional = _round(sum(notionals), 6) if notionals and all(v is not None for v in notionals) else None

    comparison = compare_backtest(strategy_id, sample_ok, net_edge_bps, replays)
    return {
        "strategy_id": strategy_id,
        "mode": mode,
        "as_of": as_of,
        "n_trades": n_closed,
        "open_trades": len(open_rows),
        "net_edge_bps": net_edge_bps,
        "hit_rate": hit_rate,
        "max_drawdown_bps": max_drawdown_bps,
        "avg_slippage_bps": avg_slippage_bps,
        "sample_ok": sample_ok,
        "status": status,
        "metrics_reason": metrics_reason,
        "min_trades": spec.min_trades,
        "evidence": {
            "trade_ids": [t["trade_id"] for t in rows],
            "closed_trade_ids": [t["trade_id"] for t in ordered],
            "open_trade_ids": [t["trade_id"] for t in open_rows],
            "fill_ids": fill_ids,
            "fills_count": len(fill_ids),
            "entry_slippage_n": len(slips),
            "notional": notional,
            "first_closed_at": ordered[0]["closed_at"] if ordered else None,
            "last_closed_at": ordered[-1]["closed_at"] if ordered else None,
            "backtest_comparison": comparison,
            "source": {
                "trades": "08_risk_execution/06_trade_lifecycle/trades",
                "fills": "08_risk_execution/05_fill_tracking/fills",
                "replay": "09_learning_eval/03_backtest_replay/replays",
            },
        },
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }


def build_strategy_records(apex_root, as_of, trades, fills, spec=None, replays=None, library_specs=None, mode=None):
    """One record per (strategy_id, mode); paper and live never share a record."""
    spec = spec or TrackRecordSpec()
    fills_by_id = {}
    for fill in fills:
        fills_by_id.setdefault(fill["fill_id"], fill)
    groups = {}
    for trade in trades:
        if trade.get("mode") not in spec.modes:
            continue
        sid = trade.get("strategy_id") or UNASSIGNED
        groups.setdefault((sid, trade["mode"]), []).append(trade)

    records = []
    for (sid, group_mode) in sorted(groups):
        records.append(_strategy_record(sid, group_mode, groups[(sid, group_mode)], as_of, spec, fills_by_id, replays or []))

    if library_specs and mode in spec.modes:
        for doc in sorted(library_specs, key=lambda d: str(d.get("id") or d.get("strategy_id") or "")):
            sid = doc.get("id") or doc.get("strategy_id")
            if not sid or (sid, mode) in groups:
                continue
            records.append(_strategy_record(str(sid), mode, [], as_of, spec, fills_by_id, replays or []))
    return records


# ---------------------------------------------------------------- day record


def build_track_record(apex_root, as_of, spec=None):
    """Compute the day record + strategy records at as_of. Returns a dict of outcomes."""
    spec = spec or TrackRecordSpec()
    as_of = str(as_of)[:10]
    fills, fill_meta = load_fills(apex_root, as_of)
    trades, trade_meta = load_trades(apex_root, as_of, spec)
    states, state_meta = load_lifecycle_states(apex_root, as_of, spec)
    snapshots = load_account_snapshots(apex_root, as_of)
    mode_info = load_mode_state(apex_root, as_of)
    audit = load_audit_counts(apex_root, as_of)
    decisions = load_decisions(apex_root, as_of)
    replays = load_replays(apex_root, as_of)
    library = load_library(apex_root)

    fill_counts = _empty_mode_counts(spec.modes)
    fills_without_mode = 0
    orphan_fills = 0
    unlinked_fills = 0
    for fill in fills:
        if fill["mode"] in fill_counts:
            fill_counts[fill["mode"]] += 1
        else:
            fills_without_mode += 1
        if fill.get("orphan"):
            orphan_fills += 1
        if fill.get("order_id") is None:
            unlinked_fills += 1

    trade_counts = _empty_mode_counts(spec.modes)
    closed_counts = _empty_mode_counts(spec.modes)
    trades_without_mode = 0
    trades_closed_without_timestamp = 0
    for trade in trades:
        if trade["mode"] in trade_counts:
            trade_counts[trade["mode"]] += 1
            if trade["closed_by_as_of"]:
                closed_counts[trade["mode"]] += 1
        else:
            trades_without_mode += 1
        if trade.get("closed_without_timestamp"):
            trades_closed_without_timestamp += 1

    open_ids = {}
    for trade in trades:
        if trade["state_at_as_of"] in spec.open_states and trade["mode"] in spec.modes:
            open_ids[trade["trade_id"]] = trade["mode"]
    for state in states:
        trade_id = state["trade_id"]
        if not trade_id or trade_id in open_ids:
            continue
        if state["mode"] in spec.modes:
            open_ids[trade_id] = state["mode"]
    open_positions = _empty_mode_counts(spec.modes)
    open_without_mode = 0
    for trade_id, mode in open_ids.items():
        if mode in open_positions:
            open_positions[mode] += 1
        else:
            open_without_mode += 1

    closed_trades = [t for t in trades if t["closed_by_as_of"]]
    realized_pnl = realized_pnl_block(closed_trades, spec)
    equity = equity_block(snapshots)

    strategy_records = build_strategy_records(
        apex_root,
        as_of,
        trades,
        fills,
        spec=spec,
        replays=replays,
        library_specs=library.get("specs") or None,
        mode=mode_info.get("mode"),
    )

    by_strategy = [
        {
            "strategy_id": rec["strategy_id"],
            "mode": rec["mode"],
            "n_trades": rec["n_trades"],
            "status": rec["status"],
            "sample_ok": rec["sample_ok"],
        }
        for rec in strategy_records
    ]

    live_trades_completed = {
        "micro_live": closed_counts["micro_live"],
        "live": closed_counts["live"],
        "total": closed_counts["micro_live"] + closed_counts["live"],
    }
    live_track_record = live_trades_completed["total"] > 0

    reporting = [rec for rec in strategy_records if rec["sample_ok"]]
    comparisons = []
    for rec in reporting:
        comparison = rec["evidence"]["backtest_comparison"]
        if comparison.get("available"):
            comparisons.append(
                {
                    "strategy_id": rec["strategy_id"],
                    "mode": rec["mode"],
                    **comparison,
                }
            )
    if not strategy_records:
        backtest_comparison = {"available": False, "reason": "no_strategy_history"}
    elif not reporting:
        backtest_comparison = {"available": False, "reason": "insufficient_sample"}
    elif comparisons:
        backtest_comparison = {"available": True, "strategies": comparisons}
    else:
        backtest_comparison = {"available": False, "reason": "no_replay_for_strategy"}

    any_activity = (
        any(fill_counts.values())
        or any(trade_counts.values())
        or any(open_positions.values())
    )
    max_closed = max(closed_counts.values()) if closed_counts else 0
    if not any_activity:
        status = "no_track_record"
        available = False
        reason = (
            f"no track record through {as_of}: 0 fills and 0 trades across "
            "paper / micro_live / live — no number invented"
        )
    elif max_closed < spec.min_trades:
        status = "insufficient_sample"
        available = True
        reason = (
            f"insufficient sample through {as_of}: closed trades paper={closed_counts['paper']} "
            f"micro_live={closed_counts['micro_live']} live={closed_counts['live']} "
            f"< min_trades={spec.min_trades}; performance metrics null"
        )
    else:
        status = "reporting"
        available = True
        reason = f"reporting: closed trades meet min_trades={spec.min_trades} in at least one mode"

    data_quality = {
        "fill_files": fill_meta["files"],
        "trade_files": trade_meta["files"],
        "state_files": state_meta["files"],
        "fill_problems": fill_meta["problems"],
        "trade_problems": trade_meta["problems"],
        "state_problems": state_meta["problems"],
        "fills_without_mode": fills_without_mode,
        "trades_without_mode": trades_without_mode,
        "trades_closed_without_timestamp": trades_closed_without_timestamp,
        "open_positions_without_mode": open_without_mode,
        "orphan_fills": orphan_fills,
        "unlinked_fills": unlinked_fills,
    }

    record = {
        "as_of": as_of,
        "available": available,
        "status": status,
        "mode": mode_info.get("mode"),
        "counts": {
            "fills": fill_counts,
            "trades": trade_counts,
            "closed_trades": closed_counts,
            "open_trades": dict(open_positions),
            "by_mode": {
                mode: {
                    "fills": fill_counts[mode],
                    "trades": trade_counts[mode],
                    "closed_trades": closed_counts[mode],
                    "open_trades": open_positions[mode],
                }
                for mode in spec.modes
            },
        },
        "realized_pnl": realized_pnl,
        "equity": equity,
        "open_positions": open_positions,
        "by_strategy": by_strategy,
        "live_trades_completed": live_trades_completed,
        "live_track_record": live_track_record,
        "backtest_comparison": backtest_comparison,
        "decisions": decisions,
        "audit": audit,
        "data_quality": data_quality,
        "mode_state": mode_info,
        "library": {"state": library.get("state"), "total": library.get("total")},
        "reason": reason,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
    return {
        "record": record,
        "strategies": strategy_records,
        "status": status,
        "reason": reason,
        "as_of": as_of,
    }


# ------------------------------------------------------------------- writing


def build_index(output_root, as_of=None, spec=None):
    spec = spec or TrackRecordSpec()
    root = Path(output_root)
    days = []
    day_dir = root / "track_record"
    if day_dir.exists():
        for path in sorted(day_dir.glob("*.json")):
            doc = _read_json(path)
            if isinstance(doc, dict) and doc.get("as_of"):
                days.append((path.name, doc))
    days.sort(key=lambda item: str(item[1].get("as_of")))

    strategies = []
    strategy_dir = root / "strategies"
    if strategy_dir.exists():
        for path in sorted(strategy_dir.glob("*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict) or not doc.get("strategy_id"):
                continue
            strategies.append(
                {
                    "strategy_id": doc.get("strategy_id"),
                    "mode": doc.get("mode"),
                    "status": doc.get("status"),
                    "n_trades": doc.get("n_trades"),
                    "sample_ok": doc.get("sample_ok"),
                    "path": f"strategies/{path.name}",
                }
            )
    strategies.sort(key=lambda item: (str(item["strategy_id"]), str(item["mode"])))

    status_counts = {}
    for _, doc in days:
        status = str(doc.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1

    if as_of is None:
        as_of = days[-1][1]["as_of"] if days else _date.today().isoformat()

    latest = None
    if days:
        name, doc = days[-1]
        latest = {
            "as_of": doc.get("as_of"),
            "status": doc.get("status"),
            "available": doc.get("available"),
            "mode": doc.get("mode"),
            "counts": doc.get("counts"),
            "live_trades_completed": doc.get("live_trades_completed"),
            "live_track_record": doc.get("live_track_record"),
            "equity": doc.get("equity"),
            "path": f"track_record/{name}",
        }

    live_track_record = any(bool(doc.get("live_track_record")) for _, doc in days)
    records = [
        {
            "as_of": doc.get("as_of"),
            "status": doc.get("status"),
            "available": doc.get("available"),
            "path": f"track_record/{name}",
        }
        for name, doc in days
    ]
    return {
        "as_of": as_of,
        "mode": days[-1][1].get("mode") if days else None,
        "counts": {
            "days": len(days),
            "statuses": dict(sorted(status_counts.items())),
            "strategies": len(strategies),
        },
        "latest": latest,
        "live_track_record": live_track_record,
        "strategies": strategies,
        "records": records,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }


def write_track_record(apex_root, outcome, out_dir=None, spec=None):
    """Write day record, strategy records and index; identical content is skipped."""
    root = Path(out_dir) if out_dir else Path(apex_root) / OUTPUT_DIR
    day_dir = root / "track_record"
    strategy_dir = root / "strategies"
    day_dir.mkdir(parents=True, exist_ok=True)
    strategy_dir.mkdir(parents=True, exist_ok=True)

    record = outcome["record"]
    stamped_day = validate(stamp(record, TRACKRECORD_DAY))
    day_path = day_dir / f"{record['as_of']}.json"
    day_changed = _read_json(day_path) != stamped_day
    if day_changed:
        day_path.write_text(json.dumps(stamped_day, indent=2, ensure_ascii=False), encoding="utf-8")

    strategy_results = []
    for rec in outcome.get("strategies") or []:
        stamped = validate(stamp(rec, TRACKRECORD_STRATEGY))
        path = strategy_dir / f"{rec['strategy_id']}.{rec['mode']}.json"
        changed = _read_json(path) != stamped
        if changed:
            path.write_text(json.dumps(stamped, indent=2, ensure_ascii=False), encoding="utf-8")
        strategy_results.append(
            {
                "strategy_id": rec["strategy_id"],
                "mode": rec["mode"],
                "status": rec["status"],
                "path": str(path),
                "written": changed,
                "duplicate": not changed,
            }
        )

    index_payload = build_index(root, as_of=record["as_of"], spec=spec)
    stamped_index = validate(stamp(index_payload, TRACKRECORD_INDEX))
    index_path = root / "index.json"
    index_changed = _read_json(index_path) != stamped_index
    if index_changed:
        index_path.write_text(json.dumps(stamped_index, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "day": {"path": str(day_path), "written": day_changed, "duplicate": not day_changed},
        "strategies": strategy_results,
        "index": {"path": str(index_path), "written": index_changed, "duplicate": not index_changed},
        "written": day_changed or index_changed or any(item["written"] for item in strategy_results),
    }


# -------------------------------------------------------------------- default


def default_as_of(apex_root, today=None):
    """Latest real data date on disk <= today (no wall clock unless nothing exists)."""
    apex_root = Path(apex_root)
    today = str(today or _date.today().isoformat())[:10]
    candidates = []

    account_dir = apex_root / ACCOUNT_DIR
    if account_dir.exists():
        for path in account_dir.glob("*.json"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)

    fills_dir = apex_root / FILLS_DIR
    if fills_dir.exists():
        for path in fills_dir.glob("*.jsonl"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)

    trades_dir = apex_root / TRADES_DIR
    if trades_dir.exists():
        for path in trades_dir.glob("*.json"):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            for key in ("opened_at", "closed_at"):
                day = _date_of(doc.get(key))
                if day and day <= today:
                    candidates.append(day)

    decision_dir = apex_root / DECISION_DIR
    if decision_dir.exists():
        for instrument_dir in decision_dir.iterdir():
            if not instrument_dir.is_dir():
                continue
            for path in instrument_dir.glob("*.json"):
                day = _date_of(path.stem)
                if day and day <= today:
                    candidates.append(day)

    mode_doc = _read_json(apex_root / MODE_STATE)
    if isinstance(mode_doc, dict):
        day = _date_of(mode_doc.get("as_of"))
        if day and day <= today:
            candidates.append(day)

    replay_dir = apex_root / REPLAY_DIR
    if replay_dir.exists():
        for path in replay_dir.glob("*.json"):
            if path.name == "index.json":
                continue
            doc = _read_json(path)
            if isinstance(doc, dict):
                day = _date_of(doc.get("as_of"))
                if day and day <= today:
                    candidates.append(day)

    return max(candidates) if candidates else today
