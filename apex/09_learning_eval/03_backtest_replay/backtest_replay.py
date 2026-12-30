"""Backtest replay — deterministic point-in-time replay of a strategy on daily bars.

Contract: apex/09_learning_eval/03_backtest_replay/CONTEXT.md

Ek experiment ko dobara bilkul waisa hi chalane ke liye:

    data         daily bars ka as-of slice (rows_from_bars, date <= as_of)
    protocol     07.02 ke purged walk-forward folds + online signal_at (rows[:i+1])
    cost         07.06 cost model ka per-side round-trip bps — missing → unavailable
    simulation   single position: entry signal bar ke close par, exit close[i+h] par
    audit        look-ahead checks (online signal, outcome in window, cost as-of,
                 koi future bar/vintage nahi)
    digest       replay_id = sha256(engine + strategy + data hash + cost + config + as_of)

Aaj (2026-12-29) 07.04 strategy library khali hai (0 specs): library replay ka jawab
`no_strategies` hai aur koi replay record nahi banta. Hypothesis-level replay (07.01 +
07.02 binding) chalti hai aur 07.02 ke validation numbers se parity check karti hai.
Layer 09 ka koi gate authority nahi — replay koi verdict nahi likhta, sirf dohrayata hai.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path

from records import BACKTEST_EVENT, BACKTEST_REPLAY, stamp, validate
from research_protocol import ValidationSpec, signal_directions, walk_forward_folds
from trend_momentum import LONG, SHORT, TrendSpec, rows_from_bars, signal_at

ENGINE = "09.03.backtest_replay/v1"

REPLAY_SCHEMA = BACKTEST_REPLAY
EVENT_SCHEMA = BACKTEST_EVENT

BARS_FILES = {
    "EURUSD": "tests/fixtures/mt5_eurusd_d1_long.json",
    "XAUUSD": "tests/fixtures/mt5_xauusd_d1.json",
}
COST_DIR = "07_strategy/06_cost_model/cost"
LIBRARY_DIR = "07_strategy/04_strategy_library/library"
HYPOTHESIS_DIR = "07_strategy/01_hypothesis_registry/registry"
VALIDATION_DIR = "07_strategy/02_research_protocol/validation"
VINTAGE_DIR = "01_integrity/05_point_in_time/vintages"
REPLAY_DIR = "09_learning_eval/03_backtest_replay/replays"

RULES = ("momentum_persistence", "trend_continuation", "reversal")

DIRECTIONS = {
    "long": "long",
    "long_only": "long",
    "up": "long",
    "short": "short",
    "short_only": "short",
    "down": "short",
    "both": "both",
    "two_sided": "both",
    "two-sided": "both",
    "long_short": "both",
    "long-short": "both",
}

EVENT_TYPES = (
    "signal",
    "entry",
    "cost",
    "exit",
    "stop",
    "drawdown_limit",
    "check",
)

LIMITS = {
    "daily_bars_only": "sirf daily bars (EURUSD/XAUUSD fixtures); intraday, tick aur order-book replay possible nahi",
    "fill_model": "entry signal bar ke close par, exit close[i+horizon] par — slippage/latency bar-level (07.06 cost model)",
    "single_position": "ek waqt mein ek position; position khuli ho to naya signal skip (event: signal, taken=false)",
    "cost_source": "07.06 cost model ka per-side round-trip bps (spread + slippage + commission + carry) — missing → unavailable, zero cost nahi",
    "margin_liquidation": "margin rate / stop-out config maujood nahi — liquidation simulation unavailable, claim nahi",
    "no_gate_authority": "Layer 09 replay koi strategy validate nahi karta, library/validation verdict nahi likhta; 07.02 verdict overwrite nahi hota",
    "drawdown_limit": "optional; realized cumulative net bps ka peak-to-trough limit par loop ruk jata hai (event: drawdown_limit)",
    "parity": "hypothesis replay 07.02 ke overlapping-signal protocol numbers se compare hota hai — matches True tab hi jab n aur mean net 4 dp par barabar hon",
}


@dataclass(frozen=True)
class ReplaySpec:
    horizons: dict = field(default_factory=lambda: {"1w": 5, "1m": 21, "3m": 63})
    train_bars: int = 300
    n_folds: int = 5
    min_bars: int = 320
    max_cost_age_days: int = 7
    drawdown_limit_bps: float = None

    def to_dict(self):
        return {
            "engine": ENGINE,
            "position_policy": "single_position",
            "entry": "signal_bar_close",
            "exit": "close[i+horizon]",
            "fill": "bar_close",
            "train_bars": self.train_bars,
            "n_folds": self.n_folds,
            "min_bars": self.min_bars,
            "max_cost_age_days": self.max_cost_age_days,
            "drawdown_limit_bps": self.drawdown_limit_bps,
            "horizons": dict(self.horizons),
        }


@dataclass(frozen=True)
class ReplayStrategy:
    strategy_id: str
    source: str
    hypothesis_id: str = ""
    instrument: str = ""
    horizon: str = ""
    horizon_days: int = 0
    rule: str = ""
    direction: str = "both"
    library_state: str = ""

    def to_dict(self):
        return {
            "strategy_id": self.strategy_id,
            "source": self.source,
            "hypothesis_id": self.hypothesis_id,
            "instrument": self.instrument,
            "horizon": self.horizon,
            "horizon_days": self.horizon_days,
            "rule": self.rule,
            "direction": self.direction,
            "library_state": self.library_state,
        }


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _rel(apex_root, path):
    return str(Path(path).relative_to(apex_root)).replace("\\", "/")


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def normalise_direction(value):
    if value is None:
        return None
    return DIRECTIONS.get(str(value).strip().lower())


def allowed_sides(direction):
    if direction == "long":
        return (LONG,)
    if direction == "short":
        return (SHORT,)
    return (LONG, SHORT)


def _resolve_horizon(horizon, horizon_days, spec):
    horizons = {str(name).lower(): (name, int(days)) for name, days in spec.horizons.items()}
    if isinstance(horizon, str) and horizon.strip().lower() in horizons:
        name, days = horizons[horizon.strip().lower()]
        return name, int(horizon_days or days)
    if isinstance(horizon_days, (int, float)) and horizon_days > 0:
        days = int(horizon_days)
        for name, known in spec.horizons.items():
            if int(known) == days:
                return name, days
        return f"{days}d", days
    return None, None


def strategy_from_record(record, source, spec=None):
    """Library spec ya hypothesis record -> ReplayStrategy, ya (None, reason)."""
    spec = spec or ReplaySpec()
    if not isinstance(record, dict):
        return None, "strategy record dict nahi hai"
    instrument = record.get("instrument") or record.get("pair")
    if instrument not in BARS_FILES:
        return None, f"instrument {instrument!r} ke liye daily bars nahi"
    horizon, horizon_days = _resolve_horizon(record.get("horizon"), record.get("horizon_days"), spec)
    if horizon is None:
        return None, f"horizon {record.get('horizon')!r} samajh nahi aaya"
    entry_rule = record.get("entry_rule") if isinstance(record.get("entry_rule"), dict) else {}
    mechanism = record.get("mechanism")
    mechanism_key = mechanism.get("key") if isinstance(mechanism, dict) else mechanism
    executable = record.get("executable") if isinstance(record.get("executable"), dict) else {}
    rule = (
        record.get("rule")
        or entry_rule.get("signal_rule")
        or record.get("signal")
        or executable.get("rule")
        or mechanism_key
    )
    if rule not in RULES:
        return None, f"rule {rule!r} daily-bar executable rule nahi (supported: {', '.join(RULES)})"
    raw_direction = (
        record.get("direction_rule")
        or record.get("direction")
        or record.get("side")
        or executable.get("direction")
        or "both"
    )
    direction = normalise_direction(raw_direction)
    if direction is None:
        return None, f"direction {raw_direction!r} samajh nahi aaya"
    if source == "hypothesis":
        strategy_id = f"hypothesis:{record.get('id') or record.get('hypothesis_id') or 'unknown'}"
    else:
        strategy_id = str(record.get("id") or record.get("strategy_id") or "unnamed")
    hypothesis_ids = record.get("hypothesis_ids")
    if isinstance(hypothesis_ids, list) and hypothesis_ids:
        hypothesis_id = str(hypothesis_ids[0])
    else:
        hypothesis_id = str(record.get("hypothesis_id") or record.get("id") or "")
    return (
        ReplayStrategy(
            strategy_id=strategy_id,
            source=source,
            hypothesis_id=hypothesis_id,
            instrument=instrument,
            horizon=horizon,
            horizon_days=horizon_days,
            rule=rule,
            direction=direction,
            library_state=str(record.get("state") or ""),
        ),
        None,
    )


def load_bars(apex_root, instrument):
    """Daily bars fixture -> (bars, meta). File hi na ho to (None, reason)."""
    rel = BARS_FILES.get(instrument)
    if not rel:
        return None, {"available": False, "reason": f"{instrument} ke liye bars fixture registered nahi"}
    path = Path(apex_root) / rel
    if not path.exists():
        return None, {"available": False, "reason": f"bars file maujood nahi: {rel}"}
    raw = path.read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    bars = doc.get("bars") if isinstance(doc, dict) else doc
    if not isinstance(bars, list) or not bars:
        return None, {"available": False, "reason": f"bars file khali ya ghalat shape: {rel}"}
    return bars, {
        "available": True,
        "path": rel,
        "sha256": sha256_hex(raw),
        "bar_count": len(bars),
    }


def load_cost(apex_root, instrument, horizon, as_of, spec=None):
    """07.06 cost model record (<= as_of) -> cost_assumption block."""
    spec = spec or ReplaySpec()
    folder = Path(apex_root) / COST_DIR / instrument
    base = {"source": "07_strategy/06_cost_model", "instrument": instrument, "horizon": horizon, "as_of": as_of}
    if not folder.exists():
        return {"available": False, **base, "reason": f"cost model folder maujood nahi: {COST_DIR}/{instrument}"}
    candidates = sorted(path for path in folder.glob("*.json") if path.stem <= as_of)
    if not candidates:
        return {"available": False, **base, "reason": f"{instrument} ka cost record {as_of} tak maujood nahi"}
    path = candidates[-1]
    record_date = path.stem
    record = _read_json(path)
    if not isinstance(record, dict):
        return {"available": False, **base, "reason": f"cost record padha nahi ja saka: {path.name}"}
    if record.get("available") is False:
        return {
            "available": False,
            **base,
            "record": _rel(apex_root, path),
            "record_date": record_date,
            "reason": record.get("reason") or "cost model unavailable",
        }
    try:
        age_days = (_date.fromisoformat(as_of) - _date.fromisoformat(record_date)).days
    except ValueError:
        return {"available": False, **base, "record": _rel(apex_root, path), "reason": "as_of date ghalat"}
    if age_days > spec.max_cost_age_days:
        return {
            "available": False,
            **base,
            "record": _rel(apex_root, path),
            "record_date": record_date,
            "age_days": age_days,
            "reason": f"cost record {age_days} din purana hai (max {spec.max_cost_age_days}) — stale",
        }
    cell = (record.get("horizons") or {}).get(horizon)
    sides = (cell or {}).get("sides") if isinstance(cell, dict) else None
    if not isinstance(sides, dict):
        return {
            "available": False,
            **base,
            "record": _rel(apex_root, path),
            "record_date": record_date,
            "reason": f"cost model mein horizon '{horizon}' nahi",
        }
    sides_bps = {}
    breakdown = {}
    for side in ("long", "short"):
        cell_side = sides.get(side)
        if not isinstance(cell_side, dict):
            continue
        value = cell_side.get("round_trip_bps")
        if not isinstance(value, (int, float)) or value < 0:
            continue
        sides_bps[side] = round(float(value), 4)
        breakdown[side] = {
            "spread_bps": cell_side.get("spread_bps"),
            "slippage_bps": cell_side.get("slippage_bps"),
            "commission_bps": cell_side.get("commission_bps"),
            "carry_bps": cell_side.get("carry_bps"),
            "min_edge_bps": cell_side.get("min_edge_bps"),
        }
    if not sides_bps:
        return {
            "available": False,
            **base,
            "record": _rel(apex_root, path),
            "record_date": record_date,
            "reason": f"cost model mein {horizon} ke sides ka round_trip_bps nahi",
        }
    data_through = record.get("data_through")
    if data_through and str(data_through)[:10] > as_of:
        return {
            "available": False,
            **base,
            "record": _rel(apex_root, path),
            "record_date": record_date,
            "reason": f"cost record ka data_through {data_through} as_of {as_of} se aage hai",
        }
    return {
        "available": True,
        **base,
        "record": _rel(apex_root, path),
        "record_date": record_date,
        "age_days": age_days,
        "data_through": data_through,
        "sides_bps": sides_bps,
        "breakdown": breakdown,
        "estimated": bool(record.get("estimated")),
        "thin_evidence": bool(record.get("thin_evidence")),
        "rule": "net return cost ke baad — per-side round_trip_bps (spread + slippage + commission + carry)",
    }


def _cost_fingerprint(cost_block):
    if not cost_block or not cost_block.get("available"):
        return None
    return {
        "record_date": cost_block.get("record_date"),
        "horizon": cost_block.get("horizon"),
        "sides_bps": cost_block.get("sides_bps"),
    }


def replay_identity(strategy, as_of, snapshot, cost_block, config, simulated, assumption):
    payload = {
        "engine": ENGINE,
        "strategy": strategy.to_dict(),
        "as_of": as_of,
        "data": (
            {
                "slice_sha256": snapshot.get("slice_sha256") or snapshot.get("sha256"),
                "rows": snapshot.get("rows"),
                "first_date": snapshot.get("first_date"),
                "last_date": snapshot.get("last_date"),
            }
            if isinstance(snapshot, dict) and (snapshot.get("slice_sha256") or snapshot.get("sha256"))
            else None
        ),
        "cost": _cost_fingerprint(cost_block),
        "config": config,
        "simulated": bool(simulated),
        "assumption": assumption or "",
    }
    digest = sha256_hex(canonical_json(payload))
    return digest[:16], digest


def simulate(rows, directions, folds, horizon, side_bps, direction, drawdown_limit_bps=None):
    """Single-position replay: entry at signal bar close, exit at close[i+h]."""
    allowed = allowed_sides(direction)
    trades = []
    events = []
    seq = 0
    next_free = 0
    realized = 0.0
    peak = 0.0
    stopped = False

    def emit(ts, kind, payload):
        nonlocal seq
        seq += 1
        events.append({"seq": seq, "ts": ts, "type": kind, "payload": payload})

    for fold in folds:
        if stopped:
            break
        for index in range(fold["signal_start_index"], fold["signal_end_index"] + 1):
            signal = directions[index]
            if signal not in (LONG, SHORT) or signal not in allowed:
                continue
            if index < next_free:
                emit(
                    rows[index]["date"],
                    "signal",
                    {
                        "index": index,
                        "fold": fold["fold"],
                        "direction": signal,
                        "taken": False,
                        "reason": "in_position",
                    },
                )
                continue
            cost_bps = side_bps.get(signal)
            if cost_bps is None:
                emit(
                    rows[index]["date"],
                    "signal",
                    {
                        "index": index,
                        "fold": fold["fold"],
                        "direction": signal,
                        "taken": False,
                        "reason": "missing_cost",
                    },
                )
                continue
            exit_index = index + horizon
            entry_price = float(rows[index]["close"])
            exit_price = float(rows[exit_index]["close"])
            if entry_price <= 0 or exit_price <= 0:
                continue
            sign = 1.0 if signal == LONG else -1.0
            gross_bps = sign * (exit_price / entry_price - 1.0) * 10000.0
            net_bps = gross_bps - cost_bps
            trade = {
                "trade": len(trades) + 1,
                "fold": fold["fold"],
                "side": signal,
                "entry_index": index,
                "entry_date": rows[index]["date"],
                "entry_price": round(entry_price, 6),
                "exit_index": exit_index,
                "exit_date": rows[exit_index]["date"],
                "exit_price": round(exit_price, 6),
                "cost_bps": round(cost_bps, 4),
                "gross_bps": round(gross_bps, 4),
                "net_bps": round(net_bps, 4),
                "hit": net_bps > 0,
            }
            trades.append(trade)
            emit(
                rows[index]["date"],
                "signal",
                {
                    "index": index,
                    "fold": fold["fold"],
                    "direction": signal,
                    "taken": True,
                    "trade": trade["trade"],
                },
            )
            emit(
                rows[index]["date"],
                "entry",
                {
                    "trade": trade["trade"],
                    "index": index,
                    "side": signal,
                    "price": trade["entry_price"],
                    "bars": horizon,
                },
            )
            emit(
                rows[index]["date"],
                "cost",
                {
                    "trade": trade["trade"],
                    "side": signal,
                    "bps": trade["cost_bps"],
                    "source": "07.06_cost_model",
                },
            )
            emit(
                rows[exit_index]["date"],
                "exit",
                {
                    "trade": trade["trade"],
                    "index": exit_index,
                    "price": trade["exit_price"],
                    "gross_bps": trade["gross_bps"],
                    "net_bps": trade["net_bps"],
                    "reason": "horizon",
                    "hit": trade["hit"],
                },
            )
            next_free = exit_index + 1
            realized += net_bps
            peak = max(peak, realized)
            drawdown = peak - realized
            if drawdown_limit_bps is not None and drawdown >= drawdown_limit_bps:
                emit(
                    rows[exit_index]["date"],
                    "drawdown_limit",
                    {
                        "index": exit_index,
                        "drawdown_bps": round(drawdown, 4),
                        "limit_bps": float(drawdown_limit_bps),
                        "cumulative_bps": round(realized, 4),
                    },
                )
                stopped = True
                break

    return {
        "trades": trades,
        "events": events,
        "stopped": stopped,
        "final_bps": round(realized, 4),
    }


def equity_curve(rows, trades):
    """Bar-level mark-to-market equity in bps (single position)."""
    if not trades:
        return {
            "basis": "bps",
            "mark": "close",
            "points": 0,
            "series": [],
            "final_bps": 0.0,
            "peak_bps": 0.0,
            "max_drawdown_bps": 0.0,
        }
    first = trades[0]["entry_index"]
    last = trades[-1]["exit_index"]
    by_entry = {trade["entry_index"]: trade for trade in trades}
    series = []
    realized = 0.0
    active = None
    for index in range(first, last + 1):
        if index in by_entry:
            active = by_entry[index]
        if active is not None and index <= active["exit_index"]:
            sign = 1.0 if active["side"] == LONG else -1.0
            mark = (
                realized
                + sign * (rows[index]["close"] / active["entry_price"] - 1.0) * 10000.0
                - active["cost_bps"]
            )
        else:
            mark = realized
        series.append({"date": rows[index]["date"], "equity_bps": round(mark, 4)})
        if active is not None and index == active["exit_index"]:
            realized += active["net_bps"]
            active = None
    running_peak = 0.0
    worst = 0.0
    for point in series:
        running_peak = max(running_peak, point["equity_bps"])
        worst = max(worst, running_peak - point["equity_bps"])
    return {
        "basis": "bps",
        "mark": "close",
        "points": len(series),
        "series": series,
        "final_bps": round(realized, 4),
        "peak_bps": round(running_peak, 4),
        "max_drawdown_bps": round(worst, 4),
    }


def _by_side(trades):
    out = {}
    for trade in trades:
        out.setdefault(trade["side"], []).append(trade)
    return out


def trade_metrics(trades, horizon_days):
    n = len(trades)
    if n == 0:
        return {
            "n_trades": 0,
            "hit_rate": 0.0,
            "net_edge_bps": 0.0,
            "gross_edge_bps": 0.0,
            "mean_cost_bps": 0.0,
            "total_net_bps": 0.0,
            "sharpe_per_trade": 0.0,
            "sharpe_annualised": 0.0,
            "max_drawdown_bps": 0.0,
        }
    nets = [trade["net_bps"] for trade in trades]
    grosses = [trade["gross_bps"] for trade in trades]
    costs = [trade["cost_bps"] for trade in trades]
    mean_net = statistics.fmean(nets)
    mean_gross = statistics.fmean(grosses)
    mean_cost = statistics.fmean(costs)
    hit_rate = sum(1 for value in nets if value > 0) / n
    stdev = statistics.stdev(nets) if n >= 2 else 0.0
    sharpe = mean_net / stdev if stdev > 0 else 0.0
    return {
        "n_trades": n,
        "hit_rate": round(hit_rate, 3),
        "net_edge_bps": round(mean_net, 4),
        "gross_edge_bps": round(mean_gross, 4),
        "mean_cost_bps": round(mean_cost, 4),
        "total_net_bps": round(sum(nets), 4),
        "sharpe_per_trade": round(sharpe, 4),
        "sharpe_annualised": round(sharpe * math.sqrt(252.0 / horizon_days), 4),
        "max_drawdown_bps": 0.0,
    }


def fills_summary(trades):
    n = len(trades)
    if n == 0:
        return {
            "count": 0,
            "round_trips": 0,
            "avg_cost_bps": 0.0,
            "by_side": {},
            "fill_model": "entry signal bar close par; exit close[i+horizon] par",
        }
    by_side = {
        side: {
            "n": len(items),
            "avg_cost_bps": round(statistics.fmean(trade["cost_bps"] for trade in items), 4),
        }
        for side, items in _by_side(trades).items()
    }
    return {
        "count": 2 * n,
        "round_trips": n,
        "avg_cost_bps": round(statistics.fmean(trade["cost_bps"] for trade in trades), 4),
        "by_side": by_side,
        "fill_model": "entry signal bar close par; exit close[i+horizon] par",
    }


def trades_summary(trades):
    n = len(trades)
    if n == 0:
        return {
            "n_trades": 0,
            "wins": 0,
            "losses": 0,
            "hit_rate": 0.0,
            "avg_win_bps": 0.0,
            "avg_loss_bps": 0.0,
            "best_bps": 0.0,
            "worst_bps": 0.0,
            "first_entry": "",
            "last_exit": "",
            "total_net_bps": 0.0,
            "by_side": {},
        }
    nets = [trade["net_bps"] for trade in trades]
    wins = [value for value in nets if value > 0]
    losses = [value for value in nets if value <= 0]
    return {
        "n_trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "hit_rate": round(len(wins) / n, 3),
        "avg_win_bps": round(statistics.fmean(wins), 4) if wins else 0.0,
        "avg_loss_bps": round(statistics.fmean(losses), 4) if losses else 0.0,
        "best_bps": round(max(nets), 4),
        "worst_bps": round(min(nets), 4),
        "first_entry": trades[0]["entry_date"],
        "last_exit": trades[-1]["exit_date"],
        "total_net_bps": round(sum(nets), 4),
        "by_side": {
            side: {
                "n": len(items),
                "mean_net_bps": round(statistics.fmean(trade["net_bps"] for trade in items), 4),
                "hit_rate": round(sum(1 for trade in items if trade["net_bps"] > 0) / len(items), 3),
            }
            for side, items in _by_side(trades).items()
        },
    }


def baselines_block(trades, rows, folds, horizon, side_bps):
    n = len(trades)
    costs = [trade["cost_bps"] for trade in trades]
    mean_cost = statistics.fmean(costs) if costs else 0.0
    long_cost = side_bps.get(LONG)
    unconditional_nets = []
    if long_cost is not None:
        for fold in folds:
            for index in range(fold["signal_start_index"], fold["signal_end_index"] + 1):
                entry = rows[index]["close"]
                exit_price = rows[index + horizon]["close"]
                if entry <= 0 or exit_price <= 0:
                    continue
                unconditional_nets.append((exit_price / entry - 1.0) * 10000.0 - long_cost)
    m = len(unconditional_nets)
    unconditional = {
        "n": m,
        "side_used": "long",
        "hit_rate_net": round(sum(1 for value in unconditional_nets if value > 0) / m, 3) if m else 0.0,
        "mean_net_bps": round(statistics.fmean(unconditional_nets), 4) if m else 0.0,
    }
    hit_rate = (sum(1 for trade in trades if trade["net_bps"] > 0) / n) if n else 0.0
    net_edge = statistics.fmean([trade["net_bps"] for trade in trades]) if n else 0.0
    return {
        "random_walk": {
            "hit_rate": 0.5,
            "mean_gross_bps": 0.0,
            "mean_net_bps": round(-mean_cost, 4),
            "note": "zero mean, direction 0.5 — net = -mean cost",
        },
        "unconditional": unconditional,
        "edge_hit_vs_random_walk": round(hit_rate - 0.5, 3),
        "edge_bps_vs_random_walk": round(net_edge + mean_cost, 4),
        "edge_bps_vs_unconditional": round(net_edge - unconditional["mean_net_bps"], 4),
    }


def protocol_parity(rows, directions, folds, horizon, side_bps, direction):
    """07.02 ka overlapping-signal protocol dobara — replay ke same folds/cost par."""
    allowed = allowed_sides(direction)
    nets = []
    for fold in folds:
        for index in range(fold["signal_start_index"], fold["signal_end_index"] + 1):
            signal = directions[index]
            if signal not in (LONG, SHORT) or signal not in allowed:
                continue
            cost = side_bps.get(signal)
            if cost is None:
                continue
            entry = rows[index]["close"]
            exit_price = rows[index + horizon]["close"]
            if entry <= 0 or exit_price <= 0:
                continue
            sign = 1.0 if signal == LONG else -1.0
            raw_pct = (exit_price / entry - 1.0) * 100.0
            nets.append(sign * raw_pct - cost / 100.0)
    n = len(nets)
    return {
        "n": n,
        "mean_net_pct": round(statistics.fmean(nets), 4) if n else 0.0,
        "hit_rate_net": round(sum(1 for value in nets if value > 0) / n, 3) if n else 0.0,
    }


def load_validation(apex_root, hypothesis_id, as_of):
    folder = Path(apex_root) / VALIDATION_DIR / hypothesis_id
    if not hypothesis_id or not folder.exists():
        return None, None
    candidates = sorted(path for path in folder.glob("*.json") if path.stem <= as_of)
    if not candidates:
        return None, None
    path = candidates[-1]
    record = _read_json(path)
    if not isinstance(record, dict):
        return None, None
    return record, _rel(apex_root, path)


def parity_block(apex_root, strategy, rows, directions, folds, side_bps, as_of):
    protocol = protocol_parity(rows, directions, folds, strategy.horizon_days, side_bps, strategy.direction)
    record, rel = load_validation(apex_root, strategy.hypothesis_id, as_of)
    if record is None:
        return {
            "available": False,
            "reason": f"{strategy.hypothesis_id or 'hypothesis'} ka validation record {as_of} tak nahi",
            "protocol": protocol,
        }
    metrics = record.get("metrics") if isinstance(record.get("metrics"), dict) else {}
    published = {
        "n": metrics.get("n"),
        "mean_net_pct": metrics.get("mean_net_pct"),
        "hit_rate_net": metrics.get("hit_rate_net"),
    }
    matches = (
        published["n"] == protocol["n"]
        and published["mean_net_pct"] is not None
        and abs(float(published["mean_net_pct"]) - protocol["mean_net_pct"]) <= 0.0005
        and published["hit_rate_net"] is not None
        and abs(float(published["hit_rate_net"]) - protocol["hit_rate_net"]) <= 0.0005
    )
    return {
        "available": True,
        "record": rel,
        "verdict": record.get("verdict"),
        "protocol": protocol,
        "validation": published,
        "matches": bool(matches),
    }


def load_vintage(apex_root, instrument):
    path = Path(apex_root) / VINTAGE_DIR / f"mt5.{instrument}.json"
    if not path.exists():
        return {"available": False, "path": "", "reason": "vintage maujood nahi"}
    record = _read_json(path)
    if not isinstance(record, dict):
        return {"available": False, "path": _rel(apex_root, path), "unreadable": True}
    points = record.get("points") if isinstance(record.get("points"), list) else []
    known = [str(point.get("known_at")) for point in points if isinstance(point, dict) and point.get("known_at")]
    return {
        "available": True,
        "path": _rel(apex_root, path),
        "points": len(points),
        "max_known_at": max(known) if known else "",
    }


def audit_checks(rows, trades, folds, horizon, rule, trend_spec, cost_block, as_of, vintage):
    """Look-ahead audit — chaar checks; ek bhi fail → ok False."""
    fold_map = {fold["fold"]: fold for fold in folds}
    online_bad = []
    for trade in trades:
        index = trade["entry_index"]
        prefix = rows[: index + 1]
        recomputed = signal_at(prefix, index, trend_spec)[rule]["direction"]
        if recomputed != trade["side"]:
            online_bad.append(trade["trade"])
    window_bad = []
    for trade in trades:
        fold = fold_map.get(trade["fold"])
        if fold is None:
            window_bad.append(trade["trade"])
            continue
        if trade["exit_index"] != trade["entry_index"] + horizon:
            window_bad.append(trade["trade"])
        elif not (
            fold["test_start_index"] <= trade["entry_index"]
            and trade["exit_index"] <= fold["test_end_index"]
        ):
            window_bad.append(trade["trade"])
    record_date = cost_block.get("record_date") if isinstance(cost_block, dict) else None
    cost_ok = bool(
        isinstance(cost_block, dict)
        and cost_block.get("available")
        and record_date
        and record_date <= as_of
    )
    last_bar = rows[-1]["date"] if rows else ""
    vintage_ok = True
    if vintage and vintage.get("available") and vintage.get("max_known_at"):
        vintage_ok = vintage["max_known_at"][:10] <= as_of
    if vintage and vintage.get("unreadable"):
        vintage_ok = False
    no_future_ok = bool(rows) and last_bar <= as_of and vintage_ok
    checks = {
        "online_signal": {
            "ok": not online_bad,
            "checked": len(trades),
            "bad_trades": online_bad[:5],
            "basis": "signal_at(rows[:i+1], i) har trade ke entry par dobara",
        },
        "outcome_in_window": {
            "ok": not window_bad,
            "checked": len(trades),
            "bad_trades": window_bad[:5],
            "basis": "exit_index == entry_index + horizon aur exit fold ke test window ke andar",
        },
        "cost_point_in_time": {
            "ok": cost_ok,
            "record_date": record_date,
            "as_of": as_of,
            "basis": "cost record date <= as_of",
        },
        "no_future_data": {
            "ok": no_future_ok,
            "last_bar": last_bar,
            "as_of": as_of,
            "vintage_ok": vintage_ok,
            "basis": "sab bars as_of ke andar; vintage maujood ho to known_at <= as_of",
        },
    }
    failed = [name for name, item in checks.items() if not item["ok"]]
    return {"ok": not failed, "failed": failed, **checks}


def record_reason(status, reason):
    if status == "completed":
        return reason
    return reason or status


def _outcome(status, reason, strategy=None, record=None, events=None):
    return {
        "status": status,
        "reason": reason,
        "strategy_id": strategy.strategy_id if strategy else None,
        "instrument": strategy.instrument if strategy else None,
        "record": record,
        "events": events or [],
    }


def _unavailable_record(strategy, as_of, spec, snapshot, reason, simulated, assumption, config=None):
    config = config or spec.to_dict()
    replay_id, digest = replay_identity(strategy, as_of, snapshot, None, config, simulated, assumption)
    record = {
        "replay_id": replay_id,
        "digest": digest,
        "strategy_id": strategy.strategy_id,
        "source": strategy.source,
        "hypothesis_id": strategy.hypothesis_id,
        "instrument": strategy.instrument,
        "horizon": strategy.horizon,
        "horizon_days": strategy.horizon_days,
        "rule": strategy.rule,
        "direction": strategy.direction,
        "as_of": as_of,
        "status": "unavailable",
        "reason": reason,
        "simulated": bool(simulated),
        "assumption": assumption,
        "reproducible": True,
        "data_snapshot": snapshot if snapshot else {"available": False, "reason": reason},
        "config": config,
        "cost_assumption": {"available": False, "reason": reason},
        "fills": {"available": False, "reason": reason},
        "trades_summary": {"available": False, "reason": reason},
        "trades": [],
        "equity_curve": {"available": False, "reason": reason},
        "metrics": {"available": False, "reason": reason},
        "baselines": {"available": False, "reason": reason},
        "parity": {"available": False, "reason": reason},
        "checks": {"ok": False, "failed": [reason], "reason": reason},
        "events_path": f"{REPLAY_DIR}/{replay_id}/events.jsonl",
        "limits": dict(LIMITS),
    }
    return record


def run_replay(
    apex_root,
    strategy,
    as_of,
    spec=None,
    bars=None,
    bar_meta=None,
    simulated=False,
    assumption=None,
):
    """Ek strategy ka replay — record + events ya status outcome (kuch likhta nahi)."""
    spec = spec or ReplaySpec()
    apex_root = Path(apex_root)
    as_of = str(as_of)[:10]
    trend_spec = TrendSpec(horizons=dict(spec.horizons))
    config = spec.to_dict()

    if bars is None:
        bars, bar_meta = load_bars(apex_root, strategy.instrument)
        if bars is None:
            return _outcome("no_bars", (bar_meta or {}).get("reason", "bars nahi"), strategy)
    else:
        bar_meta = bar_meta or {
            "available": True,
            "path": "scenario",
            "sha256": sha256_hex(canonical_json(bars)),
            "bar_count": len(bars),
        }

    rows = rows_from_bars(bars, as_of)
    if not rows:
        return _outcome("no_bars", f"{as_of} tak koi bar nahi", strategy)

    snapshot = {
        "path": bar_meta.get("path", ""),
        "sha256": bar_meta.get("sha256", ""),
        "slice_sha256": sha256_hex(canonical_json(rows)),
        "file_bars": bar_meta.get("bar_count", len(bars)),
        "rows": len(rows),
        "first_date": rows[0]["date"],
        "last_date": rows[-1]["date"],
        "data_through": rows[-1]["date"],
        "as_of": as_of,
    }

    v_spec = ValidationSpec(
        horizons=dict(spec.horizons),
        train_bars=spec.train_bars,
        n_folds=spec.n_folds,
        min_bars=spec.min_bars,
    )
    folds = walk_forward_folds(len(rows), strategy.horizon_days, v_spec)
    if not folds:
        return _outcome(
            "insufficient_history",
            f"{len(rows)} bars — walk-forward folds ke liye kam se kam {spec.train_bars + strategy.horizon_days + 1} chahiye",
            strategy,
        )

    config["folds"] = folds

    cost_block = load_cost(apex_root, strategy.instrument, strategy.horizon, as_of, spec)
    if not cost_block.get("available"):
        reason = cost_block.get("reason") or "cost model unavailable"
        record = _unavailable_record(strategy, as_of, spec, snapshot, reason, simulated, assumption, config)
        return _outcome("unavailable", reason, strategy, record=record, events=[])

    side_bps = {side: float(value) for side, value in cost_block["sides_bps"].items()}
    directions = signal_directions(rows, strategy.rule, trend_spec)

    simulation = simulate(
        rows,
        directions,
        folds,
        strategy.horizon_days,
        side_bps,
        strategy.direction,
        drawdown_limit_bps=spec.drawdown_limit_bps,
    )
    trades = simulation["trades"]
    events = simulation["events"]
    equity = equity_curve(rows, trades)
    metrics = trade_metrics(trades, strategy.horizon_days)
    metrics["max_drawdown_bps"] = equity["max_drawdown_bps"]
    baselines = baselines_block(trades, rows, folds, strategy.horizon_days, side_bps)
    parity = parity_block(apex_root, strategy, rows, directions, folds, side_bps, as_of)

    vintage = load_vintage(apex_root, strategy.instrument)
    checks = audit_checks(
        rows,
        trades,
        folds,
        strategy.horizon_days,
        strategy.rule,
        trend_spec,
        cost_block,
        as_of,
        vintage,
    )

    replay_id, digest = replay_identity(
        strategy, as_of, snapshot, cost_block, config, simulated, assumption
    )

    status = "completed"
    reason = None
    if not checks["ok"]:
        status = "unavailable"
        reason = "look_ahead_check_failed: " + ", ".join(checks["failed"])

    seq = len(events) + 1
    events.append(
        {
            "seq": seq,
            "ts": rows[-1]["date"],
            "type": "check",
            "payload": {"ok": checks["ok"], "failed": checks["failed"], "status": status},
        }
    )

    record = {
        "replay_id": replay_id,
        "digest": digest,
        "strategy_id": strategy.strategy_id,
        "source": strategy.source,
        "hypothesis_id": strategy.hypothesis_id,
        "instrument": strategy.instrument,
        "horizon": strategy.horizon,
        "horizon_days": strategy.horizon_days,
        "rule": strategy.rule,
        "direction": strategy.direction,
        "as_of": as_of,
        "status": status,
        "reason": reason,
        "simulated": bool(simulated),
        "assumption": assumption,
        "reproducible": True,
        "data_snapshot": snapshot,
        "config": config,
        "cost_assumption": cost_block,
        "fills": fills_summary(trades),
        "trades_summary": trades_summary(trades),
        "trades": trades,
        "equity_curve": equity,
        "metrics": metrics,
        "baselines": baselines,
        "parity": parity,
        "checks": checks,
        "drawdown_limit_hit": bool(simulation["stopped"]),
        "events_path": f"{REPLAY_DIR}/{replay_id}/events.jsonl",
        "limits": dict(LIMITS),
    }
    return _outcome(status, reason, strategy, record=record, events=events)


def _events_file_lines(replay_id, events):
    lines = []
    for event in events:
        if event["type"] not in EVENT_TYPES:
            raise ValueError(f"unknown backtest event type {event['type']!r}")
        payload = {"replay_id": replay_id, **event}
        stamped = validate(stamp(payload, EVENT_SCHEMA))
        lines.append(json.dumps(stamped, ensure_ascii=False))
    return lines


def write_replay(apex_root, record, events, out_dir=None):
    """Replay record + event log likho; same record dobara → skip (dedupe)."""
    root = Path(out_dir) if out_dir else Path(apex_root) / REPLAY_DIR
    root.mkdir(parents=True, exist_ok=True)
    replay_id = record["replay_id"]
    stamped = validate(stamp(record, REPLAY_SCHEMA))
    path = root / f"{replay_id}.json"
    events_path = root / replay_id / "events.jsonl"
    existing = _read_json(path) if path.exists() else None
    if existing == stamped and events_path.exists():
        return {
            "replay_id": replay_id,
            "path": str(path),
            "events_path": str(events_path),
            "written": False,
            "duplicate": True,
        }
    path.write_text(json.dumps(stamped, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = _events_file_lines(replay_id, events)
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return {
        "replay_id": replay_id,
        "path": str(path),
        "events_path": str(events_path),
        "written": True,
        "duplicate": False,
        "events": len(lines),
    }


def load_library(apex_root):
    folder = Path(apex_root) / LIBRARY_DIR
    index = _read_json(folder / "index.json") or {}
    specs = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            if path.name == "index.json":
                continue
            record = _read_json(path)
            if isinstance(record, dict) and record.get("id"):
                specs.append(record)
    return index if isinstance(index, dict) else {}, specs


def load_hypotheses(apex_root):
    folder = Path(apex_root) / HYPOTHESIS_DIR
    records = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            if path.name == "index.json":
                continue
            record = _read_json(path)
            if isinstance(record, dict) and record.get("id"):
                records.append(record)
    return records


def write_index(apex_root, out_dir=None, as_of=None, library_state=None, library_specs=None):
    root = Path(out_dir) if out_dir else Path(apex_root) / REPLAY_DIR
    root.mkdir(parents=True, exist_ok=True)
    entries = []
    for path in sorted(root.glob("*.json")):
        if path.name == "index.json":
            continue
        record = _read_json(path)
        if not isinstance(record, dict) or not record.get("replay_id"):
            continue
        metrics = record.get("metrics") if isinstance(record.get("metrics"), dict) else {}
        entries.append(
            {
                "replay_id": record.get("replay_id"),
                "strategy_id": record.get("strategy_id"),
                "hypothesis_id": record.get("hypothesis_id"),
                "instrument": record.get("instrument"),
                "horizon": record.get("horizon"),
                "status": record.get("status"),
                "simulated": bool(record.get("simulated")),
                "n_trades": metrics.get("n_trades"),
                "net_edge_bps": metrics.get("net_edge_bps"),
                "events_path": record.get("events_path"),
            }
        )
    by_status = {}
    for entry in entries:
        by_status[entry["status"]] = by_status.get(entry["status"], 0) + 1
    index = {
        "as_of": as_of,
        "generated_by": ENGINE,
        "total": len(entries),
        "by_status": by_status,
        "library_state": library_state,
        "library_specs": library_specs,
        "replays": entries,
        "limits": dict(LIMITS),
    }
    target = root / "index.json"
    target.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    return index


def replay_strategy(apex_root, strategy, as_of, spec=None, write=True, out_dir=None):
    outcome = run_replay(apex_root, strategy, as_of, spec=spec)
    record = outcome.get("record")
    written = None
    if write and record is not None:
        written = write_replay(apex_root, record, outcome.get("events", []), out_dir=out_dir)
    outcome["write"] = written
    return outcome


def replay_library(apex_root, as_of, spec=None, write=True, out_dir=None):
    spec = spec or ReplaySpec()
    index, specs = load_library(apex_root)
    library_state = index.get("library_state") or ("empty" if not specs else "specs")
    if not specs:
        if write:
            write_index(apex_root, out_dir, as_of, library_state=library_state, library_specs=0)
        return {
            "status": "no_strategies",
            "reason": "07.04 strategy library khali hai — 0 specs, koi replay record nahi",
            "as_of": as_of,
            "outcomes": [],
            "written": 0,
            "duplicates": 0,
        }
    outcomes = []
    written = 0
    duplicates = 0
    for record in specs:
        strategy, why = strategy_from_record(record, "strategy_library", spec)
        if strategy is None:
            outcomes.append(_outcome("unavailable", why))
            continue
        outcome = replay_strategy(apex_root, strategy, as_of, spec=spec, write=write, out_dir=out_dir)
        outcomes.append(outcome)
        meta = outcome.get("write") or {}
        if meta.get("written"):
            written += 1
        if meta.get("duplicate"):
            duplicates += 1
    if write:
        write_index(apex_root, out_dir, as_of, library_state=library_state, library_specs=len(specs))
    return {
        "status": "completed",
        "reason": None,
        "as_of": as_of,
        "outcomes": outcomes,
        "written": written,
        "duplicates": duplicates,
    }


def replay_hypothesis(apex_root, hypothesis_id, as_of, spec=None, write=True, out_dir=None):
    spec = spec or ReplaySpec()
    apex_root = Path(apex_root)
    record = _read_json(apex_root / HYPOTHESIS_DIR / f"{hypothesis_id}.json")
    if not isinstance(record, dict):
        return {
            "status": "unavailable",
            "reason": f"hypothesis {hypothesis_id} registry mein nahi",
            "as_of": as_of,
            "outcome": _outcome("unavailable", f"hypothesis {hypothesis_id} registry mein nahi"),
        }
    if record.get("status") == "blocked" or record.get("data_ready") is False:
        reason = f"hypothesis {hypothesis_id} blocked/data_ready false hai — daily-bar replay possible nahi"
        return {
            "status": "unavailable",
            "reason": reason,
            "as_of": as_of,
            "outcome": _outcome("unavailable", reason),
        }
    strategy, why = strategy_from_record(record, "hypothesis", spec)
    if strategy is None:
        return {
            "status": "unavailable",
            "reason": why,
            "as_of": as_of,
            "outcome": _outcome("unavailable", why),
        }
    outcome = replay_strategy(apex_root, strategy, as_of, spec=spec, write=write, out_dir=out_dir)
    if write:
        index, specs = load_library(apex_root)
        write_index(
            apex_root,
            out_dir,
            as_of,
            library_state=index.get("library_state") or ("empty" if not specs else "specs"),
            library_specs=len(specs),
        )
    return {
        "status": outcome["status"],
        "reason": outcome["reason"],
        "as_of": as_of,
        "outcome": outcome,
    }


def replay_hypotheses(apex_root, as_of, spec=None, write=True, out_dir=None, only=None):
    spec = spec or ReplaySpec()
    selected = only
    if selected is None:
        selected = [
            record["id"]
            for record in load_hypotheses(apex_root)
            if record.get("status") != "blocked" and record.get("data_ready") is not False
        ]
    results = []
    for hypothesis_id in selected:
        results.append(
            replay_hypothesis(apex_root, hypothesis_id, as_of, spec=spec, write=write, out_dir=out_dir)
        )
    return results


def default_as_of(apex_root, today=None):
    """Data ka as-of: latest cost record date <= today, warna latest bar date."""
    apex_root = Path(apex_root)
    today = str(today or _date.today().isoformat())[:10]
    cost_dates = []
    for instrument in BARS_FILES:
        folder = apex_root / COST_DIR / instrument
        if folder.exists():
            cost_dates.extend(
                path.stem for path in folder.glob("*.json") if path.stem <= today
            )
    if cost_dates:
        return max(cost_dates)
    bar_dates = []
    for instrument in BARS_FILES:
        bars, _meta = load_bars(apex_root, instrument)
        if bars:
            rows = rows_from_bars(bars)
            if rows:
                bar_dates.append(rows[-1]["date"])
    return max(bar_dates) if bar_dates else today
