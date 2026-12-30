"""Strategy decay monitor — rolling net edge vs baseline over time (09.05).

Contract: apex/09_learning_eval/05_decay_monitor/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. This module asks one
question: "is a library strategy's edge decaying?" — rolling net edge, hit
rate, calibration error and drawdown across short / mid / long observation
windows, compared with a random-walk baseline and with the previous window.
It only exists where a strategy exists: today the 07.04 library has 0 specs,
so the honest answer is `no_strategies`.

    honest zero       no strategies -> status no_strategies; no monitor, no
                      number invented
    minimum history   a monitor needs at least min_observations usable
                      observations (default 40 = two consecutive short
                      windows); fewer -> insufficient_history, trend claim none
    two windows        decaying requires two consecutive short windows below
                      their baseline OR two consecutive windows above the
                      calibration-error threshold — one bad window is not decay
    point-in-time     every reader slices at as_of (strategy created_as_of,
                      validation file date, calibration file date, trade
                      closed_at, mode state as_of, track record date); future
                      records are ignored, never clamped
    mode split        live trades come from one mode only (08.09 current mode
                      at as_of); paper and live are never mixed
    no action         this module only reports. A decaying monitor carries an
                      advisory pointer for 06_retraining_queue; it never
                      retires, replaces or changes a strategy and writes
                      nothing outside its own folder

Sources, whichever exist for the strategy: live closed trades (08.06), the
validation history of its hypotheses (07.02), or the calibration history of
its instrument + horizon (06.09). Today on disk: 0 library specs, 33 validation
records over one date (2026-12-20), 2 calibration records over one date, 0
closed trades, 0 fills, track record `no_track_record` — so the day report is
`no_strategies` and every source block states what was actually found.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path

from records import DECAY_MONITOR, DECAY_REPORT, stamp, validate

MODES = ("paper", "micro_live", "live")
STATUSES = ("stable", "decaying", "insufficient_history", "no_history", "unavailable")
DAY_STATUSES = ("no_strategies", "decaying", "stable", "insufficient_history", "no_history", "unavailable")
BASIS_ORDER = ("live_trades", "validation", "calibration")
DEFAULT_WINDOWS = (("short", 20), ("mid", 60), ("long", 120))
DEFAULT_MIN_OBSERVATIONS = 40
DEFAULT_CALIBRATION_THRESHOLD = 0.05

LIBRARY_DIR = Path("07_strategy/04_strategy_library/library")
VALIDATION_DIR = Path("07_strategy/02_research_protocol/validation")
CALIBRATION_DIR = Path("06_forecasting/09_calibration/forecast")
TRADES_DIR = Path("08_risk_execution/06_trade_lifecycle/trades")
FILLS_DIR = Path("08_risk_execution/05_fill_tracking/fills")
TRACK_RECORD_DAY_DIR = Path("09_learning_eval/07_track_record/track_record")
DRIFT_ALERT_DIR = Path("09_learning_eval/04_drift_detection/alerts")
MODE_STATE = Path("08_risk_execution/09_mode_gate/state/mode.json")
OUTPUT_DIR = Path("09_learning_eval/05_decay_monitor")

LIMITS = {
    "no_strategies": "monitoring exists only where a strategy exists in the 07.04 library; 0 specs -> no_strategies and no monitor record",
    "minimum_history": "fewer than max(min_observations, 2 * short window) usable observations -> insufficient_history; no trend is claimed",
    "two_consecutive_windows": "decaying needs two consecutive short windows below their baseline OR two consecutive short windows above the calibration-error threshold",
    "missing_is_null": "a missing net edge, hit rate or calibration error stays null with a reason; zero is never assumed",
    "point_in_time": "every source is sliced at as_of (strategy created_as_of, validation date, calibration date, trade closed_at, mode state as_of, track record date); future records are ignored",
    "mode_split": "live trades are read from one mode only — the 08.09 mode at as_of; paper and live are never mixed",
    "no_gate_authority": "this report is read-only evidence; a decaying monitor carries only an advisory handoff pointer to 06_retraining_queue, never a retire, replace or live-behaviour change",
    "derived_view": "the day report and monitors are derived from point-in-time sources; the same inputs produce the same record and a duplicate write is skipped",
}


@dataclass(frozen=True)
class DecaySpec:
    version: str = "decay_monitor_v1"
    windows: tuple = DEFAULT_WINDOWS
    min_observations: int = DEFAULT_MIN_OBSERVATIONS
    calibration_threshold: float = DEFAULT_CALIBRATION_THRESHOLD
    consecutive_windows: int = 2
    statuses: tuple = STATUSES
    day_statuses: tuple = DAY_STATUSES

    def short_window(self):
        return self.windows[0][1]

    def window_map(self):
        return {name: size for name, size in self.windows}

    def to_dict(self):
        return {
            "version": self.version,
            "windows": self.window_map(),
            "min_observations": self.min_observations,
            "calibration_threshold": self.calibration_threshold,
            "consecutive_windows": self.consecutive_windows,
            "statuses": list(self.statuses),
            "day_statuses": list(self.day_statuses),
            "basis_order": list(BASIS_ORDER),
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


def _mean(values):
    present = [v for v in values if v is not None]
    if not present:
        return None
    return sum(present) / len(present)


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


def _max_drawdown_bps(values):
    """Peak-to-trough of the cumulative net-bps curve, as a positive magnitude."""
    if len(values) < 2:
        return None
    cumulative = 0.0
    peak = 0.0
    worst = 0.0
    for value in values:
        cumulative += value
        if cumulative > peak:
            peak = cumulative
        drawdown = peak - cumulative
        if drawdown > worst:
            worst = drawdown
    return worst


# ---------------------------------------------------------------------- loaders


def _state_at(doc, as_of):
    history = doc.get("state_history")
    if isinstance(history, list):
        events = []
        for row in history:
            if not isinstance(row, dict):
                continue
            day = _date_of(row.get("as_of"))
            if day is not None and day <= as_of and row.get("state"):
                events.append((day, row.get("state")))
        if events:
            events.sort(key=lambda item: item[0])
            return events[-1][1]
    return doc.get("state")


def load_library(apex_root, as_of):
    """Strategy specs from 07.04 whose created_as_of is on or before as_of."""
    folder = Path(apex_root) / LIBRARY_DIR
    index = _read_json(folder / "index.json")
    specs = []
    problems = []
    files = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            if path.name == "index.json":
                continue
            files.append(path.name)
            doc = _read_json(path)
            if not isinstance(doc, dict) or not doc.get("id"):
                problems.append({"file": path.name, "reason": "invalid_strategy_spec"})
                continue
            created = _date_of(doc.get("created_as_of"))
            if created is None:
                problems.append({"file": path.name, "reason": "created_as_of_missing"})
                continue
            if created > as_of:
                continue
            hypothesis_ids = [
                item for item in (doc.get("hypothesis_ids") or []) if isinstance(item, str) and item
            ]
            specs.append(
                {
                    "strategy_id": str(doc.get("id")),
                    "version": doc.get("version"),
                    "instrument": doc.get("instrument"),
                    "horizon": doc.get("horizon"),
                    "horizon_days": doc.get("horizon_days"),
                    "hypothesis_ids": hypothesis_ids,
                    "state": _state_at(doc, as_of),
                    "created_as_of": created,
                    "path": _rel(apex_root, path),
                }
            )
    specs.sort(key=lambda item: item["strategy_id"])
    index_dict = index if isinstance(index, dict) else {}
    facts = {
        "available": bool(folder.exists()),
        "records": len(specs),
        "files": files,
        "problems": problems,
        "index_as_of": index_dict.get("as_of"),
        "index_total": index_dict.get("total"),
        "library_state": index_dict.get("library_state"),
    }
    return specs, facts


def load_validation_history(apex_root, as_of):
    """Usable 07.02 validation snapshots per hypothesis, dated on or before as_of."""
    folder = Path(apex_root) / VALIDATION_DIR
    series = {}
    dates = set()
    files = []
    records = 0
    unavailable = 0
    if folder.exists():
        for hyp_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
            hypothesis_id = hyp_dir.name
            for path in sorted(hyp_dir.glob("*.json")):
                day = _date_of(path.stem)
                if day is None or day > as_of:
                    continue
                doc = _read_json(path)
                if not isinstance(doc, dict):
                    continue
                records += 1
                dates.add(day)
                files.append(_rel(apex_root, path))
                metrics = doc.get("metrics") if isinstance(doc.get("metrics"), dict) else {}
                if not doc.get("available") or not metrics.get("available"):
                    unavailable += 1
                    continue
                net_pct = _num(metrics.get("mean_net_pct"))
                hit = _num(metrics.get("hit_rate_net"))
                baselines = doc.get("baselines") if isinstance(doc.get("baselines"), dict) else {}
                random_walk = baselines.get("random_walk") if isinstance(baselines.get("random_walk"), dict) else {}
                base_pct = _num(random_walk.get("mean_net_pct"))
                if net_pct is None and hit is None:
                    unavailable += 1
                    continue
                series.setdefault(hypothesis_id, []).append(
                    {
                        "date": day,
                        "basis": "validation",
                        "net_edge_bps": _round(net_pct * 100.0) if net_pct is not None else None,
                        "hit_rate": _round(hit, 4) if hit is not None else None,
                        "calibration_error": None,
                        "baseline_net_edge_bps": _round(base_pct * 100.0) if base_pct is not None else None,
                        "n": _num(metrics.get("n")),
                        "ref": _rel(apex_root, path),
                    }
                )
    for obs in series.values():
        obs.sort(key=lambda item: item["date"])
    facts = {
        "available": records > 0,
        "records": records,
        "hypotheses": len({path.parent.name for path in folder.glob("*/*.json")}) if folder.exists() else 0,
        "usable_hypotheses": len(series),
        "unavailable_records": unavailable,
        "dates": sorted(dates),
    }
    return series, facts


def load_calibration_history(apex_root, as_of):
    """06.09 calibration snapshots per pair and horizon, dated on or before as_of."""
    folder = Path(apex_root) / CALIBRATION_DIR
    records = []
    pairs = set()
    dates = set()
    if folder.exists():
        for pair_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
            for path in sorted(pair_dir.glob("*.json")):
                day = _date_of(path.stem)
                if day is None or day > as_of:
                    continue
                doc = _read_json(path)
                if not isinstance(doc, dict):
                    continue
                pair = str(doc.get("pair") or pair_dir.name)
                horizons = doc.get("horizons") if isinstance(doc.get("horizons"), dict) else {}
                parsed = {}
                for name, block in horizons.items():
                    if not isinstance(block, dict):
                        continue
                    calibration = block.get("calibration") if isinstance(block.get("calibration"), dict) else {}
                    if not calibration.get("available"):
                        continue
                    error = _num(calibration.get("calibration_error"))
                    if error is None:
                        continue
                    brier = calibration.get("brier") if isinstance(calibration.get("brier"), dict) else {}
                    parsed[str(name)] = {
                        "calibration_error": error,
                        "skill_vs_random_walk": _num(brier.get("skill_vs_random_walk")),
                        "n": _num(calibration.get("n")),
                    }
                records.append(
                    {"pair": pair, "date": day, "horizons": parsed, "path": _rel(apex_root, path)}
                )
                pairs.add(pair)
                dates.add(day)
    records.sort(key=lambda item: (item["date"], item["pair"]))
    facts = {"available": bool(records), "records": len(records), "pairs": sorted(pairs), "dates": sorted(dates)}
    return records, facts


def load_mode(apex_root, as_of):
    doc = _read_json(Path(apex_root) / MODE_STATE)
    if not isinstance(doc, dict):
        return None, {"available": False, "reason": "mode_state_missing"}
    day = _date_of(doc.get("as_of"))
    if day is not None and day > as_of:
        return None, {"available": False, "reason": "mode_state_after_as_of", "as_of": day}
    mode = doc.get("mode")
    if mode not in MODES:
        return None, {"available": False, "reason": "mode_invalid"}
    return mode, {"available": True, "mode": mode, "as_of": day}


def load_closed_trades(apex_root, as_of, mode):
    """Closed trade records (08.06) in the given mode, closed on or before as_of."""
    folder = Path(apex_root) / TRADES_DIR
    by_strategy = {}
    files = []
    skipped = {"mode_mismatch": 0, "after_as_of": 0, "open": 0, "unassigned": 0, "no_measure": 0}
    rows = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            files.append(path.name)
            closed_day = _date_of(doc.get("closed_at"))
            if closed_day is None:
                skipped["open"] += 1
                continue
            if closed_day > as_of:
                skipped["after_as_of"] += 1
                continue
            if mode is not None and doc.get("mode") != mode:
                skipped["mode_mismatch"] += 1
                continue
            strategy_id = doc.get("strategy_id")
            if not isinstance(strategy_id, str) or not strategy_id:
                skipped["unassigned"] += 1
                continue
            pnl = doc.get("pnl") if isinstance(doc.get("pnl"), dict) else {}
            entry = doc.get("entry") if isinstance(doc.get("entry"), dict) else {}
            net = _num(pnl.get("net"))
            entry_price = _num(entry.get("price"))
            lots = _num(doc.get("closed_lots") or doc.get("lots"))
            contract_size = _num(pnl.get("contract_size"))
            if net is None or entry_price is None or lots is None or contract_size is None:
                skipped["no_measure"] += 1
                continue
            notional = entry_price * lots * contract_size
            if notional <= 0:
                skipped["no_measure"] += 1
                continue
            net_bps = net / notional * 10000.0
            trade_id = str(doc.get("trade_id") or path.stem)
            rows.append(
                {
                    "strategy_id": strategy_id,
                    "date": closed_day,
                    "basis": "live_trades",
                    "net_edge_bps": _round(net_bps),
                    "hit_rate": 1.0 if net_bps > 0 else 0.0,
                    "calibration_error": None,
                    "baseline_net_edge_bps": 0.0,
                    "ref": trade_id,
                    "_sort": (str(doc.get("closed_at")), trade_id),
                }
            )
    rows.sort(key=lambda item: item["_sort"])
    for row in rows:
        obs = dict(row)
        obs.pop("_sort", None)
        by_strategy.setdefault(row["strategy_id"], []).append(obs)
    facts = {"available": bool(rows), "records": len(rows), "files": files, "skipped": skipped, "mode": mode}
    return by_strategy, facts


def _count_jsonl(folder, as_of):
    count = 0
    if folder.exists():
        for path in sorted(folder.glob("*.jsonl")):
            day = _date_of(path.stem)
            if day is None or day > as_of:
                continue
            try:
                count += sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
            except OSError:
                continue
    return count


def load_fills_fact(apex_root, as_of):
    records = _count_jsonl(Path(apex_root) / FILLS_DIR, as_of)
    return {"available": records > 0, "records": records}


def load_drift_fact(apex_root, as_of):
    alerts = _count_jsonl(Path(apex_root) / DRIFT_ALERT_DIR, as_of)
    return {"available": alerts > 0, "alerts": alerts}


def load_track_record_fact(apex_root, as_of):
    folder = Path(apex_root) / TRACK_RECORD_DAY_DIR
    latest = None
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            day = _date_of(path.stem)
            if day is None or day > as_of:
                continue
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            if latest is None or day >= latest[0]:
                latest = (day, doc, path)
    if latest is None:
        return {"available": False, "status": None, "as_of": None, "path": None}
    day, doc, path = latest
    return {
        "available": True,
        "status": doc.get("status"),
        "as_of": day,
        "path": _rel(apex_root, path),
    }


def load_closed_trades_total(apex_root, as_of):
    folder = Path(apex_root) / TRADES_DIR
    closed = 0
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            day = _date_of(doc.get("closed_at"))
            if day is not None and day <= as_of:
                closed += 1
    return closed


# ------------------------------------------------------------- series building


def _calibration_index(calibration_records):
    index = {}
    for record in calibration_records:
        for horizon, block in record["horizons"].items():
            index[(record["pair"], record["date"], horizon)] = block["calibration_error"]
    return index


def _validation_series(rows, strategy, calibration_records):
    """One observation per date; a composite strategy averages its hypotheses."""
    if not rows:
        return []
    groups = {}
    for row in rows:
        groups.setdefault(row["date"], []).append(row)
    calibration_index = _calibration_index(calibration_records)
    instrument = strategy.get("instrument")
    horizon = strategy.get("horizon")
    out = []
    for day in sorted(groups):
        group = groups[day]
        net = _mean([item["net_edge_bps"] for item in group])
        hit = _mean([item["hit_rate"] for item in group])
        base = _mean([item["baseline_net_edge_bps"] for item in group])
        error = calibration_index.get((instrument, day, horizon))
        out.append(
            {
                "date": day,
                "basis": "validation",
                "net_edge_bps": _round(net) if net is not None else None,
                "hit_rate": _round(hit, 4) if hit is not None else None,
                "calibration_error": _round(error, 6) if error is not None else None,
                "baseline_net_edge_bps": _round(base) if base is not None else None,
                "refs": [item["ref"] for item in group if item.get("ref")],
            }
        )
    return out


def _calibration_series(calibration_records, strategy):
    instrument = strategy.get("instrument")
    horizon = strategy.get("horizon")
    out = []
    for record in calibration_records:
        if instrument and record["pair"] != instrument:
            continue
        block = record["horizons"].get(horizon)
        if not block or block.get("calibration_error") is None:
            continue
        out.append(
            {
                "date": record["date"],
                "basis": "calibration",
                "net_edge_bps": None,
                "hit_rate": None,
                "calibration_error": _round(block["calibration_error"], 6),
                "baseline_net_edge_bps": None,
                "refs": [record["path"]],
            }
        )
    out.sort(key=lambda item: item["date"])
    return out


def _usable_observation(obs):
    return any(obs.get(key) is not None for key in ("net_edge_bps", "hit_rate", "calibration_error"))


# --------------------------------------------------------------- scoring logic


def _window_stats(window, threshold):
    edges = [item["net_edge_bps"] for item in window if item.get("net_edge_bps") is not None]
    hits = [item["hit_rate"] for item in window if item.get("hit_rate") is not None]
    errors = [item["calibration_error"] for item in window if item.get("calibration_error") is not None]
    bases = [item["baseline_net_edge_bps"] for item in window if item.get("baseline_net_edge_bps") is not None]
    net = _mean(edges)
    hit = _mean(hits)
    error = _mean(errors)
    base = _mean(bases)
    delta = (net - base) if (net is not None and base is not None) else None
    return {
        "available": net is not None or error is not None,
        "n": len(window),
        "net_edge_bps": _round(net) if net is not None else None,
        "hit_rate": _round(hit, 4) if hit is not None else None,
        "calibration_error": _round(error, 6) if error is not None else None,
        "max_drawdown_bps": _round(_max_drawdown_bps(edges)) if len(edges) >= 2 else None,
        "baseline_net_edge_bps": _round(base) if base is not None else None,
        "delta_vs_baseline_bps": _round(delta) if delta is not None else None,
        "below_baseline": (delta < 0) if delta is not None else None,
        "calibration_exceeded": (error > threshold) if error is not None else None,
    }


def _metrics_by_window(observations, spec):
    out = {}
    for name, size in spec.windows:
        if len(observations) < size:
            out[name] = {
                "available": False,
                "window": size,
                "n": len(observations),
                "net_edge_bps": None,
                "hit_rate": None,
                "calibration_error": None,
                "max_drawdown_bps": None,
                "baseline_net_edge_bps": None,
                "delta_vs_baseline_bps": None,
                "below_baseline": None,
                "calibration_exceeded": None,
                "reason": "insufficient_observations",
            }
            continue
        stats = _window_stats(observations[-size:], spec.calibration_threshold)
        stats["window"] = size
        stats["reason"] = None if stats["available"] else "no_usable_metric"
        out[name] = stats
    return out


def _decay_check(observations, spec):
    short = spec.short_window()
    base = {
        "consecutive_below_baseline": 0,
        "consecutive_calibration_exceeded": 0,
        "triggered_by": None,
        "current": None,
        "previous": None,
    }
    if len(observations) < 2 * short:
        return base
    current = _window_stats(observations[-short:], spec.calibration_threshold)
    previous = _window_stats(observations[-2 * short : -short], spec.calibration_threshold)
    below_current = current["below_baseline"] is True
    below_previous = previous["below_baseline"] is True
    cal_current = current["calibration_exceeded"] is True
    cal_previous = previous["calibration_exceeded"] is True
    if below_current and below_previous:
        below_streak = 2
    elif below_current:
        below_streak = 1
    else:
        below_streak = 0
    if cal_current and cal_previous:
        cal_streak = 2
    elif cal_current:
        cal_streak = 1
    else:
        cal_streak = 0
    triggered_by = None
    if below_streak >= 2:
        triggered_by = "net_edge_vs_baseline"
    elif cal_streak >= 2:
        triggered_by = "calibration_error"
    base.update(
        {
            "consecutive_below_baseline": below_streak,
            "consecutive_calibration_exceeded": cal_streak,
            "triggered_by": triggered_by,
            "current": current,
            "previous": previous,
        }
    )
    return base


def _delta_vs_previous(check, spec):
    short = spec.short_window()
    current = check.get("current")
    previous = check.get("previous")
    if current is None or previous is None:
        return {
            "available": False,
            "window": "short",
            "window_size": short,
            "current_net_edge_bps": None,
            "previous_net_edge_bps": None,
            "delta_bps": None,
            "reason": "insufficient_observations",
        }
    current_edge = current.get("net_edge_bps")
    previous_edge = previous.get("net_edge_bps")
    if current_edge is None or previous_edge is None:
        return {
            "available": False,
            "window": "short",
            "window_size": short,
            "current_net_edge_bps": current_edge,
            "previous_net_edge_bps": previous_edge,
            "delta_bps": None,
            "reason": "no_usable_metric",
        }
    return {
        "available": True,
        "window": "short",
        "window_size": short,
        "current_net_edge_bps": current_edge,
        "previous_net_edge_bps": previous_edge,
        "delta_bps": _round(current_edge - previous_edge),
        "reason": None,
    }


def _monitor_status(observations, spec):
    minimum = max(spec.min_observations, 2 * spec.short_window())
    if not observations:
        status = "no_history"
        reason = "no validation history, closed trades or calibration series for this strategy as of {as_of}"
    elif not any(_usable_observation(item) for item in observations):
        status = "unavailable"
        reason = "history exists but carries no usable net edge, hit rate or calibration error"
    elif len(observations) < minimum:
        status = "insufficient_history"
        reason = (
            "insufficient history: {n} observation(s), need {minimum} "
            "(two consecutive {short}-observation windows)"
        )
    else:
        check = _decay_check(observations, spec)
        if check["triggered_by"]:
            status = "decaying"
            reason = "decaying: {triggered_by} in two consecutive {short}-observation windows ({n} observations)"
        else:
            status = "stable"
            reason = (
                "stable: no two consecutive {short}-observation windows below baseline "
                "or above the calibration-error threshold ({n} observations)"
            )
    return status, reason, minimum


# ------------------------------------------------------------- monitor record


def _prior_history(out_dir, strategy_id, as_of):
    if out_dir is None:
        return []
    path = Path(out_dir) / "monitors" / f"{strategy_id}.json"
    doc = _read_json(path)
    if not isinstance(doc, dict):
        return []
    history = doc.get("history")
    if not isinstance(history, list):
        return []
    return [row for row in history if isinstance(row, dict) and str(row.get("as_of")) < as_of]


def build_monitor(strategy, as_of, validation_series, trades_by_strategy, calibration_records, mode, spec, out_dir=None):
    rows = []
    for hypothesis_id in strategy.get("hypothesis_ids") or []:
        rows.extend(validation_series.get(hypothesis_id, []))
    candidates = {
        "live_trades": trades_by_strategy.get(strategy["strategy_id"], []) if mode else [],
        "validation": _validation_series(rows, strategy, calibration_records),
        "calibration": _calibration_series(calibration_records, strategy),
    }
    chosen = "none"
    observations = []
    for name in BASIS_ORDER:
        series = candidates[name]
        if series and (not observations or len(series) > len(observations)):
            chosen = name
            observations = series
    observations = [item for item in observations if _usable_observation(item)]

    metrics = _metrics_by_window(observations, spec)
    check = _decay_check(observations, spec)
    delta_previous = _delta_vs_previous(check, spec)
    status, reason_template, minimum = _monitor_status(observations, spec)
    reason = reason_template.format(
        as_of=as_of,
        n=len(observations),
        minimum=minimum,
        short=spec.short_window(),
        triggered_by=check.get("triggered_by"),
    )

    monitor_id = f"decay_{strategy['strategy_id']}"
    series_block = {
        "basis": chosen,
        "points": len(observations),
        "period": [observations[0]["date"], observations[-1]["date"]] if observations else [],
        "rows": [
            {
                "date": item["date"],
                "net_edge_bps": item.get("net_edge_bps"),
                "hit_rate": item.get("hit_rate"),
                "calibration_error": item.get("calibration_error"),
            }
            for item in observations
        ],
    }

    evidence = {
        "library_record": strategy["path"],
        "validation_records": sorted(
            {ref for item in candidates["validation"] for ref in item.get("refs", [])}
        ),
        "calibration_records": sorted(
            {ref for item in candidates["calibration"] for ref in item.get("refs", [])}
        ),
        "trade_ids": [item["ref"] for item in candidates["live_trades"] if item.get("ref")],
        "basis_candidates": {name: len(candidates[name]) for name in BASIS_ORDER},
    }

    handoff = None
    if status == "decaying":
        handoff = {
            "target": "06_retraining_queue",
            "kind": "candidate_request",
            "advisory": True,
            "strategy_id": strategy["strategy_id"],
            "as_of": as_of,
            "basis": chosen,
            "triggered_by": check.get("triggered_by"),
            "evidence": {
                "monitor_id": monitor_id,
                "series_points": len(observations),
                "short_net_edge_bps": metrics["short"]["net_edge_bps"] if "short" in metrics else None,
                "short_delta_vs_baseline_bps": metrics["short"]["delta_vs_baseline_bps"] if "short" in metrics else None,
            },
            "note": "advisory pointer only — no queue file is written; nothing is retired, replaced or changed",
        }

    history = _prior_history(out_dir, strategy["strategy_id"], as_of)
    history.append(
        {
            "as_of": as_of,
            "status": status,
            "basis": chosen,
            "series_points": len(observations),
            "short_net_edge_bps": metrics["short"]["net_edge_bps"],
            "short_delta_vs_baseline_bps": metrics["short"]["delta_vs_baseline_bps"],
        }
    )

    return {
        "monitor_id": monitor_id,
        "as_of": as_of,
        "strategy_id": strategy["strategy_id"],
        "strategy_version": strategy.get("version"),
        "instrument": strategy.get("instrument"),
        "horizon": strategy.get("horizon"),
        "state": strategy.get("state"),
        "mode": mode,
        "basis": {
            "primary": chosen,
            "available": chosen != "none",
            "series_points": len(observations),
            "period": series_block["period"],
            "candidates": evidence["basis_candidates"],
        },
        "status": status,
        "windows": spec.window_map(),
        "metrics": metrics,
        "baseline": {
            "kind": "random_walk",
            "net_edge_bps": 0.0,
            "hit_rate": 0.5,
            "note": "validation observations carry each 07.02 record's own random-walk net baseline; live trades use zero edge and hit rate 0.5",
        },
        "delta_vs_baseline": {
            name: metrics[name]["delta_vs_baseline_bps"] for name, _ in spec.windows
        },
        "delta_vs_previous": delta_previous,
        "decay_rule": {
            "rule": "decaying when two consecutive short windows are below baseline or above the calibration-error threshold, with the minimum observations met",
            "consecutive_windows_required": spec.consecutive_windows,
            "calibration_error_threshold": spec.calibration_threshold,
            "min_observations": minimum,
            "observed_observations": len(observations),
            "consecutive_below_baseline": check["consecutive_below_baseline"],
            "consecutive_calibration_exceeded": check["consecutive_calibration_exceeded"],
            "triggered_by": check["triggered_by"],
        },
        "series": series_block,
        "evidence": evidence,
        "handoff": handoff,
        "history": history,
        "last_status": status,
        "updated_as_of": as_of,
        "reason": reason,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }


# ------------------------------------------------------------------ day report


def _day_status(counts, monitoring_count):
    if monitoring_count == 0:
        return "no_strategies"
    for status in ("decaying", "stable", "insufficient_history", "no_history", "unavailable"):
        if counts.get(status, 0) > 0:
            return status
    return "unavailable"


def build_decay(apex_root, as_of, spec=None, out_dir=None):
    spec = spec or DecaySpec()
    library, library_facts = load_library(apex_root, as_of)
    validation_series, validation_facts = load_validation_history(apex_root, as_of)
    calibration_records, calibration_facts = load_calibration_history(apex_root, as_of)
    mode, mode_facts = load_mode(apex_root, as_of)
    trades_by_strategy, trades_facts = load_closed_trades(apex_root, as_of, mode)
    fills_fact = load_fills_fact(apex_root, as_of)
    drift_fact = load_drift_fact(apex_root, as_of)
    track_record_fact = load_track_record_fact(apex_root, as_of)

    monitors = []
    retired_skipped = 0
    for strategy in library:
        if strategy.get("state") == "retired":
            retired_skipped += 1
            continue
        monitors.append(
            build_monitor(
                strategy,
                as_of,
                validation_series,
                trades_by_strategy,
                calibration_records,
                mode,
                spec,
                out_dir=out_dir,
            )
        )

    status_counts = {status: 0 for status in spec.statuses}
    for monitor in monitors:
        status_counts[monitor["status"]] = status_counts.get(monitor["status"], 0) + 1

    handoff_items = [monitor["handoff"] for monitor in monitors if monitor.get("handoff")]
    day_status = _day_status(status_counts, len(monitors))

    if day_status == "no_strategies":
        library_state = library_facts.get("library_state") or "empty"
        reason = (
            f"no strategies in 07.04 library as of {as_of}: 0 specs (library_state={library_state}) "
            "— nothing to monitor; no decay claim"
        )
    else:
        parts = ", ".join(f"{status} {count}" for status, count in status_counts.items())
        reason = f"{len(monitors)} strategy monitor(s) as of {as_of}: {parts}"

    counts = {
        "strategies": len(library),
        "monitored": len(monitors),
        "retired_skipped": retired_skipped,
        "handoff_items": len(handoff_items),
    }
    counts.update(status_counts)

    signals = []
    for monitor in monitors:
        if monitor["status"] != "decaying":
            continue
        short = monitor["metrics"]["short"]
        signals.append(
            {
                "signal_id": monitor["monitor_id"],
                "as_of": as_of,
                "strategy_id": monitor["strategy_id"],
                "instrument": monitor["instrument"],
                "horizon": monitor["horizon"],
                "status": monitor["status"],
                "basis": monitor["basis"]["primary"],
                "triggered_by": monitor["decay_rule"]["triggered_by"],
                "net_edge_bps": short["net_edge_bps"],
                "baseline_net_edge_bps": short["baseline_net_edge_bps"],
                "delta_vs_baseline_bps": short["delta_vs_baseline_bps"],
                "reason": monitor["reason"],
            }
        )

    summary = [
        {
            "strategy_id": monitor["strategy_id"],
            "instrument": monitor["instrument"],
            "state": monitor["state"],
            "status": monitor["status"],
            "basis": monitor["basis"]["primary"],
            "series_points": monitor["basis"]["series_points"],
            "short_net_edge_bps": monitor["metrics"]["short"]["net_edge_bps"],
            "short_delta_vs_baseline_bps": monitor["metrics"]["short"]["delta_vs_baseline_bps"],
            "handoff": monitor["handoff"] is not None,
        }
        for monitor in monitors
    ]

    report = {
        "as_of": as_of,
        "available": bool(monitors),
        "status": day_status,
        "counts": counts,
        "monitors": summary,
        "signals": signals,
        "sources": {
            "library": {
                "available": library_facts["available"],
                "records": library_facts["records"],
                "library_state": library_facts.get("library_state"),
                "index_as_of": library_facts.get("index_as_of"),
                "index_total": library_facts.get("index_total"),
                "problems": library_facts.get("problems") or [],
            },
            "validation_history": validation_facts,
            "calibration_history": calibration_facts,
            "trades": {
                "available": trades_facts["available"],
                "records": trades_facts["records"],
                "closed_by_as_of": load_closed_trades_total(apex_root, as_of),
                "mode": trades_facts.get("mode"),
            },
            "fills": fills_fact,
            "track_record": track_record_fact,
            "drift_alerts": drift_fact,
            "mode": mode_facts,
        },
        "handoff": {
            "target": "06_retraining_queue",
            "kind": "candidate_request",
            "advisory": True,
            "items": handoff_items,
            "reason": (
                f"{len(handoff_items)} decaying strategy monitor(s) carry an advisory pointer; "
                "no queue file is written"
                if handoff_items
                else "no decaying strategy monitor — no retraining handoff"
            ),
        },
        "reason": reason,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
    return {
        "report": report,
        "monitors": monitors,
        "as_of": as_of,
        "status": day_status,
        "reason": reason,
    }


# -------------------------------------------------------------------- writing


def write_decay(apex_root, outcome, out_dir=None):
    """Write the day report and one monitor file per strategy; identical content is skipped."""
    root = Path(out_dir) if out_dir else Path(apex_root) / OUTPUT_DIR
    decay_dir = root / "decay"
    monitor_dir = root / "monitors"
    decay_dir.mkdir(parents=True, exist_ok=True)
    monitor_dir.mkdir(parents=True, exist_ok=True)

    report = outcome["report"]
    stamped_report = validate(stamp(report, DECAY_REPORT))
    report_path = decay_dir / f"{report['as_of']}.json"
    report_changed = _read_json(report_path) != stamped_report
    if report_changed:
        report_path.write_text(json.dumps(stamped_report, indent=2, ensure_ascii=False), encoding="utf-8")

    monitor_results = []
    for monitor in outcome.get("monitors") or []:
        stamped = validate(stamp(monitor, DECAY_MONITOR))
        path = monitor_dir / f"{monitor['strategy_id']}.json"
        changed = _read_json(path) != stamped
        if changed:
            path.write_text(json.dumps(stamped, indent=2, ensure_ascii=False), encoding="utf-8")
        monitor_results.append(
            {
                "strategy_id": monitor["strategy_id"],
                "status": monitor["status"],
                "path": str(path),
                "written": changed,
                "duplicate": not changed,
            }
        )

    return {
        "report": {
            "path": str(report_path),
            "written": report_changed,
            "duplicate": not report_changed,
        },
        "monitors": monitor_results,
        "written": report_changed or any(item["written"] for item in monitor_results),
    }


# --------------------------------------------------------------------- default


def default_as_of(apex_root, today=None):
    """Latest real data date on disk <= today (no wall clock unless nothing exists)."""
    apex_root = Path(apex_root)
    today = str(today or _date.today().isoformat())[:10]
    candidates = []

    library_dir = apex_root / LIBRARY_DIR
    if library_dir.exists():
        index = _read_json(library_dir / "index.json")
        if isinstance(index, dict):
            day = _date_of(index.get("as_of"))
            if day and day <= today:
                candidates.append(day)
        for path in library_dir.glob("*.json"):
            if path.name == "index.json":
                continue
            doc = _read_json(path)
            if isinstance(doc, dict):
                day = _date_of(doc.get("created_as_of"))
                if day and day <= today:
                    candidates.append(day)

    validation_dir = apex_root / VALIDATION_DIR
    if validation_dir.exists():
        for path in validation_dir.glob("*/*.json"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)

    calibration_dir = apex_root / CALIBRATION_DIR
    if calibration_dir.exists():
        for path in calibration_dir.glob("*/*.json"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)

    trades_dir = apex_root / TRADES_DIR
    if trades_dir.exists():
        for path in trades_dir.glob("*.json"):
            doc = _read_json(path)
            if isinstance(doc, dict):
                day = _date_of(doc.get("closed_at"))
                if day and day <= today:
                    candidates.append(day)

    track_dir = apex_root / TRACK_RECORD_DAY_DIR
    if track_dir.exists():
        for path in track_dir.glob("*.json"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)

    mode_doc = _read_json(apex_root / MODE_STATE)
    if isinstance(mode_doc, dict):
        day = _date_of(mode_doc.get("as_of"))
        if day and day <= today:
            candidates.append(day)

    return max(candidates) if candidates else today
