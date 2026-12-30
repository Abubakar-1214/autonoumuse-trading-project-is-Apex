"""APEX daily-bar edge harness: data loading, walk-forward folds, metrics, summary.

The harness reads the frozen APEX fixtures and cost model read-only and never
modifies them. A candidate strategy is a Python module exposing

    positions(bars, instrument, horizon) -> list[int]

where `bars` is the list of daily OHLCV dicts for one instrument (oldest first),
`instrument` is "EURUSD" or "XAUUSD", and `horizon` is the holding period in
bars (5, 21 or 63). The returned list must have one integer per bar in
{-1, 0, +1}: the position taken at the close of bar i for the next `horizon`
bars. The signal at index i may only use bars[0..i].
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

APEX_ROOT = Path(os.environ.get("APEX_ROOT", "/mnt/e/Desktop/autnoumuse trading/apex"))
INSTRUMENTS = ("EURUSD", "XAUUSD")
HORIZONS = {"1w": 5, "1m": 21, "3m": 63}
HORIZON_BY_BARS = {v: k for k, v in HORIZONS.items()}
TRAIN_BARS = 300
N_FOLDS = 5
COST_AS_OF = "2026-12-20"
MIN_TRADES_SAMPLE = 30
REGISTERED_HYPOTHESES = 33

PROTOCOL_ID = "apex_daily_edge_walkforward_v1"
COMPLETE_UNITS = len(INSTRUMENTS) * len(HORIZONS) * N_FOLDS
CANARY_HORIZON = "1m"
CANARY_FOLD = N_FOLDS - 1
CANARY_UNITS = len(INSTRUMENTS) * 1

BAR_FILES = {
    "EURUSD": APEX_ROOT / "tests" / "fixtures" / "mt5_eurusd_d1_long.json",
    "XAUUSD": APEX_ROOT / "tests" / "fixtures" / "mt5_xauusd_d1.json",
}
COST_FILES = {
    inst: APEX_ROOT / "07_strategy" / "06_cost_model" / "cost" / inst / (COST_AS_OF + ".json")
    for inst in INSTRUMENTS
}


class HarnessError(Exception):
    pass


def load_bars(instrument):
    path = BAR_FILES[instrument]
    if not path.exists():
        raise HarnessError("bar file missing: %s" % path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw = payload["bars"] if isinstance(payload, dict) else payload
    return [
        {
            "time": str(b["time"]),
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
            "tick_volume": float(b.get("tick_volume", 0.0)),
            "spread": float(b.get("spread", 0.0)),
        }
        for b in raw
    ]


def load_costs(instrument):
    path = COST_FILES[instrument]
    if not path.exists():
        raise HarnessError("cost file missing: %s" % path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for hname in HORIZONS:
        sides = payload["horizons"][hname]["sides"]
        out[hname] = {
            "long": float(sides["long"]["round_trip_bps"]),
            "short": float(sides["short"]["round_trip_bps"]),
        }
    return out


def cost_for(costs, hname, position):
    return costs[hname]["long"] if position > 0 else costs[hname]["short"]


def fold_slices(n, h):
    """Purged walk-forward folds mirroring APEX 07.02: expanding train window,
    five chronological non-overlapping test chunks, each chunk's last h bars
    carry no signal because their outcome has not resolved inside the fold."""
    usable = list(range(TRAIN_BARS, n - 1))
    if len(usable) < N_FOLDS:
        return []
    size = len(usable) // N_FOLDS
    folds = []
    for k in range(N_FOLDS):
        start = k * size
        end = len(usable) if k == N_FOLDS - 1 else start + size
        chunk = usable[start:end]
        last = chunk[-1]
        folds.append([i for i in chunk if i + h <= last])
    return folds


def _mean(values):
    return sum(values) / len(values) if values else None


def _hac_t_p(values, lag):
    n = len(values)
    if n < 4:
        return None, None
    m = sum(values) / n
    e = [v - m for v in values]
    gamma0 = sum(v * v for v in e) / n
    var = gamma0
    for l in range(1, min(lag, n - 1) + 1):
        gl = sum(e[i] * e[i - l] for i in range(l, n)) / n
        var += 2.0 * (1.0 - l / (lag + 1.0)) * gl
    var = max(var / n, 1e-18)
    t = m / math.sqrt(var)
    p = 0.5 * math.erfc(t / math.sqrt(2.0))
    return t, p


def _max_drawdown_bps(values):
    peak = 0.0
    cum = 0.0
    worst = 0.0
    for v in values:
        cum += v
        peak = max(peak, cum)
        worst = min(worst, cum - peak)
    return abs(worst)


def _check_causality(signal_fn, bars, instrument, h_bars, positions, sample_indices):
    """Prefix-invariance check: the signal at i must be identical when only
    bars[0..i] are visible. Returns the list of violated indices."""
    violations = []
    for idx in sample_indices:
        prefix = bars[: idx + 1]
        try:
            prefix_positions = signal_fn(prefix, instrument, h_bars)
        except Exception as exc:  # strategy crashed on a shorter history
            violations.append({"index": idx, "reason": "prefix_error: %s" % exc})
            continue
        if not isinstance(prefix_positions, (list, tuple)) or len(prefix_positions) != len(prefix):
            violations.append({"index": idx, "reason": "prefix_length_mismatch"})
            continue
        try:
            value = int(prefix_positions[-1])
        except Exception:
            violations.append({"index": idx, "reason": "prefix_non_integer"})
            continue
        if value != positions[idx]:
            violations.append({"index": idx, "full": positions[idx], "prefix": value})
    return violations


def _candidate_cells(mode):
    if mode == "canary":
        return [(inst, CANARY_HORIZON) for inst in INSTRUMENTS]
    return [(inst, hname) for inst in INSTRUMENTS for hname in HORIZONS]


def _candidate_folds(mode):
    return [CANARY_FOLD] if mode == "canary" else list(range(N_FOLDS))


def evaluate_candidate(signal_fn, variant_meta=None, mode="complete"):
    """Run the walk-forward evaluator and return the canonical summary dict."""
    started = time.time()
    if mode not in ("canary", "complete"):
        raise HarnessError("unknown mode: %s" % mode)
    variant_meta = variant_meta or {}
    cells = _candidate_cells(mode)
    fold_ids = _candidate_folds(mode)
    units_required = COMPLETE_UNITS
    units_completed = len(cells) * len(fold_ids)
    effort_ratio = round(units_completed / float(units_required), 6)

    bars_by_inst = {inst: load_bars(inst) for inst in INSTRUMENTS}
    costs_by_inst = {inst: load_costs(inst) for inst in INSTRUMENTS}

    all_net = []
    all_gross = []
    all_costs = []
    cell_metrics = {}
    integrity = {"lookahead_violations": 0, "invalid_position_entries": 0,
                 "prefix_checks": 0, "errors": []}

    for inst, hname in cells:
        h_bars = HORIZONS[hname]
        bars = bars_by_inst[inst]
        n = len(bars)
        close = [b["close"] for b in bars]
        try:
            raw_positions = signal_fn(list(bars), inst, h_bars)
        except Exception as exc:
            integrity["errors"].append("strategy_error:%s:%s:%s" % (inst, hname, exc))
            continue
        if not isinstance(raw_positions, (list, tuple)) or len(raw_positions) != n:
            integrity["errors"].append("bad_position_length:%s:%s" % (inst, hname))
            integrity["invalid_position_entries"] += 1
            continue
        positions = []
        for v in raw_positions:
            try:
                pos = int(v)
            except Exception:
                pos = None
            if pos not in (-1, 0, 1) or (isinstance(v, float) and v != pos):
                pos = 0
                integrity["invalid_position_entries"] += 1
            positions.append(pos)

        folds = fold_slices(n, h_bars)
        sample_idx = []
        for k in fold_ids:
            if k >= len(folds):
                continue
            chunk = folds[k]
            if not chunk:
                continue
            step = max(1, len(chunk) // 4)
            sample_idx.extend(chunk[::step][:4])
            sample_idx.append(chunk[-1])
        sample_idx = sorted(set(sample_idx))
        integrity["prefix_checks"] += len(sample_idx)
        violations = _check_causality(signal_fn, bars, inst, h_bars, positions, sample_idx)
        integrity["lookahead_violations"] += len(violations)

        cell_net = []
        cell_gross = []
        cell_cost = []
        for k in fold_ids:
            if k >= len(folds):
                continue
            for i in folds[k]:
                pos = positions[i]
                if pos == 0:
                    continue
                raw_bps = pos * (close[i + h_bars] / close[i] - 1.0) * 10000.0
                c_bps = cost_for(costs_by_inst[inst], hname, pos)
                cell_gross.append(raw_bps)
                cell_cost.append(c_bps)
                cell_net.append(raw_bps - c_bps)

        if cell_net:
            mean_net = _mean(cell_net)
            mean_gross = _mean(cell_gross)
            mean_cost = _mean(cell_cost)
            hit = sum(1 for v in cell_net if v > 0) / len(cell_net)
            sd = (sum((v - mean_net) ** 2 for v in cell_net) / (len(cell_net) - 1)) ** 0.5 if len(cell_net) > 1 else 0.0
            sharpe = mean_net / sd if sd > 0 else 0.0
            sharpe_ann = sharpe * math.sqrt(252.0 / h_bars)
            t_hac, p_hac = _hac_t_p(cell_net, h_bars)
            half = len(cell_net) // 2
            first_half = _mean(cell_net[:half]) if half > 0 else None
            second_half = _mean(cell_net[half:]) if half > 0 else None
            dd = _max_drawdown_bps(cell_net)
        else:
            mean_net = mean_gross = mean_cost = hit = None
            sharpe = sharpe_ann = 0.0
            t_hac = p_hac = None
            first_half = second_half = None
            dd = 0.0
        cell_metrics["%s_%s" % (inst.lower(), hname)] = {
            "n_trades": len(cell_net),
            "net_edge_bps": mean_net,
            "gross_edge_bps": mean_gross,
            "mean_cost_bps": mean_cost,
            "hit_rate_net": hit,
            "sharpe_annualised": sharpe_ann,
            "hac_t": t_hac,
            "raw_p": p_hac,
            "first_half_net_bps": first_half,
            "second_half_net_bps": second_half,
            "max_drawdown_bps": dd,
        }
        all_net.extend(cell_net)
        all_gross.extend(cell_gross)
        all_costs.extend(cell_cost)

    integrity_passed = (
        integrity["lookahead_violations"] == 0
        and integrity["invalid_position_entries"] == 0
        and not integrity["errors"]
    )

    traded_cells = [c for c in cell_metrics.values() if c["n_trades"] > 0]
    traded_names = [k for k, c in cell_metrics.items() if c["n_trades"] > 0]

    p_values = [c["raw_p"] for c in cell_metrics.values() if c["raw_p"] is not None]
    best_p = min(p_values) if p_values else None
    family_corrected_p = min(1.0, best_p * REGISTERED_HYPOTHESES) if best_p is not None else None

    def cell_mean(prefix):
        vals = [c["net_edge_bps"] for name, c in cell_metrics.items() if name.startswith(prefix) and c["net_edge_bps"] is not None]
        return _mean(vals) if vals else None

    oos_net = _mean(all_net) if all_net else None
    oos_gross = _mean(all_gross) if all_gross else None
    oos_cost = _mean(all_costs) if all_costs else None
    oos_hit = (sum(1 for v in all_net if v > 0) / len(all_net)) if all_net else None

    if traded_cells:
        worst_cell = min(c["net_edge_bps"] for c in traded_cells)
    else:
        worst_cell = None
    sharpe_cells = [c["sharpe_annualised"] for c in traded_cells]
    dd_cells = [c["max_drawdown_bps"] for c in traded_cells]
    second_half_positive_cells = sum(
        1 for c in traded_cells
        if c["second_half_net_bps"] is not None and c["second_half_net_bps"] > 0
        and (c["first_half_net_bps"] is not None and c["first_half_net_bps"] > 0)
    )

    beats_random_walk = bool(
        integrity_passed
        and oos_net is not None
        and oos_net > 0.0
        and len(all_net) >= MIN_TRADES_SAMPLE
        and family_corrected_p is not None
        and family_corrected_p <= 0.05
    )

    metrics = {
        "oos_net_edge_bps": oos_net,
        "oos_gross_edge_bps": oos_gross,
        "oos_mean_cost_bps": oos_cost,
        "oos_hit_rate_net": oos_hit,
        "oos_n_trades": len(all_net),
        "worst_cell_net_edge_bps": worst_cell,
        "cells_traded": len(traded_cells),
        "cells_positive_after_cost": sum(1 for c in traded_cells if c["net_edge_bps"] > 0),
        "cells_second_half_positive": second_half_positive_cells,
        "eurusd_net_edge_bps": cell_mean("eurusd_"),
        "xauusd_net_edge_bps": cell_mean("xauusd_"),
        "h5_net_edge_bps": _mean([c["net_edge_bps"] for name, c in cell_metrics.items() if name.endswith("_1w") and c["net_edge_bps"] is not None]) if any(name.endswith("_1w") for name in cell_metrics) else None,
        "h21_net_edge_bps": _mean([c["net_edge_bps"] for name, c in cell_metrics.items() if name.endswith("_1m") and c["net_edge_bps"] is not None]) if any(name.endswith("_1m") for name in cell_metrics) else None,
        "h63_net_edge_bps": _mean([c["net_edge_bps"] for name, c in cell_metrics.items() if name.endswith("_3m") and c["net_edge_bps"] is not None]) if any(name.endswith("_3m") for name in cell_metrics) else None,
        "mean_cell_sharpe_annualised": _mean(sharpe_cells) if sharpe_cells else None,
        "family_corrected_p": family_corrected_p,
        "best_cell_raw_p": best_p,
        "max_cell_drawdown_bps": max(dd_cells) if dd_cells else None,
        "lookahead_violations": integrity["lookahead_violations"],
        "invalid_position_entries": integrity["invalid_position_entries"],
        "sample_ok": bool(len(all_net) >= MIN_TRADES_SAMPLE),
        "beats_random_walk": beats_random_walk,
        "effort_ratio": effort_ratio,
        "coverage_ratio": effort_ratio,
        "evaluation_units_completed": units_completed,
        "evaluation_units_required": units_required,
    }

    complete = mode == "complete" and integrity_passed
    stage = "complete" if mode == "complete" else "canary"
    effective_config = {
        "mode": mode,
        "instruments": list(INSTRUMENTS),
        "horizons": HORIZONS,
        "train_bars": TRAIN_BARS,
        "n_folds": N_FOLDS,
        "cost_as_of": COST_AS_OF,
        "costs": costs_by_inst,
        "min_trades_sample": MIN_TRADES_SAMPLE,
        "registered_hypotheses": REGISTERED_HYPOTHESES,
    }
    config_digest = hashlib.sha256(json.dumps(effective_config, sort_keys=True).encode("utf-8")).hexdigest()

    design_dimensions = variant_meta.get("design_dimensions") or {}
    if not isinstance(design_dimensions, dict):
        design_dimensions = {}

    summary = {
        "schema_version": 1,
        "protocol": PROTOCOL_ID,
        "protocol_version": 1,
        "variant_id": str(variant_meta.get("variant_id") or "unspecified_variant"),
        "variant_name": str(variant_meta.get("variant_name") or variant_meta.get("variant_id") or "unspecified_variant"),
        "variant_summary": str(variant_meta.get("summary") or ""),
        "mode": mode,
        "evidence_stage": stage,
        "eval_stage": stage,
        "tier": stage,
        "result_status": "scored" if integrity_passed else "protocol_failed",
        "frontier_lane": "performance" if mode == "complete" else "canary",
        "scored_complete": complete,
        "complete_eval": complete,
        "protocol_integrity_passed": integrity_passed,
        "protocol_integrity_failed": not integrity_passed,
        "contract_lock_passed": integrity_passed,
        "promotion_eligible": complete,
        "parent_authorized": complete,
        "close_eligible": complete,
        "scored_complete_flag": complete,
        "is_smoke_eval": mode == "canary",
        "partial": mode == "canary",
        "suspect_protocol": not integrity_passed,
        "suspect_leakage": integrity["lookahead_violations"] > 0,
        "effort_ratio": effort_ratio,
        "coverage_ratio": effort_ratio,
        "evaluation_units_completed": units_completed,
        "evaluation_units_required": units_required,
        "metrics": metrics,
        "cell_metrics": cell_metrics,
        "design_dimensions": design_dimensions,
        "changed_modules": variant_meta.get("changed_modules") or ["strategy.py"],
        "method_class": "daily_bar_deterministic_signal",
        "protocol_integrity": integrity,
        "effective_config": effective_config,
        "effective_config_complete": True,
        "effective_config_sha256": config_digest,
        "dataset": {
            "instruments": list(INSTRUMENTS),
            "bar_counts": {inst: len(bars_by_inst[inst]) for inst in INSTRUMENTS},
            "data_through": {inst: bars_by_inst[inst][-1]["time"][:10] for inst in INSTRUMENTS},
            "cost_as_of": COST_AS_OF,
        },
        "execution": {
            "elapsed_seconds": round(time.time() - started, 4),
            "python": sys.version.split()[0],
        },
    }
    return summary


def baseline_random_walk_bps():
    """Expected net edge per trade of a coin-flip strategy after cost."""
    vals = []
    for inst in INSTRUMENTS:
        costs = load_costs(inst)
        for hname in HORIZONS:
            vals.append(0.5 * (costs[hname]["long"] + costs[hname]["short"]))
    return -(_mean(vals))


def format_compact(summary):
    m = summary["metrics"]
    return {
        "variant_id": summary["variant_id"],
        "stage": summary["evidence_stage"],
        "protocol_integrity_passed": summary["protocol_integrity_passed"],
        "oos_net_edge_bps": m["oos_net_edge_bps"],
        "worst_cell_net_edge_bps": m["worst_cell_net_edge_bps"],
        "family_corrected_p": m["family_corrected_p"],
        "oos_n_trades": m["oos_n_trades"],
        "beats_random_walk": m["beats_random_walk"],
    }
