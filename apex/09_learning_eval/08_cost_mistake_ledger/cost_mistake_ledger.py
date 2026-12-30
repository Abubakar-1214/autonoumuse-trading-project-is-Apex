"""Cost and mistake ledger — realised cost vs model and mistakes, append-only (09.08).

Contract: apex/09_learning_eval/08_cost_mistake_ledger/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. Two append-only ledgers and
one derived attribution report:

    cost entries (`apex.cost.ledger/v1`)
        one entry per fill (08.05) or manual cost row: spread, slippage,
        impact, commission and swap components — each null when missing, never
        zero — plus the expected per-leg cost from the 07.06 cost model, the
        realised cost in bps and the variance.

    mistake entries (`apex.mistake.log/v1`)
        rejects / blocked routes (08.04), orphan fills (08.05), reconciliation
        mismatches (08.07), audit events that record an error / a human
        rejection / a kill-switch trip (08.10) and manual mistake rows. Every
        entry carries a category from the fixed whitelist, a severity, evidence
        and a status (open / reviewed / closed).

    attribution report (`apex.attribution.report/v1`)
        closed trades broken down by strategy, regime (06.02, as of the open
        date), timing (holding bucket), realised cost (linked ledger entries)
        and risk (stop distance / R-multiple when a stop exists). The
        reconciliation error is the largest gap between a bucket sum and the
        total net P&L in bps — a double-count or a lost trade shows up there.

Five rules never bend:

    append-only        ledger lines are never updated or deleted; a correction
                       is a new entry carrying `supersedes`
    honest zero        no fills -> status `no_fills`, zero cost entries, no
                       number invented; missing fee stays null (`fee_basis`
                       unavailable), never zero
    deterministic id   entry_id / mistake_id derive from the source record, so
                       the same input never writes twice
    no look-ahead      fills, trades, routes, reconciliations, audit events and
                       cost models are sliced at their own date; a cost model
                       dated after a fill is not applied to that fill
    no gate authority  this module reports cost and mistakes only; it never
                       changes a strategy, a limit or live behaviour

Today on disk: 0 fills, 0 trades, 0 routing records, 0 reconciliation
mismatches, 5 audit events (none of them a mistake) and a cost model for both
instruments — so the honest answer is `no_fills`.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date as _date, datetime, timezone
from pathlib import Path

from records import (
    ATTRIBUTION_REPORT,
    COST_LEDGER,
    MISTAKE_LOG,
    stamp,
    validate,
)

UTC = timezone.utc

MODES = ("paper", "micro_live", "live")
CATEGORIES = ("data", "model", "execution", "process", "risk", "human")
SEVERITIES = ("low", "medium", "high")
MISTAKE_STATUSES = ("open", "reviewed", "closed")
DAY_STATUSES = ("no_fills", "no_closed_trades", "reporting")
TERMINAL_TRADE_STATES = ("closed", "stopped_out", "expired")
TIMING_BUCKETS = ("same_day", "1_to_3_days", "4_to_10_days", "over_10_days", "unknown")
RISK_BUCKETS = ("lt_minus_1R", "minus_1R_to_0", "0_to_1R", "gt_1R")

FILLS_DIR = Path("08_risk_execution/05_fill_tracking/fills")
TRADES_DIR = Path("08_risk_execution/06_trade_lifecycle/trades")
ROUTING_DIR = Path("08_risk_execution/04_order_routing/routing")
RECON_DIR = Path("08_risk_execution/07_position_reconciliation/recon")
AUDIT_DIR = Path("08_risk_execution/10_audit/audit")
COST_MODEL_DIR = Path("07_strategy/06_cost_model/cost")
REGIME_DIR = Path("06_forecasting/02_market_regime/regime")
INSTRUMENT_REGISTRY = Path("01_integrity/07_instrument_intel/instruments/registry.json")
BROKER_CONFIG = Path("01_integrity/07_instrument_intel/instruments/brokers/exness.json")
OUTPUT_DIR = Path("09_learning_eval/08_cost_mistake_ledger")

LEDGER_SUB = "ledger"
MISTAKES_SUB = "mistakes"
ATTRIBUTION_SUB = "attribution"

AUDIT_MISTAKE_TYPES = {
    "error": ("process", "medium", "audit error event"),
    "confirmation_rejected": ("human", "low", "human confirmation rejected"),
    "kill_switch_armed": ("risk", "high", "kill switch armed"),
}

LIMITS = {
    "append_only": "ledger and mistake lines are never updated or deleted; a correction is a new entry carrying supersedes",
    "honest_zero": "no fills -> status no_fills, zero cost entries and no number invented; missing components stay null",
    "missing_fee_is_null": "a missing commission or swap stays null with fee_basis unavailable; zero is never assumed",
    "cost_sign": "all cost components are cost-positive: a positive bps value is paid, negative is earned; commission and swap keep the broker sign",
    "realized_cost_definition": "realized_cost_bps = slippage_bps + commission_bps + any recorded spread/impact bps; it is null unless both slippage and commission are known",
    "model_cost_definition": "model_cost_bps = 07.06 base.round_trip_ex_carry_bps / legs (per-leg expected cost, ex carry) from the latest model dated on or before the fill",
    "variance_definition": "variance_bps = realized_cost_bps - model_cost_bps; null when either side is unavailable",
    "swap_not_in_variance": "swap is a financing (carry) item and is listed in components only; the 07.06 base is ex-carry so it is not mixed into the variance",
    "deterministic_ids": "entry_id and mistake_id derive from the source record; re-running on the same input writes nothing new",
    "no_look_ahead": "fills, trades, routes, reconciliations, audit events and cost models are sliced at their own date; a model dated after a fill is not applied",
    "attribution_method": "closed trades with a known net P&L and notional are grouped by strategy, open-date regime, holding bucket, linked cost and stop risk; bucket sums must match the total net bps",
    "risk_contribution": "risk contribution uses stop distance when a trade carries a stop; without one the trade is counted as missing risk, never assigned a default",
    "no_gate_authority": "this record is read-only evidence; it never changes a strategy, a limit, a mode or live behaviour",
}


@dataclass(frozen=True)
class LedgerSpec:
    version: str = "cost_mistake_ledger_v1"
    modes: tuple = MODES
    categories: tuple = CATEGORIES
    severities: tuple = SEVERITIES
    mistake_statuses: tuple = MISTAKE_STATUSES
    day_statuses: tuple = DAY_STATUSES
    timing_buckets: tuple = TIMING_BUCKETS

    def to_dict(self):
        return {
            "version": self.version,
            "modes": list(self.modes),
            "categories": list(self.categories),
            "severities": list(self.severities),
            "mistake_statuses": list(self.mistake_statuses),
            "day_statuses": list(self.day_statuses),
            "timing_buckets": list(self.timing_buckets),
            "components": ["spread_bps", "slippage_bps", "impact_bps", "commission", "swap"],
            "sign_convention": "positive = cost paid; negative = earned",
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
    if isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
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


def _parse_dt(value):
    if not isinstance(value, str) or len(value) < 10:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if len(text) == 10:
        text += "T00:00:00+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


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


# ---------------------------------------------------------------------- loaders


def _normalise_fill(raw):
    mode = raw.get("mode") if raw.get("mode") in MODES else None
    return {
        "fill_id": raw.get("fill_id"),
        "order_id": raw.get("order_id"),
        "trade_id": raw.get("trade_id"),
        "mode": mode,
        "instrument": raw.get("instrument"),
        "side": raw.get("side"),
        "lots": _num(raw.get("lots")),
        "price": _num(raw.get("price")),
        "commission": _num(raw.get("commission")),
        "swap": _num(raw.get("swap")),
        "deal_time": raw.get("deal_time") or raw.get("ts"),
        "deal_entry": raw.get("deal_entry"),
        "slippage_bps": _num(raw.get("slippage_bps")),
        "spread_bps": _num(raw.get("spread_bps")),
        "impact_bps": _num(raw.get("impact_bps")),
        "fill_basis": raw.get("fill_basis"),
        "orphan": raw.get("orphan") is True or "orphan_fill" in (raw.get("flags") or []),
        "flags": list(raw.get("flags") or []),
    }


def load_fills(apex_root, as_of):
    """Fills from fills/*.jsonl whose deal_time date is on or before as_of."""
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
                day = _date_of(row.get("deal_time") or row.get("ts"))
                if day is None:
                    problems.append({"file": path.name, "line": lineno, "reason": "deal_time_missing"})
                    continue
                if day > as_of:
                    continue
                fill = _normalise_fill(row)
                if fill["mode"] is None:
                    problems.append({"file": path.name, "line": lineno, "reason": "mode_invalid"})
                    continue
                fills.append(fill)
    fills.sort(key=lambda item: (str(item["deal_time"]), str(item["fill_id"])))
    return fills, {"files": files, "problems": problems}


def load_trades(apex_root, as_of):
    """Trade records dated on or before as_of (opened_at, or closed_at when opened_at is missing)."""
    folder = Path(apex_root) / TRADES_DIR
    trades = []
    files = []
    problems = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                problems.append({"file": path.name, "reason": "unreadable"})
                continue
            opened_day = _date_of(doc.get("opened_at"))
            closed_day = _date_of(doc.get("closed_at"))
            reference = opened_day or closed_day
            if reference is None or reference > as_of:
                continue
            mode = doc.get("mode") if doc.get("mode") in MODES else None
            trades.append(
                {
                    "trade_id": doc.get("trade_id") or path.stem,
                    "order_id": doc.get("order_id"),
                    "instrument": doc.get("instrument"),
                    "strategy_id": doc.get("strategy_id"),
                    "mode": mode,
                    "state": doc.get("state"),
                    "opened_at": doc.get("opened_at"),
                    "closed_at": doc.get("closed_at"),
                    "closed_by_as_of": closed_day is not None and closed_day <= as_of,
                    "entry": doc.get("entry") if isinstance(doc.get("entry"), dict) else {},
                    "pnl": doc.get("pnl") if isinstance(doc.get("pnl"), dict) else {},
                    "stop": doc.get("stop") if isinstance(doc.get("stop"), dict) else None,
                    "closed_lots": doc.get("closed_lots"),
                    "fills": doc.get("fills") if isinstance(doc.get("fills"), list) else [],
                    "source": _rel(apex_root, path),
                }
            )
            files.append(path.name)
    trades.sort(key=lambda item: (str(item["opened_at"]), str(item["trade_id"])))
    return trades, {"files": files, "problems": problems}


def load_routing(apex_root, as_of):
    """Routing records (08.04) evaluated on or before as_of."""
    folder = Path(apex_root) / ROUTING_DIR
    records = []
    problems = []
    if folder.exists():
        for path in sorted(folder.glob("*/*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                problems.append({"file": _rel(apex_root, path), "reason": "unreadable"})
                continue
            moment = doc.get("evaluated_at") or doc.get("as_of")
            day = _date_of(moment)
            if day is None or day > as_of:
                continue
            records.append(
                {
                    "order_id": doc.get("order_id") or path.stem,
                    "instrument": doc.get("instrument"),
                    "mode": doc.get("mode") if doc.get("mode") in MODES else None,
                    "status": doc.get("status"),
                    "blocked_by": list(doc.get("blocked_by") or []),
                    "evaluated_at": moment,
                    "source": _rel(apex_root, path),
                }
            )
    records.sort(key=lambda item: (str(item["evaluated_at"]), str(item["order_id"])))
    return records, {"problems": problems}


def load_recon(apex_root, as_of):
    """Reconciliation day records (08.07) dated on or before as_of."""
    folder = Path(apex_root) / RECON_DIR
    records = []
    problems = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                problems.append({"file": _rel(apex_root, path), "reason": "unreadable"})
                continue
            day = _date_of(doc.get("as_of")) or _date_of(path.stem)
            if day is None or day > as_of:
                continue
            records.append(
                {
                    "as_of": day,
                    "status": doc.get("status"),
                    "mode": doc.get("mode") if doc.get("mode") in MODES else None,
                    "mismatch_count": int(_num(doc.get("mismatch_count")) or 0),
                    "mismatches": doc.get("mismatches") if isinstance(doc.get("mismatches"), list) else [],
                    "source": _rel(apex_root, path),
                }
            )
    records.sort(key=lambda item: item["as_of"])
    return records, {"problems": problems}


def load_audit_events(apex_root, as_of):
    """Audit ledger events (08.10) with a ts date on or before as_of."""
    folder = Path(apex_root) / AUDIT_DIR
    events = []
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
                    continue
                day = _date_of(row.get("ts"))
                if day is None or day > as_of:
                    continue
                events.append(
                    {
                        "event_id": row.get("event_id"),
                        "ts": row.get("ts"),
                        "type": row.get("type"),
                        "order_id": row.get("order_id"),
                        "trade_id": row.get("trade_id"),
                        "mode": row.get("mode") if row.get("mode") in MODES else None,
                        "payload": row.get("payload") if isinstance(row.get("payload"), dict) else {},
                        "source": _rel(apex_root, path),
                    }
                )
    events.sort(key=lambda item: (str(item["ts"]), str(item["event_id"])))
    return events, {"files": files, "problems": problems}


def load_cost_models(apex_root, as_of):
    """Cost model records (07.06) grouped by instrument, only those dated <= as_of."""
    folder = Path(apex_root) / COST_MODEL_DIR
    models = {}
    if folder.exists():
        for instrument_dir in sorted(folder.iterdir()):
            if not instrument_dir.is_dir():
                continue
            for path in sorted(instrument_dir.glob("*.json")):
                doc = _read_json(path)
                if not isinstance(doc, dict):
                    continue
                day = _date_of(doc.get("as_of")) or _date_of(path.stem)
                if day is None or day > as_of:
                    continue
                if doc.get("available") is False:
                    continue
                instrument = doc.get("instrument") or instrument_dir.name
                base = doc.get("base") if isinstance(doc.get("base"), dict) else {}
                round_trip = _num(base.get("round_trip_ex_carry_bps"))
                spec = doc.get("spec") if isinstance(doc.get("spec"), dict) else {}
                legs = _num(spec.get("legs")) or 2.0
                if round_trip is None:
                    parts = [_num(base.get(key)) for key in ("spread_bps", "slippage_bps", "commission_bps")]
                    if any(part is None for part in parts):
                        continue
                    round_trip = sum(parts)
                if legs <= 0:
                    continue
                models.setdefault(instrument, []).append(
                    {
                        "as_of": day,
                        "model_cost_bps": _round(round_trip / legs),
                        "round_trip_ex_carry_bps": _round(round_trip),
                        "legs": legs,
                        "source": _rel(apex_root, path),
                    }
                )
    for rows in models.values():
        rows.sort(key=lambda item: item["as_of"])
    return models


def model_cost_for(models, instrument, day):
    """Latest cost model for the instrument dated on or before the fill date."""
    if not instrument or not day:
        return None
    rows = [row for row in (models.get(instrument) or []) if row["as_of"] <= day]
    if not rows:
        return None
    return rows[-1]


def load_instrument_sizes(apex_root):
    """Contract size per instrument from the 01.07 registry (fallback: broker config)."""
    sizes = {}
    registry = _read_json(Path(apex_root) / INSTRUMENT_REGISTRY)
    if isinstance(registry, dict):
        for row in registry.get("instruments") or []:
            if isinstance(row, dict) and row.get("symbol"):
                size = _num(row.get("contract_size"))
                if size:
                    sizes[str(row["symbol"]).upper()] = size
    broker = _read_json(Path(apex_root) / BROKER_CONFIG)
    if isinstance(broker, dict):
        for symbol, row in (broker.get("symbols") or {}).items():
            if isinstance(row, dict):
                size = _num(row.get("contract_size"))
                if size and str(symbol).upper() not in sizes:
                    sizes[str(symbol).upper()] = size
    return sizes


def load_regime_history(apex_root, as_of):
    """Point-in-time regime labels from 06.02, grouped by instrument and sorted by date."""
    folder = Path(apex_root) / REGIME_DIR
    history = {}
    if not folder.exists():
        return history
    for instrument_dir in sorted(folder.iterdir()):
        if not instrument_dir.is_dir():
            continue
        seen = {}
        for path in sorted(instrument_dir.glob("*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            rows = []
            if doc.get("regime") and _date_of(doc.get("as_of")):
                rows.append({"date": _date_of(doc.get("as_of")), "regime": doc.get("regime")})
            for row in doc.get("history") or []:
                if isinstance(row, dict) and row.get("regime") and _date_of(row.get("date")):
                    rows.append({"date": _date_of(row.get("date")), "regime": row.get("regime")})
            for row in rows:
                if row["date"] <= as_of:
                    seen[row["date"]] = row["regime"]
        history[instrument_dir.name] = sorted((day, regime) for day, regime in seen.items())
    return history


def regime_at(history, instrument, day):
    """Latest regime label dated on or before the trade open date."""
    rows = [row for row in (history.get(instrument) or []) if row[0] <= day]
    if not rows:
        return None
    return rows[-1][1]


def load_existing_lines(folder):
    """Existing ledger / mistake lines, keyed by id, plus raw per-month rows."""
    folder = Path(folder)
    entries = []
    by_id = {}
    if folder.exists():
        for path in sorted(folder.glob("*.jsonl")):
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
                if isinstance(row, dict):
                    entries.append(row)
                    key = row.get("entry_id") or row.get("mistake_id")
                    if key:
                        by_id[key] = row
    return entries, by_id


def load_feed(path):
    """Manual cost / mistake feed — a list or an object holding a list."""
    if not path:
        return [], None
    doc = _read_json(path)
    if doc is None:
        return [], "feed_unreadable"
    if isinstance(doc, list):
        return [row for row in doc if isinstance(row, dict)], None
    if isinstance(doc, dict):
        for key in ("rows", "entries", "costs", "mistakes", "items"):
            if isinstance(doc.get(key), list):
                return [row for row in doc[key] if isinstance(row, dict)], None
        return [doc], None
    return [], "feed_invalid"


# ------------------------------------------------------------------ cost entries

COMPONENT_KEYS = ("spread_bps", "slippage_bps", "impact_bps", "commission", "swap")


def _notional(instrument, lots, price, sizes):
    size = sizes.get(str(instrument or "").upper())
    if size is None or lots is None or price is None:
        return None
    if lots <= 0 or price <= 0:
        return None
    return lots * price * size


def _component_block(
    *,
    spread_bps=None,
    slippage_bps=None,
    impact_bps=None,
    commission=None,
    swap=None,
    notional=None,
    basis_note=None,
):
    basis = {key: ("recorded" if value is not None else "unavailable") for key, value in (
        ("spread_bps", spread_bps),
        ("slippage_bps", slippage_bps),
        ("impact_bps", impact_bps),
    )}
    commission_bps = None
    swap_bps = None
    if commission is not None:
        basis["commission"] = "provided"
        if notional:
            commission_bps = _round(-commission / notional * 10000.0)
    else:
        basis["commission"] = "unavailable"
    if swap is not None:
        basis["swap"] = "provided"
        if notional:
            swap_bps = _round(-swap / notional * 10000.0)
    else:
        basis["swap"] = "unavailable"
    components = {
        "spread_bps": _round(spread_bps),
        "slippage_bps": _round(slippage_bps),
        "impact_bps": _round(impact_bps),
        "commission": _round(commission, 6),
        "swap": _round(swap, 6),
        "commission_bps": commission_bps,
        "swap_bps": swap_bps,
    }
    if basis_note:
        basis["note"] = basis_note
    return components, basis


def _realized_from_components(components, basis):
    """Realized cost in bps, or (None, reason). Slippage and commission must both be known."""
    if components["slippage_bps"] is None:
        return None, "slippage_unavailable"
    if components["commission_bps"] is None:
        return None, "commission_unavailable_or_notional_unknown"
    total = components["slippage_bps"] + components["commission_bps"]
    if components["spread_bps"] is not None:
        total += components["spread_bps"]
    if components["impact_bps"] is not None:
        total += components["impact_bps"]
    return _round(total), None


def _fee_basis(components):
    known = components["commission"] is not None and components["swap"] is not None
    return "known" if known else "unavailable"


def _apply_model(entry, models, instrument, day):
    model = model_cost_for(models, instrument, day)
    if model is None:
        entry["model_cost_bps"] = None
        entry["model_source"] = None
        entry["variance_bps"] = None
        return "model_cost_unavailable"
    entry["model_cost_bps"] = model["model_cost_bps"]
    entry["model_source"] = model["source"]
    if entry["realized_cost_bps"] is not None:
        entry["variance_bps"] = _round(entry["realized_cost_bps"] - model["model_cost_bps"])
    else:
        entry["variance_bps"] = None
    return None


def build_cost_entry(fill, *, trades_by_order, cost_models, sizes, apex_root):
    """One cost entry per fill. Deterministic entry_id from the fill identity."""
    instrument = fill.get("instrument")
    day = _date_of(fill.get("deal_time"))
    notional = _notional(instrument, fill.get("lots"), fill.get("price"), sizes)
    components, basis = _component_block(
        spread_bps=fill.get("spread_bps"),
        slippage_bps=fill.get("slippage_bps"),
        impact_bps=fill.get("impact_bps"),
        commission=fill.get("commission"),
        swap=fill.get("swap"),
        notional=notional,
    )
    realized, realized_reason = _realized_from_components(components, basis)
    trade_id = fill.get("trade_id") or trades_by_order.get(fill.get("order_id"))
    entry = {
        "entry_id": "cost-" + sha256_hex(
            canonical_json({"source": "fill", "fill_id": fill["fill_id"], "deal_time": fill.get("deal_time")})
        )[:16],
        "ts": fill.get("deal_time"),
        "order_id": fill.get("order_id"),
        "trade_id": trade_id,
        "instrument": instrument,
        "mode": fill["mode"],
        "fill_id": fill["fill_id"],
        "components": components,
        "component_basis": basis,
        "model_cost_bps": None,
        "model_source": None,
        "realized_cost_bps": realized,
        "variance_bps": None,
        "fee_basis": _fee_basis(components),
        "source": "08.05:fills",
        "reason": realized_reason or "realized_cost_from_recorded_components",
        "supersedes": None,
    }
    model_reason = _apply_model(entry, cost_models, instrument, day)
    if model_reason and entry["realized_cost_bps"] is None:
        entry["reason"] = realized_reason
    elif model_reason:
        entry["reason"] = model_reason
    return entry


def build_manual_cost_entry(row, *, cost_models, sizes, apex_root):
    """A manual cost row turned into a cost entry (returns (entry, problem))."""
    ts = row.get("ts") or row.get("at")
    day = _date_of(ts)
    instrument = row.get("instrument")
    mode = row.get("mode") if row.get("mode") in MODES else None
    if day is None:
        return None, {"source": "manual_cost", "reason": "ts_missing_or_invalid"}
    if not instrument:
        return None, {"source": "manual_cost", "reason": "instrument_missing"}
    if mode is None:
        return None, {"source": "manual_cost", "reason": "mode_invalid"}

    raw_components = row.get("components") if isinstance(row.get("components"), dict) else {}
    notional = _notional(instrument, _num(row.get("lots")), _num(row.get("price")), sizes)
    components, basis = _component_block(
        spread_bps=_num(raw_components.get("spread_bps")),
        slippage_bps=_num(raw_components.get("slippage_bps")),
        impact_bps=_num(raw_components.get("impact_bps")),
        commission=_num(raw_components.get("commission")),
        swap=_num(raw_components.get("swap")),
        notional=notional,
        basis_note="manual_feed",
    )
    realized = _num(row.get("realized_cost_bps"))
    if realized is not None:
        realized = _round(realized)
        realized_reason = "manual_realized_cost"
    else:
        realized, realized_reason = _realized_from_components(components, basis)

    entry_id = row.get("entry_id")
    if not entry_id:
        identity = {
            "source": "manual",
            "ts": ts,
            "instrument": instrument,
            "mode": mode,
            "components": components,
            "order_id": row.get("order_id"),
            "trade_id": row.get("trade_id"),
        }
        entry_id = "cost-" + sha256_hex(canonical_json(identity))[:16]
    fee_basis = row.get("fee_basis")
    if fee_basis not in ("known", "unavailable"):
        fee_basis = _fee_basis(components)
    entry = {
        "entry_id": str(entry_id),
        "ts": ts,
        "order_id": row.get("order_id"),
        "trade_id": row.get("trade_id"),
        "instrument": instrument,
        "mode": mode,
        "fill_id": row.get("fill_id"),
        "components": components,
        "component_basis": basis,
        "model_cost_bps": _num(row.get("model_cost_bps")),
        "model_source": row.get("model_source"),
        "realized_cost_bps": realized,
        "variance_bps": None,
        "fee_basis": fee_basis,
        "source": "manual",
        "reason": row.get("reason") or realized_reason,
        "supersedes": row.get("supersedes"),
    }
    if entry["model_cost_bps"] is not None:
        if entry["realized_cost_bps"] is not None:
            entry["variance_bps"] = _round(entry["realized_cost_bps"] - entry["model_cost_bps"])
    else:
        model_reason = _apply_model(entry, cost_models, instrument, day)
        if model_reason and entry["reason"] in (None, "", realized_reason):
            entry["reason"] = entry["reason"] or model_reason
    if not entry["reason"]:
        entry["reason"] = "manual_cost_entry"
    return entry, None


# --------------------------------------------------------------- mistake entries


def _mistake_id(source, key):
    return "mist-" + sha256_hex(canonical_json({"source": source, "key": key}))[:16]


def make_mistake(*, source, key, ts, category, severity, ref, description, evidence, source_path, loss_bps=None, lesson=None, status="open"):
    return {
        "mistake_id": _mistake_id(source, key),
        "ts": ts,
        "category": category,
        "severity": severity,
        "ref": ref,
        "description": description,
        "evidence": evidence,
        "loss_bps": _round(loss_bps) if loss_bps is not None else None,
        "status": status,
        "lesson": lesson,
        "source": source_path,
    }


def scan_routing_mistakes(records):
    """Rejected and blocked routes are mistakes; simulated and sent routes are not."""
    out = []
    for record in records:
        status = record.get("status")
        if status not in ("rejected", "blocked"):
            continue
        reasons = ", ".join(str(item) for item in record.get("blocked_by") or []) or "unspecified"
        if status == "rejected":
            category, severity = "execution", "medium"
            description = f"order {record.get('order_id')} rejected by routing: {reasons}"
        else:
            category, severity = "process", "low"
            description = f"order {record.get('order_id')} blocked by gates: {reasons}"
        out.append(
            make_mistake(
                source="routing",
                key={"order_id": record.get("order_id"), "evaluated_at": record.get("evaluated_at"), "status": status},
                ts=record.get("evaluated_at"),
                category=category,
                severity=severity,
                ref={"kind": "order", "id": record.get("order_id")},
                description=description,
                evidence={
                    "status": status,
                    "blocked_by": record.get("blocked_by") or [],
                    "instrument": record.get("instrument"),
                    "mode": record.get("mode"),
                },
                source_path=record.get("source"),
            )
        )
    return out


def scan_fill_mistakes(fills):
    """An orphan fill (a deal linked to no known order) is an execution mistake."""
    out = []
    for fill in fills:
        if not fill.get("orphan"):
            continue
        out.append(
            make_mistake(
                source="fill",
                key={"fill_id": fill["fill_id"], "deal_time": fill.get("deal_time")},
                ts=fill.get("deal_time"),
                category="execution",
                severity="high",
                ref={"kind": "fill", "id": fill["fill_id"]},
                description=f"orphan fill {fill['fill_id']} on {fill.get('instrument')} linked to no known order",
                evidence={
                    "fill_id": fill["fill_id"],
                    "order_id": fill.get("order_id"),
                    "mode": fill["mode"],
                    "lots": fill.get("lots"),
                    "price": fill.get("price"),
                    "flags": fill.get("flags") or [],
                },
                source_path="08.05:fills",
            )
        )
    return out


def scan_recon_mistakes(records):
    """A reconciliation mismatch is a process mistake; no_book / unavailable are not."""
    out = []
    for record in records:
        if not (record.get("status") == "mismatch" or record.get("mismatch_count", 0) > 0):
            continue
        out.append(
            make_mistake(
                source="recon",
                key={"as_of": record.get("as_of"), "status": record.get("status"), "mismatch_count": record.get("mismatch_count")},
                ts=record.get("as_of"),
                category="process",
                severity="high",
                ref={"kind": "reconciliation", "id": record.get("as_of")},
                description=f"position reconciliation mismatch on {record.get('as_of')}: {record.get('mismatch_count')} mismatch(es)",
                evidence={
                    "as_of": record.get("as_of"),
                    "status": record.get("status"),
                    "mismatch_count": record.get("mismatch_count"),
                    "mode": record.get("mode"),
                },
                source_path=record.get("source"),
            )
        )
    return out


def scan_audit_mistakes(events):
    """Audit events that record a failure: error, rejected confirmation, armed kill switch, broker rejection, mismatch."""
    out = []
    for event in events:
        event_type = event.get("type")
        payload = event.get("payload") or {}
        category = severity = None
        description = None
        if event_type in AUDIT_MISTAKE_TYPES:
            category, severity, label = AUDIT_MISTAKE_TYPES[event_type]
            description = f"audit {label} ({event_type}) by {payload.get('actor') or event.get('event_id')}"
        elif event_type == "broker_response" and payload.get("status") == "rejected":
            category, severity = "execution", "medium"
            description = f"broker rejected order {event.get('order_id')}"
        elif event_type == "reconciliation" and (_num(payload.get("mismatch_count")) or 0) > 0:
            category, severity = "process", "high"
            description = f"audit reconciliation recorded {payload.get('mismatch_count')} mismatch(es)"
        if category is None:
            continue
        out.append(
            make_mistake(
                source="audit",
                key={"event_id": event.get("event_id"), "type": event_type},
                ts=event.get("ts"),
                category=category,
                severity=severity,
                ref={"kind": "audit", "id": event.get("event_id")},
                description=description,
                evidence={
                    "event_id": event.get("event_id"),
                    "type": event_type,
                    "order_id": event.get("order_id"),
                    "trade_id": event.get("trade_id"),
                    "mode": event.get("mode"),
                    "payload": payload,
                },
                source_path=event.get("source"),
            )
        )
    return out


def build_manual_mistake(row):
    """A manual mistake row -> mistake entry (returns (entry, problem))."""
    ts = row.get("ts") or row.get("at")
    if _date_of(ts) is None:
        return None, {"source": "manual_mistake", "reason": "ts_missing_or_invalid"}
    category = row.get("category")
    if category not in CATEGORIES:
        return None, {"source": "manual_mistake", "reason": "category_not_whitelisted"}
    severity = row.get("severity")
    if severity not in SEVERITIES:
        return None, {"source": "manual_mistake", "reason": "severity_not_whitelisted"}
    description = row.get("description")
    if not isinstance(description, str) or not description.strip():
        return None, {"source": "manual_mistake", "reason": "description_missing"}
    status = row.get("status") if row.get("status") in MISTAKE_STATUSES else "open"
    mistake_id = row.get("mistake_id")
    if not mistake_id:
        identity = {
            "source": "manual",
            "ts": ts,
            "category": category,
            "severity": severity,
            "description": description.strip(),
        }
        mistake_id = "mist-" + sha256_hex(canonical_json(identity))[:16]
    entry = {
        "mistake_id": str(mistake_id),
        "ts": ts,
        "category": category,
        "severity": severity,
        "ref": row.get("ref"),
        "description": description.strip(),
        "evidence": row.get("evidence") if isinstance(row.get("evidence"), dict) else {},
        "loss_bps": _round(_num(row.get("loss_bps"))),
        "status": status,
        "lesson": row.get("lesson"),
        "source": "manual",
    }
    return entry, None


# ------------------------------------------------------------------ attribution


def _trade_notional(trade):
    entry = trade.get("entry") or {}
    pnl = trade.get("pnl") or {}
    price = _num(entry.get("price"))
    lots = _num(trade.get("closed_lots"))
    if lots is None:
        lots = _num(entry.get("lots"))
    size = _num(pnl.get("contract_size"))
    if price is None or lots is None or size is None:
        return None
    if price <= 0 or lots <= 0 or size <= 0:
        return None
    return price * lots * size


def _holding_bucket(opened_at, closed_at):
    opened = _parse_dt(opened_at)
    closed = _parse_dt(closed_at)
    if opened is None or closed is None:
        return "unknown"
    days = (closed - opened).total_seconds() / 86400.0
    if days < 1:
        return "same_day"
    if days <= 3:
        return "1_to_3_days"
    if days <= 10:
        return "4_to_10_days"
    return "over_10_days"


def _stop_risk_bps(trade, entry_price):
    stop = trade.get("stop")
    if not isinstance(stop, dict):
        return None
    bps = _num(stop.get("bps"))
    if bps is not None and bps > 0:
        return bps
    stop_price = _num(stop.get("price"))
    if stop_price is not None and entry_price not in (None, 0):
        return abs(entry_price - stop_price) / abs(entry_price) * 10000.0
    return None


def _add_bucket(buckets, label, net_bps, gross_bps, net_currency):
    block = buckets.setdefault(
        label, {"trades": 0, "net_bps": 0.0, "gross_bps": 0.0, "net_currency": 0.0}
    )
    block["trades"] += 1
    block["net_bps"] += net_bps
    block["gross_bps"] += gross_bps if gross_bps is not None else 0.0
    block["net_currency"] += net_currency if net_currency is not None else 0.0
    return block


def _finalise_buckets(buckets):
    out = {}
    for label in sorted(buckets):
        block = buckets[label]
        out[label] = {
            "trades": block["trades"],
            "net_bps": _round(block["net_bps"]),
            "gross_bps": _round(block["gross_bps"]),
            "net_currency": _round(block["net_currency"], 6),
        }
    return out


def build_attribution(
    *,
    as_of,
    trades,
    cost_entries,
    regime_history,
    fills_count,
    mistakes_all,
    spec,
):
    """Attribution report payload (without schema) for one as-of date."""
    closed = [
        trade
        for trade in trades
        if trade.get("closed_by_as_of")
        and trade.get("state") in TERMINAL_TRADE_STATES
        and _num((trade.get("pnl") or {}).get("net")) is not None
    ]

    by_strategy = {}
    by_regime = {}
    by_timing = {}
    risk_buckets = {}
    attributed = 0
    missing_notional = 0
    total_net_bps = 0.0
    total_gross_bps = 0.0
    total_net_currency = 0.0
    risk_values = []
    missing_risk = 0
    fee_bps_total = 0.0
    fee_bps_trades = 0

    entries_by_order = {}
    for entry in cost_entries:
        order_id = entry.get("order_id")
        if order_id:
            entries_by_order.setdefault(order_id, []).append(entry)

    closed_orders = set()
    for trade in closed:
        closed_orders.add(trade.get("order_id"))

    for trade in closed:
        pnl = trade.get("pnl") or {}
        net = _num(pnl.get("net"))
        gross = _num(pnl.get("gross"))
        notional = _trade_notional(trade)
        if notional is None:
            missing_notional += 1
            continue
        net_bps = net / notional * 10000.0
        gross_bps = gross / notional * 10000.0 if gross is not None else None
        net_currency = net
        attributed += 1
        total_net_bps += net_bps
        total_gross_bps += gross_bps if gross_bps is not None else 0.0
        total_net_currency += net_currency

        _add_bucket(by_strategy, trade.get("strategy_id") or "unassigned", net_bps, gross_bps, net_currency)
        regime = regime_at(regime_history, trade.get("instrument"), _date_of(trade.get("opened_at")))
        _add_bucket(by_regime, regime or "unassigned", net_bps, gross_bps, net_currency)
        _add_bucket(
            by_timing,
            _holding_bucket(trade.get("opened_at"), trade.get("closed_at")),
            net_bps,
            gross_bps,
            net_currency,
        )

        fees_total = _num(pnl.get("fees_total"))
        if fees_total is not None:
            fee_bps_total += fees_total / notional * 10000.0
            fee_bps_trades += 1

        entry_price = _num((trade.get("entry") or {}).get("price"))
        risk_bps = _stop_risk_bps(trade, entry_price)
        if risk_bps and risk_bps > 0:
            r_multiple = net_bps / risk_bps
            risk_values.append({"risk_bps": risk_bps, "r_multiple": r_multiple})
            if r_multiple < -1:
                label = "lt_minus_1R"
            elif r_multiple < 0:
                label = "minus_1R_to_0"
            elif r_multiple < 1:
                label = "0_to_1R"
            else:
                label = "gt_1R"
            risk_buckets[label] = risk_buckets.get(label, 0) + 1
        else:
            missing_risk += 1

    strategy_buckets = _finalise_buckets(by_strategy)
    regime_buckets = _finalise_buckets(by_regime)
    timing_buckets = _finalise_buckets(by_timing)

    ledger_entries = cost_entries
    realized_values = [
        _num(entry.get("realized_cost_bps"))
        for entry in ledger_entries
        if _num(entry.get("realized_cost_bps")) is not None
    ]
    model_values = [
        _num(entry.get("model_cost_bps"))
        for entry in ledger_entries
        if _num(entry.get("model_cost_bps")) is not None
    ]
    variance_values = [
        _num(entry.get("variance_bps"))
        for entry in ledger_entries
        if _num(entry.get("variance_bps")) is not None
    ]
    by_mode = {}
    for entry in ledger_entries:
        mode = entry.get("mode") or "unknown"
        by_mode[mode] = by_mode.get(mode, 0) + 1

    ledger_block = {
        "entries": len(ledger_entries),
        "by_mode": dict(sorted(by_mode.items())),
        "realized_mean_bps": _round(sum(realized_values) / len(realized_values)) if realized_values else None,
        "model_mean_bps": _round(sum(model_values) / len(model_values)) if model_values else None,
        "variance_mean_bps": _round(sum(variance_values) / len(variance_values)) if variance_values else None,
        "variance_n": len(variance_values),
        "fee_basis_unavailable": sum(1 for entry in ledger_entries if entry.get("fee_basis") == "unavailable"),
    }

    mistake_categories = {}
    mistake_severities = {}
    for entry in mistakes_all:
        category = entry.get("category") or "unknown"
        severity = entry.get("severity") or "unknown"
        mistake_categories[category] = mistake_categories.get(category, 0) + 1
        mistake_severities[severity] = mistake_severities.get(severity, 0) + 1
    mistakes_block = {
        "entries": len(mistakes_all),
        "by_category": dict(sorted(mistake_categories.items())),
        "by_severity": dict(sorted(mistake_severities.items())),
        "open": sum(1 for entry in mistakes_all if entry.get("status") == "open"),
    }

    closed_entries = [
        entry
        for entry in ledger_entries
        if entry.get("order_id") in closed_orders and entry.get("order_id") is not None
    ]
    closed_realized = [_num(entry.get("realized_cost_bps")) for entry in closed_entries]
    closed_model = [_num(entry.get("model_cost_bps")) for entry in closed_entries]
    cost_available = bool(closed_entries)
    by_cost = {
        "available": cost_available,
        "reason": None if cost_available else "no_cost_entries_for_closed_trades",
        "entries": len(closed_entries),
        "trades_with_cost": len({entry.get("order_id") for entry in closed_entries}),
        "trades_missing_cost": max(0, attributed - len({entry.get("order_id") for entry in closed_entries})),
        "realized_cost_bps": _round(sum(value for value in closed_realized if value is not None))
        if cost_available and any(value is not None for value in closed_realized)
        else None,
        "model_cost_bps": _round(sum(value for value in closed_model if value is not None))
        if cost_available and any(value is not None for value in closed_model)
        else None,
        "fee_bps_recorded": _round(fee_bps_total) if fee_bps_trades else None,
        "fee_bps_trades": fee_bps_trades,
    }

    if risk_values:
        by_risk = {
            "available": True,
            "reason": None,
            "trades_with_risk": len(risk_values),
            "trades_missing_risk": missing_risk,
            "risk_bps_mean": _round(sum(row["risk_bps"] for row in risk_values) / len(risk_values)),
            "r_multiple_mean": _round(sum(row["r_multiple"] for row in risk_values) / len(risk_values)),
            "buckets": dict(sorted(risk_buckets.items())),
        }
    else:
        by_risk = {
            "available": False,
            "reason": "no_closed_trade_with_stop" if closed else "no_closed_trades",
            "trades_with_risk": 0,
            "trades_missing_risk": missing_risk,
            "risk_bps_mean": None,
            "r_multiple_mean": None,
            "buckets": {},
        }

    if attributed == 0:
        total = {
            "trades": 0,
            "net_bps": None,
            "gross_bps": None,
            "net_currency": None,
            "missing_notional": missing_notional,
        }
    else:
        total = {
            "trades": attributed,
            "net_bps": _round(total_net_bps),
            "gross_bps": _round(total_gross_bps),
            "net_currency": _round(total_net_currency, 6),
            "missing_notional": missing_notional,
        }

    if attributed == 0:
        reconciliation_error = None
    else:
        diffs = []
        for buckets in (strategy_buckets, regime_buckets, timing_buckets):
            bucket_sum = sum(block["net_bps"] for block in buckets.values())
            diffs.append(abs(total["net_bps"] - _round(bucket_sum)))
        reconciliation_error = _round(max(diffs)) if diffs else None

    if fills_count == 0 and attributed == 0:
        status = "no_fills"
        available = False
        reason = f"no fills and no closed trades through {as_of} — nothing to attribute"
    elif attributed == 0:
        status = "no_closed_trades"
        available = False
        if closed:
            reason = f"{len(closed)} closed trade(s) through {as_of} carry no notional/P&L — attribution unavailable"
        else:
            reason = f"{fills_count} fill(s) through {as_of} but no closed trade with realised P&L — attribution unavailable"
    else:
        status = "reporting"
        available = True
        reason = f"attribution over {attributed} closed trade(s) through {as_of}"

    return {
        "as_of": as_of,
        "available": available,
        "status": status,
        "counts": {
            "fills": fills_count,
            "closed_trades": len(closed),
            "attributed_trades": attributed,
            "cost_entries": len(ledger_entries),
            "mistake_entries": len(mistakes_all),
        },
        "total": total,
        "by_strategy": {
            "available": attributed > 0,
            "reason": None if attributed > 0 else "no_attributed_trades",
            "buckets": strategy_buckets,
        },
        "by_regime": {
            "available": attributed > 0 and any(label != "unassigned" for label in regime_buckets),
            "reason": None
            if (attributed > 0 and any(label != "unassigned" for label in regime_buckets))
            else ("no_regime_record_before_open" if attributed > 0 else "no_attributed_trades"),
            "buckets": regime_buckets,
        },
        "by_timing": {
            "available": attributed > 0,
            "reason": None if attributed > 0 else "no_attributed_trades",
            "buckets": timing_buckets,
        },
        "by_cost": by_cost,
        "by_risk": by_risk,
        "reconciliation_error_bps": reconciliation_error,
        "ledger": ledger_block,
        "mistakes": mistakes_block,
        "reason": reason,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }


# ----------------------------------------------------------------------- build


def build_ledger(
    apex_root,
    as_of,
    spec=None,
    cost_feed=None,
    mistake_feed=None,
    existing_cost=None,
    existing_mistakes=None,
):
    """Build new cost / mistake entries and the attribution report for one as-of date.

    `existing_cost` / `existing_mistakes` default to the ledger files on disk —
    they are what makes the run an idempotent resume.
    """
    apex_root = Path(apex_root)
    spec = spec or LedgerSpec()
    as_of = str(as_of)[:10]

    fills, fills_info = load_fills(apex_root, as_of)
    trades, trades_info = load_trades(apex_root, as_of)
    routing, routing_info = load_routing(apex_root, as_of)
    recon, recon_info = load_recon(apex_root, as_of)
    audit_events, audit_info = load_audit_events(apex_root, as_of)
    cost_models = load_cost_models(apex_root, as_of)
    sizes = load_instrument_sizes(apex_root)
    regime_history = load_regime_history(apex_root, as_of)

    output_root = apex_root / OUTPUT_DIR
    if existing_cost is None:
        existing_cost, _ = load_existing_lines(output_root / LEDGER_SUB)
    if existing_mistakes is None:
        existing_mistakes, _ = load_existing_lines(output_root / MISTAKES_SUB)
    seen_cost_ids = {entry.get("entry_id") for entry in existing_cost if entry.get("entry_id")}
    seen_mistake_ids = {entry.get("mistake_id") for entry in existing_mistakes if entry.get("mistake_id")}

    trades_by_order = {}
    for trade in trades:
        if trade.get("order_id"):
            trades_by_order[trade["order_id"]] = trade["trade_id"]

    problems = []
    new_cost_entries = []
    skipped_cost = 0

    for fill in fills:
        entry = build_cost_entry(
            fill,
            trades_by_order=trades_by_order,
            cost_models=cost_models,
            sizes=sizes,
            apex_root=apex_root,
        )
        if entry["entry_id"] in seen_cost_ids:
            skipped_cost += 1
            continue
        seen_cost_ids.add(entry["entry_id"])
        new_cost_entries.append(entry)

    cost_rows, cost_feed_problem = load_feed(cost_feed)
    if cost_feed_problem:
        problems.append({"source": "manual_cost", "reason": cost_feed_problem})
    for row in cost_rows:
        entry, problem = build_manual_cost_entry(row, cost_models=cost_models, sizes=sizes, apex_root=apex_root)
        if problem:
            problems.append(problem)
            continue
        if entry["entry_id"] in seen_cost_ids:
            skipped_cost += 1
            continue
        seen_cost_ids.add(entry["entry_id"])
        new_cost_entries.append(entry)

    new_mistake_entries = []
    skipped_mistakes = 0
    scanned = (
        scan_routing_mistakes(routing)
        + scan_fill_mistakes(fills)
        + scan_recon_mistakes(recon)
        + scan_audit_mistakes(audit_events)
    )
    mistake_rows, mistake_feed_problem = load_feed(mistake_feed)
    if mistake_feed_problem:
        problems.append({"source": "manual_mistake", "reason": mistake_feed_problem})
    for row in mistake_rows:
        entry, problem = build_manual_mistake(row)
        if problem:
            problems.append(problem)
            continue
        scanned.append(entry)

    for entry in scanned:
        if entry["mistake_id"] in seen_mistake_ids:
            skipped_mistakes += 1
            continue
        seen_mistake_ids.add(entry["mistake_id"])
        new_mistake_entries.append(entry)

    new_cost_entries.sort(key=lambda item: (str(item["ts"]), item["entry_id"]))
    new_mistake_entries.sort(key=lambda item: (str(item["ts"]), item["mistake_id"]))

    merged_cost = [
        entry
        for entry in list(existing_cost) + new_cost_entries
        if (_date_of(entry.get("ts")) or "") <= as_of
    ]
    merged_mistakes = [
        entry
        for entry in list(existing_mistakes) + new_mistake_entries
        if (_date_of(entry.get("ts")) or "") <= as_of
    ]

    report = build_attribution(
        as_of=as_of,
        trades=trades,
        cost_entries=merged_cost,
        regime_history=regime_history,
        fills_count=len(fills),
        mistakes_all=merged_mistakes,
        spec=spec,
    )
    report["inputs"] = {
        "fills": {"files": fills_info["files"], "problems": fills_info["problems"]},
        "trades": {"files": trades_info["files"], "problems": trades_info["problems"]},
        "routing": {"problems": routing_info["problems"]},
        "recon": {"problems": recon_info["problems"]},
        "audit": {"files": audit_info["files"], "problems": audit_info["problems"]},
        "audit_events": len(audit_events),
        "cost_models": {instrument: rows[-1]["as_of"] for instrument, rows in sorted(cost_models.items()) if rows},
        "manual_problems": problems,
    }

    return {
        "as_of": as_of,
        "cost_entries": new_cost_entries,
        "mistake_entries": new_mistake_entries,
        "skipped_cost": skipped_cost,
        "skipped_mistakes": skipped_mistakes,
        "report": report,
        "problems": problems,
    }


# ----------------------------------------------------------------------- write


def _month_of(ts):
    day = _date_of(ts)
    return day[:7] if day else "unknown"


def _append_entries(folder, entries, schema, prefix_key):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    by_month = {}
    for entry in entries:
        stamped = validate(stamp(entry, schema))
        by_month.setdefault(_month_of(entry.get("ts")), []).append(stamped)
    written = []
    for month, rows in sorted(by_month.items()):
        path = folder / f"{month}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        written.append({"path": str(path), "lines": len(rows)})
    return written


def write_ledger(apex_root, outcome, out_dir=None, spec=None):
    """Append new entries to month files and write the attribution day report."""
    root = Path(out_dir) if out_dir else Path(apex_root) / OUTPUT_DIR
    cost_written = _append_entries(root / LEDGER_SUB, outcome["cost_entries"], COST_LEDGER, "entry_id")
    mistake_written = _append_entries(root / MISTAKES_SUB, outcome["mistake_entries"], MISTAKE_LOG, "mistake_id")

    report = validate(stamp(outcome["report"], ATTRIBUTION_REPORT))
    attr_dir = root / ATTRIBUTION_SUB
    attr_dir.mkdir(parents=True, exist_ok=True)
    report_path = attr_dir / f"{outcome['as_of']}.json"
    changed = _read_json(report_path) != report
    if changed:
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "cost": {"files": cost_written, "entries": len(outcome["cost_entries"])},
        "mistakes": {"files": mistake_written, "entries": len(outcome["mistake_entries"])},
        "report": {"path": str(report_path), "written": changed, "duplicate": not changed},
        "written": bool(cost_written or mistake_written or changed),
    }


# --------------------------------------------------------------------- default


def default_as_of(apex_root, today=None):
    """Latest real data date on disk <= today (no wall clock unless nothing exists)."""
    apex_root = Path(apex_root)
    today = str(today or _date.today().isoformat())[:10]
    candidates = []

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

    routing_dir = apex_root / ROUTING_DIR
    if routing_dir.exists():
        for path in routing_dir.glob("*/*.json"):
            doc = _read_json(path)
            if isinstance(doc, dict):
                day = _date_of(doc.get("evaluated_at") or doc.get("as_of"))
                if day and day <= today:
                    candidates.append(day)

    recon_dir = apex_root / RECON_DIR
    if recon_dir.exists():
        for path in recon_dir.glob("*.json"):
            doc = _read_json(path)
            if isinstance(doc, dict):
                day = _date_of(doc.get("as_of")) or _date_of(path.stem)
                if day and day <= today:
                    candidates.append(day)

    audit_dir = apex_root / AUDIT_DIR
    if audit_dir.exists():
        for path in audit_dir.glob("*.jsonl"):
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
                if isinstance(row, dict):
                    day = _date_of(row.get("ts"))
                    if day and day <= today:
                        candidates.append(day)

    return max(candidates) if candidates else today
