"""Concept drift detection (09.04).

Contract: apex/09_learning_eval/04_drift_detection/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic, advisory only. Detects
distribution / relationship change in live data and model errors against a
reference snapshot — six independent detectors, each with its own threshold
and minimum observation count:

    distribution_shift   daily bar feature distributions (log return, range,
                         tick volume): baseline window vs recent window, PSI
                         with a two-sample KS check in the detail
    calibration_drift    calibration error / coverage shift between
                         calibration snapshots (06.09)
    regime_shift         regime label distribution shift + change frequency
                         over regime history (06.02)
    relationship_drift   cross-asset driver correlation change (04.07)
    execution_drift      realised slippage vs the 07.06 cost model (excess
                         bps, 08.05 grades)
    error_drift          realised residual series change (outcomes)

Escalation (multiple detectors + thresholds to avoid false / early alerts):
    one detector breached                          -> watch  (level watch)
    >= 2 detectors breached, or any value at
    least double its threshold                     -> drift  (level alert)
    no evaluated detector, some insufficient data  -> insufficient_history
    no evaluated detector, nothing available       -> unavailable

Five rules never bend:

    honest history     fewer observations than the detector needs ->
                       insufficient_history and no alert; a number is never
                       invented
    point-in-time      every reader slices at as_of (bar time, snapshot date,
                       series item date); future data is ignored, never clamped
    advisory only      alerts carry an advisory action (notify /
                       review_retraining); this module never changes a model,
                       strategy, threshold or live behaviour
    append-only        drift/history.jsonl is only appended to; an identical
                       entry (same deterministic id) is skipped
    deterministic      the same inputs give the same report_id, alert_id and
                       history entry; a duplicate report write is skipped

Today on disk: 1500 daily bars per instrument (through 2026-12-18), one
calibration snapshot per instrument (2026-12-20), one regime record with a
20-day label history per instrument, one cross-asset snapshot (EURUSD), 0
fills and 2 `no_trade` decisions — so only `distribution_shift` has enough
history to evaluate; calibration / regime / relationship / error are
`insufficient_history` and execution drift is `unavailable`.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date as _date
from pathlib import Path

from records import (
    DRIFT_ALERT,
    DRIFT_HISTORY,
    DRIFT_REPORT,
    stamp,
    validate,
)

DETECTORS = (
    "distribution_shift",
    "calibration_drift",
    "regime_shift",
    "relationship_drift",
    "execution_drift",
    "error_drift",
)
FEATURES = ("log_return", "range_pct", "log_tick_volume")
AFFECTED = {
    "distribution_shift": ("06.02_market_regime", "06.09_calibration"),
    "calibration_drift": ("06.09_calibration", "07.02_validation"),
    "regime_shift": ("06.02_market_regime", "06.03_change_point"),
    "relationship_drift": ("04.07_cross_asset", "06.09_calibration"),
    "execution_drift": ("08.05_fill_tracking", "07.06_cost_model"),
    "error_drift": ("06.09_calibration", "07.10_decision_gate"),
}
STATUS_ORDER = ("drift", "watch", "ok", "insufficient_history", "unavailable")
DETECTOR_STATUSES = ("ok", "breach", "insufficient_history", "unavailable")

BARS_DIR = Path("tests/fixtures")
CALIBRATION_DIR = Path("06_forecasting/09_calibration/forecast")
REGIME_DIR = Path("06_forecasting/02_market_regime/regime")
CHANGEPOINT_DIR = Path("06_forecasting/03_change_point/changepoint")
CROSS_ASSET_DIR = Path("04_rates/07_cross_asset/dependency")
GRADES_DIR = Path("08_risk_execution/05_fill_tracking/grades")
FILLS_DIR = Path("08_risk_execution/05_fill_tracking/fills")
DECISION_DIR = Path("07_strategy/10_decision_gate/decision")
OUTPUT_DIR = Path("09_learning_eval/04_drift_detection")

LIMITS = {
    "advisory_only": "alerts carry notify / review_retraining only; this module never changes a model, strategy, threshold or live behaviour",
    "honest_history": "a detector with fewer observations than it needs returns insufficient_history and no alert; no number is invented",
    "point_in_time": "every detector reads only data dated on or before as_of; future records and future bars are ignored",
    "distribution_scope": "distribution_shift compares the recent bar window against the preceding baseline window; a breach is evidence of feature distribution change, not by itself proof of model decay",
    "single_snapshot": "calibration and relationship drift compare the earliest snapshot at or before as_of with the latest; one snapshot is insufficient_history",
    "escalation": "one breached detector = watch; two or more breached, or one value at least double its threshold = drift (alert)",
    "history_append_only": "drift/history.jsonl is append-only; an identical entry id is skipped, never rewritten",
    "deterministic": "the same inputs give the same report_id, alert_id and history entry; a duplicate report write is skipped",
    "no_wall_clock": "as_of comes from --date or the latest on-disk data date; no wall clock enters a detector",
    "missing_is_not_zero": "an absent source is unavailable, a short series is insufficient_history; neither is treated as stable or as zero",
}


class DriftError(ValueError):
    """Malformed explicit input (feed / date)."""


@dataclass(frozen=True)
class DriftSpec:
    version: str = "drift_v1"
    recent_bars: int = 250
    baseline_bars: int = 500
    min_observations: int = 60
    psi_threshold: float = 0.25
    psi_watch: float = 0.1
    calibration_error_threshold: float = 0.05
    coverage_threshold: float = 0.10
    regime_min_observations: int = 30
    regime_recent: int = 10
    regime_threshold: float = 0.25
    relationship_threshold: float = 0.30
    execution_excess_bps_threshold: float = 2.0
    error_min_observations: int = 20
    error_relative_threshold: float = 0.5
    escalation_min_detectors: int = 2
    double_threshold_factor: float = 2.0

    def to_dict(self):
        return {
            "version": self.version,
            "recent_bars": self.recent_bars,
            "baseline_bars": self.baseline_bars,
            "min_observations": self.min_observations,
            "psi_threshold": self.psi_threshold,
            "psi_watch": self.psi_watch,
            "calibration_error_threshold": self.calibration_error_threshold,
            "coverage_threshold": self.coverage_threshold,
            "regime_min_observations": self.regime_min_observations,
            "regime_recent": self.regime_recent,
            "regime_threshold": self.regime_threshold,
            "relationship_threshold": self.relationship_threshold,
            "execution_excess_bps_threshold": self.execution_excess_bps_threshold,
            "error_min_observations": self.error_min_observations,
            "error_relative_threshold": self.error_relative_threshold,
            "escalation_min_detectors": self.escalation_min_detectors,
            "double_threshold_factor": self.double_threshold_factor,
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


def _round(value, digits=6):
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


def _detector(name, status, threshold, value=None, n=0, basis=None, reason=None, detail=None):
    if status not in DETECTOR_STATUSES:
        raise ValueError(f"unknown detector status {status!r}")
    return {
        "name": name,
        "status": status,
        "value": _round(value, 6),
        "threshold": float(threshold),
        "breached": status == "breach",
        "basis": [str(item) for item in (basis or [])],
        "n_observations": int(n),
        "reason": reason,
        "detail": detail or {},
    }


# ------------------------------------------------------------------- statistics


def quantile(sorted_values, q):
    """Linear-interpolated quantile (type 7) on an already sorted list."""
    n = len(sorted_values)
    if n == 0:
        return None
    if n == 1:
        return float(sorted_values[0])
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    return float(sorted_values[lo]) + (float(sorted_values[hi]) - float(sorted_values[lo])) * (pos - lo)


def psi_continuous(baseline, recent, bins=10):
    """Population stability index between two numeric samples.

    Bin edges come from baseline quantiles; zero shares are clamped to 1e-6.
    Returns None when either sample is empty.
    """
    base = sorted(float(v) for v in baseline)
    rec = sorted(float(v) for v in recent)
    if len(base) < 2 or not rec:
        return None

    edges = []
    if base[-1] > base[0]:
        for k in range(1, bins):
            edge = quantile(base, k / bins)
            if edge is not None and (not edges or edge > edges[-1]):
                edges.append(edge)

    eps = 1e-6
    if not edges:
        pivot = base[0]
        base_hi = sum(1 for v in base if v > pivot) / len(base)
        rec_hi = sum(1 for v in rec if v > pivot) / len(rec)
        if base_hi == 0.0 and rec_hi == 0.0:
            return 0.0
        total = 0.0
        for b_share, r_share in ((max(base_hi, eps), max(rec_hi, eps)), (max(1.0 - base_hi, eps), max(1.0 - rec_hi, eps))):
            total += (r_share - b_share) * math.log(r_share / b_share)
        return round(total, 6)

    def _shares(values):
        counts = [0] * (len(edges) + 1)
        for value in values:
            idx = 0
            while idx < len(edges) and value >= edges[idx]:
                idx += 1
            counts[idx] += 1
        size = len(values)
        return [max(count / size, eps) for count in counts]

    base_shares = _shares(base)
    recent_shares = _shares(rec)
    total = 0.0
    for b_share, r_share in zip(base_shares, recent_shares):
        total += (r_share - b_share) * math.log(r_share / b_share)
    return round(total, 6)


def psi_categorical(baseline_counts, recent_counts):
    """PSI over label counts; missing categories are clamped to 1e-6."""
    if not baseline_counts or not recent_counts:
        return None
    nb = sum(baseline_counts.values())
    nr = sum(recent_counts.values())
    if nb == 0 or nr == 0:
        return None
    eps = 1e-6
    total = 0.0
    for cat in sorted(set(baseline_counts) | set(recent_counts)):
        b = max(baseline_counts.get(cat, 0) / nb, eps)
        r = max(recent_counts.get(cat, 0) / nr, eps)
        total += (r - b) * math.log(r / b)
    return round(total, 6)


def ks_two_sample(baseline, recent):
    """Two-sample Kolmogorov-Smirnov statistic and asymptotic p-value."""
    a = sorted(float(v) for v in baseline)
    b = sorted(float(v) for v in recent)
    n1, n2 = len(a), len(b)
    if n1 == 0 or n2 == 0:
        return None, None
    i = j = 0
    d = 0.0
    for value in sorted(set(a) | set(b)):
        while i < n1 and a[i] <= value:
            i += 1
        while j < n2 and b[j] <= value:
            j += 1
        diff = abs(i / n1 - j / n2)
        if diff > d:
            d = diff
    en = math.sqrt(n1 * n2 / (n1 + n2))
    lam = (en + 0.12 + 0.11 / en) * d
    if lam <= 0.0:
        p = 1.0
    else:
        s = 0.0
        for k in range(1, 101):
            term = 2.0 * ((-1) ** (k - 1)) * math.exp(-2.0 * k * k * lam * lam)
            s += term
            if abs(term) < 1e-12:
                break
        p = max(0.0, min(1.0, s))
    return round(d, 6), round(p, 8)


# ----------------------------------------------------------------- loading data


def discover_instruments(apex_root):
    """Instruments that have daily bar fixtures or calibration folders on disk."""
    root = Path(apex_root)
    found = set()
    fixture_dir = root / BARS_DIR
    if fixture_dir.exists():
        for path in sorted(fixture_dir.glob("mt5_*_d1*.json")):
            parts = path.stem.split("_")
            if len(parts) >= 3 and parts[0] == "mt5" and parts[1]:
                found.add(parts[1].upper())
    calib_dir = root / CALIBRATION_DIR
    if calib_dir.exists():
        for path in sorted(calib_dir.iterdir()):
            if path.is_dir():
                found.add(path.name.upper())
    return sorted(found)


def bars_fixture(apex_root, instrument):
    """The longest daily-bar fixture for the instrument (e.g. `_d1_long` over `_d1`)."""
    fixture_dir = Path(apex_root) / BARS_DIR
    if not fixture_dir.exists():
        return None
    best = None
    best_count = -1
    for path in sorted(fixture_dir.glob(f"mt5_{str(instrument).lower()}_d1*.json")):
        doc = _read_json(path)
        raw = doc.get("bars") if isinstance(doc, dict) else doc
        count = len(raw) if isinstance(raw, list) else 0
        if count > best_count:
            best = path
            best_count = count
    return best


def load_bars(apex_root, instrument, as_of):
    """Daily bars dated on or before as_of, sorted by time."""
    path = bars_fixture(apex_root, instrument)
    if path is None:
        return [], None
    doc = _read_json(path)
    if isinstance(doc, dict):
        raw = doc.get("bars")
    else:
        raw = doc
    if not isinstance(raw, list):
        return [], _rel(apex_root, path)
    rows = []
    for bar in raw:
        if not isinstance(bar, dict):
            continue
        day = _date_of(bar.get("time"))
        if day is None or day > as_of:
            continue
        if _num(bar.get("close")) is None:
            continue
        rows.append(bar)
    rows.sort(key=lambda bar: str(bar.get("time")))
    return rows, _rel(apex_root, path)


def bar_features(bars):
    """Per-bar feature rows: log return, range %, log1p tick volume."""
    rows = []
    prev_close = None
    for bar in bars:
        close = _num(bar.get("close"))
        high = _num(bar.get("high"))
        low = _num(bar.get("low"))
        day = _date_of(bar.get("time"))
        if day is None or close is None or close <= 0:
            if close is not None:
                prev_close = close
            continue
        if prev_close is not None and prev_close > 0 and high is not None and low is not None:
            row = {
                "date": day,
                "log_return": math.log(close / prev_close),
                "range_pct": (high - low) / close * 100.0,
            }
            volume = _num(bar.get("tick_volume"))
            if volume is not None and volume >= 0:
                row["log_tick_volume"] = math.log1p(volume)
            rows.append(row)
        prev_close = close
    return rows


def load_calibration_snapshots(apex_root, instrument, as_of):
    folder = Path(apex_root) / CALIBRATION_DIR / instrument
    rows = []
    if not folder.exists():
        return rows
    for path in sorted(folder.glob("*.json")):
        day = _date_of(path.stem)
        if day is None or day > as_of:
            continue
        doc = _read_json(path)
        if not isinstance(doc, dict) or doc.get("available") is False:
            continue
        if doc.get("as_of") and str(doc["as_of"])[:10] > as_of:
            continue
        values = {}
        for horizon, block in sorted((doc.get("horizons") or {}).items()):
            cal = (block or {}).get("calibration") or {}
            err = _num(cal.get("calibration_error"))
            cov = _num(((cal.get("coverage") or {}).get("80") or {}).get("realized"))
            if err is None and cov is None:
                continue
            values[str(horizon)] = {"calibration_error": err, "coverage80": cov}
        if values:
            rows.append({"date": day, "values": values, "basis": _rel(apex_root, path)})
    rows.sort(key=lambda row: row["date"])
    return rows


def calibration_feed_rows(items):
    grouped = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        day = _date_of(item.get("date"))
        if day is None:
            continue
        horizon = str(item.get("horizon") or "all")
        err = _num(item.get("calibration_error"))
        cov = _num(item.get("coverage80"))
        if err is None and cov is None:
            continue
        grouped.setdefault(day, {})[horizon] = {"calibration_error": err, "coverage80": cov}
    return [
        {"date": day, "values": grouped[day], "basis": "series_feed"}
        for day in sorted(grouped)
    ]


def load_regime_series(apex_root, instrument, as_of):
    folder = Path(apex_root) / REGIME_DIR / instrument
    labels = {}
    basis = []
    if not folder.exists():
        return [], basis
    for path in sorted(folder.glob("*.json")):
        day = _date_of(path.stem)
        if day is None or day > as_of:
            continue
        doc = _read_json(path)
        if not isinstance(doc, dict) or doc.get("available") is False:
            continue
        basis.append(_rel(apex_root, path))
        for item in doc.get("history") or []:
            if not isinstance(item, dict):
                continue
            when = _date_of(item.get("date"))
            label = item.get("regime")
            if when and when <= as_of and label:
                labels[when] = str(label)
        if doc.get("regime"):
            when = _date_of(doc.get("as_of")) or day
            if when <= as_of and when not in labels:
                labels[when] = str(doc["regime"])
    return [{"date": day, "regime": labels[day]} for day in sorted(labels)], basis


def regime_feed_rows(items):
    labels = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        day = _date_of(item.get("date"))
        label = item.get("regime")
        if day and label:
            labels[day] = str(label)
    return [{"date": day, "regime": labels[day]} for day in sorted(labels)]


def load_relationship_snapshots(apex_root, instrument, as_of):
    folder = Path(apex_root) / CROSS_ASSET_DIR / instrument
    rows = []
    if not folder.exists():
        return rows
    for path in sorted(folder.glob("*.json")):
        day = _date_of(path.stem)
        if day is None or day > as_of:
            continue
        doc = _read_json(path)
        if not isinstance(doc, dict) or doc.get("available") is False:
            continue
        drivers = {}
        for item in doc.get("drivers") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("driver")
            corr = _num(item.get("correlation"))
            if name and corr is not None:
                drivers[str(name)] = corr
        if drivers:
            rows.append({"date": day, "drivers": drivers, "basis": _rel(apex_root, path)})
    rows.sort(key=lambda row: row["date"])
    return rows


def relationship_feed_rows(items):
    grouped = {}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        day = _date_of(item.get("date"))
        name = item.get("driver") or "all"
        corr = _num(item.get("correlation"))
        if day is None or corr is None:
            continue
        grouped.setdefault(day, {})[str(name)] = corr
    return [
        {"date": day, "drivers": grouped[day], "basis": "series_feed"}
        for day in sorted(grouped)
    ]


def load_execution_excess(apex_root, instrument, as_of):
    """Graded slippage excess bps per date, plus the fill count on disk."""
    folder = Path(apex_root) / GRADES_DIR
    rows = []
    if folder.exists():
        for path in sorted(folder.glob("*.json")):
            day = _date_of(path.stem)
            if day is None or day > as_of:
                continue
            doc = _read_json(path)
            if not isinstance(doc, dict):
                continue
            excess = (doc.get("cost_vs_model") or {}).get("excess_bps")
            value = None
            if isinstance(excess, dict):
                value = _num(excess.get(instrument))
            elif isinstance(excess, (int, float)) and not isinstance(excess, bool):
                value = _num(excess)
            if value is not None:
                rows.append({"date": day, "excess_bps": value, "basis": _rel(apex_root, path)})
    rows.sort(key=lambda row: row["date"])

    fills = 0
    fill_dir = Path(apex_root) / FILLS_DIR
    if fill_dir.exists():
        for path in sorted(fill_dir.glob("*.jsonl")):
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                if not line.strip():
                    continue
                try:
                    doc = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(doc, dict):
                    continue
                when = _date_of(doc.get("deal_time") or doc.get("ts")) or _date_of(path.stem)
                if when and when <= as_of and doc.get("instrument") == instrument:
                    fills += 1
    return rows, fills


def count_decisions(apex_root, instrument, as_of):
    folder = Path(apex_root) / DECISION_DIR / instrument
    count = 0
    if not folder.exists():
        return 0, []
    basis = []
    for path in sorted(folder.glob("*.json")):
        day = _date_of(path.stem)
        if day is None or day > as_of:
            continue
        doc = _read_json(path)
        if not isinstance(doc, dict):
            continue
        if doc.get("as_of") and str(doc["as_of"])[:10] > as_of:
            continue
        count += 1
        basis.append(_rel(apex_root, path))
    return count, basis


def error_feed_rows(items, as_of):
    rows = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        day = _date_of(item.get("date"))
        residual = _num(item.get("residual"))
        if day is None or day > as_of or residual is None:
            continue
        rows.append({"date": day, "residual": residual})
    rows.sort(key=lambda row: row["date"])
    return rows


# ------------------------------------------------------------------- detectors


def detect_distribution_shift(bars, basis_path, spec):
    features = bar_features(bars)
    total = len(features)
    needed = 2 * spec.min_observations
    basis = [basis_path] if basis_path else []
    if total < needed:
        return _detector(
            "distribution_shift",
            "insufficient_history",
            spec.psi_threshold,
            n=total,
            basis=basis,
            reason=f"{total} bar feature rows (< {needed} required for baseline + recent)",
        )
    recent = features[-spec.recent_bars :] if total > spec.recent_bars else features
    cut = total - len(recent)
    baseline = features[max(0, cut - spec.baseline_bars) : cut]
    if len(baseline) < spec.min_observations or len(recent) < spec.min_observations:
        return _detector(
            "distribution_shift",
            "insufficient_history",
            spec.psi_threshold,
            n=total,
            basis=basis,
            reason=f"baseline {len(baseline)} / recent {len(recent)} rows (< {spec.min_observations} required each)",
        )

    per_feature = {}
    worst = None
    for name in FEATURES:
        base_vals = [row[name] for row in baseline if name in row]
        rec_vals = [row[name] for row in recent if name in row]
        if len(base_vals) < spec.min_observations or len(rec_vals) < spec.min_observations:
            per_feature[name] = {"evaluated": False, "reason": "feature unavailable in one window"}
            continue
        psi_value = psi_continuous(base_vals, rec_vals)
        ks_stat, ks_p = ks_two_sample(base_vals, rec_vals)
        per_feature[name] = {
            "evaluated": True,
            "psi": psi_value,
            "ks_stat": ks_stat,
            "ks_p": ks_p,
            "watch": psi_value is not None and psi_value >= spec.psi_watch,
            "baseline_n": len(base_vals),
            "recent_n": len(rec_vals),
        }
        if psi_value is not None and (worst is None or psi_value > worst[1]):
            worst = (name, psi_value)

    if worst is None:
        return _detector(
            "distribution_shift",
            "unavailable",
            spec.psi_threshold,
            n=total,
            basis=basis,
            reason="no bar feature could be evaluated",
        )

    value = _round(worst[1], 6)
    breached = value >= spec.psi_threshold
    detail = {
        "features": per_feature,
        "worst_feature": worst[0],
        "baseline_n": len(baseline),
        "recent_n": len(recent),
        "baseline_start": baseline[0]["date"],
        "baseline_end": baseline[-1]["date"],
        "recent_start": recent[0]["date"],
        "recent_end": recent[-1]["date"],
        "watch_threshold": spec.psi_watch,
        "metric": "psi",
    }
    return _detector(
        "distribution_shift",
        "breach" if breached else "ok",
        spec.psi_threshold,
        value=value,
        n=len(baseline) + len(recent),
        basis=basis,
        reason=f"max PSI {value} on {worst[0]} {'>=' if breached else '<'} {spec.psi_threshold}",
        detail=detail,
    )


def detect_calibration_drift(rows, spec):
    dates = sorted({row["date"] for row in rows})
    basis = [row.get("basis") for row in rows if row.get("basis")]
    if len(dates) < 2:
        return _detector(
            "calibration_drift",
            "insufficient_history",
            spec.calibration_error_threshold,
            n=len(dates),
            basis=basis,
            reason=f"{len(dates)} calibration snapshot(s); need >= 2 (baseline + current)",
        )
    ref = next(row for row in rows if row["date"] == dates[0])
    cur = next(row for row in reversed(rows) if row["date"] == dates[-1])
    common = sorted(set(ref["values"]) & set(cur["values"]))
    if not common:
        return _detector(
            "calibration_drift",
            "unavailable",
            spec.calibration_error_threshold,
            n=len(dates),
            basis=basis,
            reason="no common horizon between baseline and current calibration snapshots",
        )

    horizons = {}
    max_err = None
    max_cov = None
    for horizon in common:
        a = ref["values"][horizon]
        b = cur["values"][horizon]
        d_err = None
        if a.get("calibration_error") is not None and b.get("calibration_error") is not None:
            d_err = abs(b["calibration_error"] - a["calibration_error"])
            max_err = d_err if max_err is None else max(max_err, d_err)
        d_cov = None
        if a.get("coverage80") is not None and b.get("coverage80") is not None:
            d_cov = abs(b["coverage80"] - a["coverage80"])
            max_cov = d_cov if max_cov is None else max(max_cov, d_cov)
        horizons[horizon] = {
            "calibration_error_ref": a.get("calibration_error"),
            "calibration_error_current": b.get("calibration_error"),
            "delta_calibration_error": _round(d_err, 6),
            "coverage80_ref": a.get("coverage80"),
            "coverage80_current": b.get("coverage80"),
            "delta_coverage80": _round(d_cov, 6),
        }

    if max_err is None and max_cov is None:
        return _detector(
            "calibration_drift",
            "unavailable",
            spec.calibration_error_threshold,
            n=len(dates),
            basis=basis,
            reason="calibration snapshots carry no comparable calibration_error / coverage80",
        )

    value = _round(max_err if max_err is not None else max_cov, 6)
    err_breach = max_err is not None and max_err >= spec.calibration_error_threshold
    cov_breach = max_cov is not None and max_cov >= spec.coverage_threshold
    breached = err_breach or cov_breach
    reasons = []
    if err_breach:
        reasons.append(f"calibration_error delta {_round(max_err, 6)} >= {spec.calibration_error_threshold}")
    if cov_breach:
        reasons.append(f"coverage80 delta {_round(max_cov, 6)} >= {spec.coverage_threshold}")
    reason = "; ".join(reasons) if reasons else (
        f"max calibration_error delta {value} < {spec.calibration_error_threshold}"
    )
    detail = {
        "horizons": horizons,
        "baseline_date": dates[0],
        "current_date": dates[-1],
        "max_delta_calibration_error": _round(max_err, 6),
        "max_delta_coverage80": _round(max_cov, 6),
        "coverage_threshold": spec.coverage_threshold,
        "coverage_breached": cov_breach,
    }
    return _detector(
        "calibration_drift",
        "breach" if breached else "ok",
        spec.calibration_error_threshold,
        value=value,
        n=len(dates),
        basis=basis,
        reason=reason,
        detail=detail,
    )


def detect_regime_shift(series, basis, spec):
    total = len(series)
    if total < spec.regime_min_observations:
        return _detector(
            "regime_shift",
            "insufficient_history",
            spec.regime_threshold,
            n=total,
            basis=basis,
            reason=f"{total} regime labels (< {spec.regime_min_observations} required)",
        )
    recent = series[-spec.regime_recent :] if total > spec.regime_recent else series
    baseline = series[: total - len(recent)]
    if len(baseline) < 2 or len(recent) < 2:
        return _detector(
            "regime_shift",
            "insufficient_history",
            spec.regime_threshold,
            n=total,
            basis=basis,
            reason=f"baseline {len(baseline)} / recent {len(recent)} regime labels too short",
        )
    base_counts = {}
    for row in baseline:
        base_counts[row["regime"]] = base_counts.get(row["regime"], 0) + 1
    recent_counts = {}
    for row in recent:
        recent_counts[row["regime"]] = recent_counts.get(row["regime"], 0) + 1
    value = psi_categorical(base_counts, recent_counts)
    if value is None:
        return _detector(
            "regime_shift",
            "unavailable",
            spec.regime_threshold,
            n=total,
            basis=basis,
            reason="regime label counts unavailable",
        )
    changes = sum(1 for a, b in zip(series, series[1:]) if a["regime"] != b["regime"])
    recent_changes = sum(
        1 for a, b in zip(recent, recent[1:]) if a["regime"] != b["regime"]
    )
    breached = value >= spec.regime_threshold
    detail = {
        "baseline_counts": dict(sorted(base_counts.items())),
        "recent_counts": dict(sorted(recent_counts.items())),
        "baseline_n": len(baseline),
        "recent_n": len(recent),
        "change_frequency": _round(changes / (total - 1), 4) if total > 1 else 0.0,
        "recent_change_frequency": _round(recent_changes / (len(recent) - 1), 4)
        if len(recent) > 1
        else 0.0,
        "current_regime": series[-1]["regime"],
        "baseline_start": baseline[0]["date"],
        "recent_start": recent[0]["date"],
        "recent_end": recent[-1]["date"],
    }
    return _detector(
        "regime_shift",
        "breach" if breached else "ok",
        spec.regime_threshold,
        value=value,
        n=total,
        basis=basis,
        reason=f"regime label PSI {value} {'>=' if breached else '<'} {spec.regime_threshold}",
        detail=detail,
    )


def detect_relationship_drift(rows, spec):
    dates = sorted({row["date"] for row in rows})
    basis = [row.get("basis") for row in rows if row.get("basis")]
    if len(dates) < 2:
        return _detector(
            "relationship_drift",
            "insufficient_history",
            spec.relationship_threshold,
            n=len(dates),
            basis=basis,
            reason=f"{len(dates)} cross-asset snapshot(s); need >= 2 (baseline + current)",
        )
    ref = next(row for row in rows if row["date"] == dates[0])
    cur = next(row for row in reversed(rows) if row["date"] == dates[-1])
    common = sorted(set(ref["drivers"]) & set(cur["drivers"]))
    if not common:
        return _detector(
            "relationship_drift",
            "unavailable",
            spec.relationship_threshold,
            n=len(dates),
            basis=basis,
            reason="no common driver between baseline and current cross-asset snapshots",
        )
    drivers = {}
    worst = None
    for driver in common:
        delta = abs(cur["drivers"][driver] - ref["drivers"][driver])
        drivers[driver] = {
            "correlation_ref": _round(ref["drivers"][driver], 4),
            "correlation_current": _round(cur["drivers"][driver], 4),
            "delta": _round(delta, 6),
        }
        if worst is None or delta > worst[1]:
            worst = (driver, delta)
    value = _round(worst[1], 6)
    breached = value >= spec.relationship_threshold
    detail = {
        "drivers": drivers,
        "worst_driver": worst[0],
        "baseline_date": dates[0],
        "current_date": dates[-1],
    }
    return _detector(
        "relationship_drift",
        "breach" if breached else "ok",
        spec.relationship_threshold,
        value=value,
        n=len(dates),
        basis=basis,
        reason=f"max |delta correlation| {value} on {worst[0]} {'>=' if breached else '<'} {spec.relationship_threshold}",
        detail=detail,
    )


def detect_execution_drift(rows, fill_count, spec):
    basis = [row.get("basis") for row in rows if row.get("basis")]
    if not rows:
        status = "insufficient_history" if fill_count > 0 else "unavailable"
        reason = (
            f"{fill_count} fill(s) on or before as_of but no graded excess_bps"
            if fill_count > 0
            else "no fills / execution grades on or before as_of"
        )
        return _detector(
            "execution_drift",
            status,
            spec.execution_excess_bps_threshold,
            n=fill_count,
            basis=basis,
            reason=reason,
        )
    latest = rows[-1]
    value = _round(abs(latest["excess_bps"]), 6)
    breached = value >= spec.execution_excess_bps_threshold
    abs_values = [abs(row["excess_bps"]) for row in rows]
    detail = {
        "latest_date": latest["date"],
        "excess_bps": _round(latest["excess_bps"], 4),
        "mean_abs_excess_bps": _round(sum(abs_values) / len(abs_values), 4),
        "max_abs_excess_bps": _round(max(abs_values), 4),
        "dates": [row["date"] for row in rows],
    }
    return _detector(
        "execution_drift",
        "breach" if breached else "ok",
        spec.execution_excess_bps_threshold,
        value=value,
        n=len(rows),
        basis=basis,
        reason=f"|excess_bps| {value} {'>=' if breached else '<'} {spec.execution_excess_bps_threshold}",
        detail=detail,
    )


def detect_error_drift(rows, decisions, decision_basis, spec):
    total = len(rows)
    if total < spec.error_min_observations:
        status = "insufficient_history" if (total > 0 or decisions > 0) else "unavailable"
        reason = (
            f"{total} residual observation(s) (< {spec.error_min_observations} required); "
            f"{decisions} decision record(s), no realised outcome series"
        )
        return _detector(
            "error_drift",
            status,
            spec.error_relative_threshold,
            n=total,
            basis=decision_basis or [],
            reason=reason,
        )
    half = total // 2
    baseline = [abs(row["residual"]) for row in rows[:half]]
    recent = [abs(row["residual"]) for row in rows[half:]]
    base_mean = sum(baseline) / len(baseline)
    recent_mean = sum(recent) / len(recent)
    if base_mean <= 0.0:
        relative = 0.0 if recent_mean <= 0.0 else 1000.0
    else:
        relative = min(1000.0, (recent_mean - base_mean) / base_mean)
    value = _round(relative, 6)
    breached = value >= spec.error_relative_threshold
    detail = {
        "baseline_mean_abs_residual": _round(base_mean, 6),
        "recent_mean_abs_residual": _round(recent_mean, 6),
        "baseline_n": len(baseline),
        "recent_n": len(recent),
        "baseline_end": rows[half - 1]["date"],
        "recent_start": rows[half]["date"],
        "recent_end": rows[-1]["date"],
        "relative_change": value,
    }
    return _detector(
        "error_drift",
        "breach" if breached else "ok",
        spec.error_relative_threshold,
        value=value,
        n=total,
        basis=["series_feed"] if rows and rows[0].get("source") == "feed" else decision_basis,
        reason=f"residual mean abs relative change {value} {'>=' if breached else '<'} {spec.error_relative_threshold}",
        detail=detail,
    )


# ------------------------------------------------------------------- escalation


def escalate(detectors, spec):
    breached = [d for d in detectors if d["status"] == "breach"]
    evaluated = [d for d in detectors if d["status"] in ("ok", "breach")]
    insufficient = [d for d in detectors if d["status"] == "insufficient_history"]
    unavailable = [d for d in detectors if d["status"] == "unavailable"]
    doubled = [
        d
        for d in breached
        if d["value"] is not None and d["value"] >= spec.double_threshold_factor * d["threshold"]
    ]

    if not evaluated:
        status = "insufficient_history" if insufficient else "unavailable"
        level = None
        if insufficient:
            reason = f"no detector evaluated: {len(insufficient)} insufficient_history, {len(unavailable)} unavailable"
        else:
            reason = f"no detector evaluable: {len(unavailable)} unavailable"
    elif len(breached) >= spec.escalation_min_detectors or doubled:
        status = "drift"
        level = "alert"
        names = ", ".join(d["name"] for d in breached)
        reason = f"escalated: {len(breached)} detector(s) breached ({names})"
        if doubled and len(breached) < spec.escalation_min_detectors:
            reason += f"; {','.join(d['name'] for d in doubled)} >= {spec.double_threshold_factor}x threshold"
    elif breached:
        status = "watch"
        level = "watch"
        reason = f"1 detector breached ({breached[0]['name']} = {breached[0]['value']} >= {breached[0]['threshold']})"
    else:
        status = "ok"
        level = None
        reason = (
            f"{len(evaluated)} detector(s) evaluated, none breached; "
            f"{len(insufficient)} insufficient_history, {len(unavailable)} unavailable"
        )

    affected = []
    for d in breached:
        for comp in AFFECTED.get(d["name"], ()):
            if comp not in affected:
                affected.append(comp)
    affected.sort()
    summary = {
        "evaluated": [d["name"] for d in evaluated],
        "breached": [d["name"] for d in breached],
        "doubled": [d["name"] for d in doubled],
        "insufficient": [d["name"] for d in insufficient],
        "unavailable": [d["name"] for d in unavailable],
    }
    return status, level, affected, reason, summary


# ---------------------------------------------------------------- report build


def validate_feed(feed):
    """Return an error string for a malformed explicit feed, else None."""
    if feed is None:
        return None
    if not isinstance(feed, dict):
        return "series feed must be a JSON object"
    if not isinstance(feed.get("instrument"), str) or not feed.get("instrument").strip():
        return "series feed requires a non-empty 'instrument'"
    series = feed.get("series")
    if series is not None and not isinstance(series, dict):
        return "series feed 'series' must be an object keyed by detector name"
    return None


def _feed_items(feed, detector):
    if not isinstance(feed, dict):
        return []
    series = feed.get("series")
    if not isinstance(series, dict):
        return []
    items = series.get(detector)
    return items if isinstance(items, list) else []


def evaluate_instrument(apex_root, instrument, as_of, spec, feed=None, prior_history=None):
    root = Path(apex_root)
    prior_history = prior_history or []
    feed = feed or {}

    bars, bars_path = load_bars(root, instrument, as_of)
    detectors = []

    # 1. distribution_shift — bar feature distributions
    if not bars:
        detectors.append(
            _detector(
                "distribution_shift",
                "unavailable",
                spec.psi_threshold,
                n=0,
                reason="no daily bars on or before as_of",
            )
        )
    else:
        detectors.append(detect_distribution_shift(bars, bars_path, spec))

    # 2. calibration_drift — 06.09 snapshots (or explicit feed)
    cal_items = _feed_items(feed, "calibration_drift")
    if cal_items:
        cal_rows = calibration_feed_rows(cal_items)
    else:
        cal_rows = load_calibration_snapshots(root, instrument, as_of)
    detectors.append(detect_calibration_drift(cal_rows, spec))

    # 3. regime_shift — 06.02 regime label history (or explicit feed)
    regime_items = _feed_items(feed, "regime_shift")
    if regime_items:
        regime_series, regime_basis = regime_feed_rows(regime_items), ["series_feed"]
    else:
        regime_series, regime_basis = load_regime_series(root, instrument, as_of)
    detectors.append(detect_regime_shift(regime_series, regime_basis, spec))

    # 4. relationship_drift — 04.07 dependency snapshots (or explicit feed)
    rel_items = _feed_items(feed, "relationship_drift")
    if rel_items:
        rel_rows = relationship_feed_rows(rel_items)
    else:
        rel_rows = load_relationship_snapshots(root, instrument, as_of)
    detectors.append(detect_relationship_drift(rel_rows, spec))

    # 5. execution_drift — 08.05 grades + fills (or explicit feed)
    exec_items = _feed_items(feed, "execution_drift")
    if exec_items:
        exec_rows = []
        for item in exec_items:
            if not isinstance(item, dict):
                continue
            day = _date_of(item.get("date"))
            excess = _num(item.get("excess_bps"))
            if day and day <= as_of and excess is not None:
                exec_rows.append({"date": day, "excess_bps": excess, "basis": "series_feed"})
        exec_rows.sort(key=lambda row: row["date"])
        detectors.append(detect_execution_drift(exec_rows, len(exec_rows), spec))
    else:
        exec_rows, fill_count = load_execution_excess(root, instrument, as_of)
        detectors.append(detect_execution_drift(exec_rows, fill_count, spec))

    # 6. error_drift — realised residuals (or explicit feed)
    err_items = _feed_items(feed, "error_drift")
    if err_items:
        err_rows = error_feed_rows(err_items, as_of)
        for row in err_rows:
            row["source"] = "feed"
        decisions, decision_basis = len(err_rows), ["series_feed"]
        detectors.append(detect_error_drift(err_rows, decisions, decision_basis, spec))
    else:
        decisions, decision_basis = count_decisions(root, instrument, as_of)
        detectors.append(detect_error_drift([], decisions, decision_basis, spec))

    status, level, affected, reason, escalation = escalate(detectors, spec)
    evaluated = [d for d in detectors if d["status"] in ("ok", "breach")]
    prior_points = len(
        {
            str(row.get("as_of"))
            for row in prior_history
            if row.get("instrument") == instrument and str(row.get("as_of") or "") < as_of
        }
    )
    return {
        "instrument": instrument,
        "available": bool(evaluated),
        "status": status,
        "alert_level": level,
        "detectors": detectors,
        "affected_components": affected,
        "history_points": prior_points,
        "escalation": escalation,
        "reason": reason,
    }


def _overall_status(records):
    for status in STATUS_ORDER:
        if any(rec["status"] == status for rec in records.values()):
            return status
    return "unavailable"


def _overall_reason(records, status):
    if not records:
        return "no instruments discovered (no daily bars or calibration snapshots)"
    parts = ", ".join(f"{name}={rec['status']}" for name, rec in sorted(records.items()))
    if status == "drift":
        names = [name for name, rec in sorted(records.items()) if rec["status"] == "drift"]
        return f"drift on {', '.join(names)} ({parts})"
    if status == "watch":
        names = [name for name, rec in sorted(records.items()) if rec["status"] == "watch"]
        return f"watch on {', '.join(names)} ({parts})"
    return f"{status}: {parts}"


def _report_fingerprint(as_of, spec, records):
    payload = {
        "as_of": as_of,
        "spec": spec.digest(),
        "instruments": {
            name: {
                "status": rec["status"],
                "detectors": [
                    {
                        "name": d["name"],
                        "status": d["status"],
                        "value": d["value"],
                        "threshold": d["threshold"],
                        "breached": d["breached"],
                        "n_observations": d["n_observations"],
                    }
                    for d in rec["detectors"]
                ],
            }
            for name, rec in sorted(records.items())
        },
    }
    return sha256_hex(canonical_json(payload))[:16]


def _build_alert(as_of, instrument, rec, report_id, spec):
    breached = [d for d in rec["detectors"] if d["status"] == "breach"]
    level = rec["alert_level"]
    names = [d["name"] for d in breached]
    worst = max(breached, key=lambda d: (d["value"] or 0.0) / (d["threshold"] or 1.0))
    severity = "high" if level == "alert" else "medium"
    detail = f"{worst['name']} value {worst['value']} vs threshold {worst['threshold']}"
    alert_id = "drift-alert-" + sha256_hex(
        canonical_json(
            {
                "as_of": as_of,
                "instrument": instrument,
                "level": level,
                "detectors": names,
                "report_id": report_id,
            }
        )
    )[:16]
    return {
        "alert_id": alert_id,
        "as_of": as_of,
        "instrument": instrument,
        "kind": "drift",
        "detector": worst["name"],
        "severity": severity,
        "level": level,
        "detectors": names,
        "detector_values": [
            {
                "name": d["name"],
                "value": d["value"],
                "threshold": d["threshold"],
                "ratio": _round((d["value"] or 0.0) / d["threshold"], 4) if d["threshold"] else None,
            }
            for d in breached
        ],
        "affected_components": rec["affected_components"],
        "action": "review_retraining" if level == "alert" else "notify",
        "advisory": True,
        "basis": report_id,
        "detail": detail,
        "reason": rec["reason"],
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }


def _build_history_entry(as_of, instrument, rec, report_id):
    return {
        "entry_id": "drift-h-"
        + sha256_hex(canonical_json({"as_of": as_of, "instrument": instrument, "report_id": report_id}))[:16],
        "as_of": as_of,
        "instrument": instrument,
        "status": rec["status"],
        "alert_level": rec["alert_level"],
        "detectors": {
            d["name"]: {
                "status": d["status"],
                "value": d["value"],
                "threshold": d["threshold"],
                "breached": d["breached"],
            }
            for d in rec["detectors"]
        },
        "report_id": report_id,
        "spec": {"version": "drift_v1"},
    }


def load_history(output_root):
    path = Path(output_root) / "drift" / "history.jsonl"
    rows = []
    if not path.exists():
        return rows
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        if not line.strip():
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict):
            rows.append(doc)
    return rows


def build_drift_report(apex_root, as_of, spec=None, feed=None, out_dir=None):
    root = Path(apex_root)
    spec = spec or DriftSpec()
    as_of = str(as_of)[:10]
    feed_error = validate_feed(feed)
    if feed_error:
        raise DriftError(feed_error)
    output_root = Path(out_dir) if out_dir else root / OUTPUT_DIR
    prior_history = load_history(output_root)

    instruments = discover_instruments(root)
    if feed and isinstance(feed.get("instrument"), str):
        feed_instrument = feed["instrument"].strip().upper()
        if feed_instrument and feed_instrument not in instruments:
            instruments = sorted(instruments + [feed_instrument])

    records = {}
    for instrument in instruments:
        inst_feed = None
        if feed and str(feed.get("instrument")).strip().upper() == instrument:
            inst_feed = feed
        records[instrument] = evaluate_instrument(
            root,
            instrument,
            as_of,
            spec,
            feed=inst_feed,
            prior_history=prior_history,
        )

    report_id = "drift-" + _report_fingerprint(as_of, spec, records)
    alerts = []
    history_entries = []
    flat_detectors = []
    affected = []
    history_points = {}
    for instrument in sorted(records):
        rec = records[instrument]
        history_points[instrument] = rec["history_points"]
        for comp in rec["affected_components"]:
            if comp not in affected:
                affected.append(comp)
        for d in rec["detectors"]:
            flat_detectors.append(
                {
                    "instrument": instrument,
                    "name": d["name"],
                    "status": d["status"],
                    "value": d["value"],
                    "threshold": d["threshold"],
                    "breached": d["breached"],
                    "n_observations": d["n_observations"],
                }
            )
        if rec["alert_level"]:
            alerts.append(_build_alert(as_of, instrument, rec, report_id, spec))
        history_entries.append(_build_history_entry(as_of, instrument, rec, report_id))

    status = _overall_status(records)
    overall_available = any(rec["available"] for rec in records.values())
    report = {
        "report_id": report_id,
        "as_of": as_of,
        "available": overall_available,
        "status": status,
        "instruments": records,
        "detectors": flat_detectors,
        "affected_components": sorted(affected),
        "history_points": history_points,
        "reason": _overall_reason(records, status),
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
    return {
        "report": report,
        "report_id": report_id,
        "status": status,
        "as_of": as_of,
        "alerts": alerts,
        "history": history_entries,
        "instruments": sorted(records),
    }


# ---------------------------------------------------------------------- writing


def write_drift(apex_root, outcome, out_dir=None):
    """Write the day report, day alerts (only when alerts exist) and append history."""
    base = Path(out_dir) if out_dir else Path(apex_root) / OUTPUT_DIR
    drift_dir = base / "drift"
    alerts_dir = base / "alerts"
    drift_dir.mkdir(parents=True, exist_ok=True)

    report = validate(stamp(outcome["report"], DRIFT_REPORT))
    report_path = drift_dir / f"{outcome['as_of']}.json"
    report_changed = _read_json(report_path) != report
    if report_changed:
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    alerts = [validate(stamp(alert, DRIFT_ALERT)) for alert in outcome.get("alerts") or []]
    alerts_path = alerts_dir / f"{outcome['as_of']}.jsonl"
    alerts_written = False
    alerts_duplicate = False
    if alerts:
        alerts_dir.mkdir(parents=True, exist_ok=True)
        text = "\n".join(json.dumps(alert, ensure_ascii=False) for alert in alerts) + "\n"
        existing = None
        if alerts_path.exists():
            try:
                existing = alerts_path.read_text(encoding="utf-8")
            except OSError:
                existing = None
        if existing == text:
            alerts_duplicate = True
        else:
            alerts_path.write_text(text, encoding="utf-8")
            alerts_written = True

    history_path = drift_dir / "history.jsonl"
    existing_rows = load_history(base)
    seen_ids = {row.get("entry_id") for row in existing_rows}
    appended = 0
    skipped = 0
    lines = []
    for entry in outcome.get("history") or []:
        stamped = validate(stamp(entry, DRIFT_HISTORY))
        if stamped["entry_id"] in seen_ids:
            skipped += 1
            continue
        seen_ids.add(stamped["entry_id"])
        lines.append(json.dumps(stamped, ensure_ascii=False))
        appended += 1
    if lines:
        with history_path.open("a", encoding="utf-8") as handle:
            for line in lines:
                handle.write(line + "\n")

    return {
        "report": {
            "path": str(report_path),
            "written": report_changed,
            "duplicate": not report_changed,
        },
        "alerts": {
            "count": len(alerts),
            "path": str(alerts_path) if alerts else None,
            "written": alerts_written,
            "duplicate": alerts_duplicate,
        },
        "history": {
            "path": str(history_path),
            "appended": appended,
            "skipped": skipped,
        },
        "written": report_changed or alerts_written or appended > 0,
    }


# ---------------------------------------------------------------------- default


def default_as_of(apex_root, today=None):
    """Latest real data date on disk on or before today (no wall clock in a detector)."""
    root = Path(apex_root)
    today = str(today or _date.today().isoformat())[:10]
    candidates = []
    for instrument in discover_instruments(root):
        bars, _ = load_bars(root, instrument, "9999-12-31")
        if bars:
            day = _date_of(bars[-1].get("time"))
            if day and day <= today:
                candidates.append(day)
    for rel in (CALIBRATION_DIR, REGIME_DIR, CHANGEPOINT_DIR, CROSS_ASSET_DIR):
        base = root / rel
        if not base.exists():
            continue
        for path in base.rglob("*.json"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)
    for rel in (DECISION_DIR, GRADES_DIR):
        base = root / rel
        if not base.exists():
            continue
        for path in base.rglob("*.json"):
            day = _date_of(path.stem)
            if day and day <= today:
                candidates.append(day)
    return max(candidates) if candidates else today
