"""Signal fusion aur redundancy filter — 07.03.

Contract: apex/07_strategy/03_signal_fusion/CONTEXT.md

Sirf 07.02 ke `validated` signals fusion mein aate hain. Ek hi instrument x horizon ke
signals ki daily signal series ka pairwise correlation nikala jata hai; |r| >= threshold
wale signals ek cluster (ek hi bet) hain aur ek hi vote dete hain. Composite score
cluster weights (evidence se, capped) x cluster vote ka sum hai; opposing share aur
conflict flag record mein rehte hain. Koi validated signal nahi to record `available:
false`, `status: "no_validated_signals"` keh deta hai — guess nahi.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

try:
    from research_protocol import (
        LONG as _LONG,
        NONE as _NONE,
        SHORT as _SHORT,
        rows_from_bars,
        signal_directions as _signal_directions,
    )
except Exception:  # pragma: no cover - bootstrap missing in a bare import
    _LONG, _SHORT, _NONE = "long", "short", "none"
    rows_from_bars = None
    _signal_directions = None

VALIDATED = "validated"
REJECTED = "rejected"
THIN = "thin"
UNAVAILABLE = "unavailable"
VERDICTS = (VALIDATED, REJECTED, THIN, UNAVAILABLE)

RULES = ("momentum_persistence", "trend_continuation", "reversal")
DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63}

DIRECTION_ALIASES = {
    "long": "long",
    "long_only": "long",
    "up": "long",
    "bullish": "long",
    "short": "short",
    "short_only": "short",
    "down": "short",
    "bearish": "short",
    "both": "both",
    "two_sided": "both",
    "two-sided": "both",
    "either": "both",
    "long_short": "both",
    "any": "both",
}

SIGNAL_MAP = {_LONG: 1, _SHORT: -1, _NONE: 0, "long": 1, "short": -1, "none": 0}

SPILLOVER_NODES = {"XAUUSD": "GOLD"}

FIXTURES = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}


@dataclass(frozen=True)
class FusionSpec:
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    correlation_threshold: float = 0.7
    corr_lookback_bars: int = 252
    min_corr_observations: int = 60
    min_nonzero_signals: int = 10
    max_weight: float = 0.5
    conflict_share_threshold: float = 0.4
    flat_score_threshold: float = 0.1
    min_bars: int = 320

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "correlation_threshold": self.correlation_threshold,
            "corr_lookback_bars": self.corr_lookback_bars,
            "min_corr_observations": self.min_corr_observations,
            "min_nonzero_signals": self.min_nonzero_signals,
            "max_weight": self.max_weight,
            "conflict_share_threshold": self.conflict_share_threshold,
            "flat_score_threshold": self.flat_score_threshold,
            "min_bars": self.min_bars,
            "weight_basis": "max(0, validation net_sharpe_annualised); cluster evidence = mean of active members",
            "direction_basis": "rule signal_at on daily bars up to as_of; single-sided hypotheses fall back to fixed side",
            "redundancy_basis": "pairwise Pearson correlation of daily signal series (-1/0/+1), lookback window ending as_of; |r| >= threshold -> same cluster",
            "weight_rule": "cluster weight proportional to cluster evidence, capped at max_weight (>=2 clusters), sum = 1",
            "conflict_rule": "conflict when opposing_share >= conflict_share_threshold -> direction flat",
            "flat_rule": "direction flat when |score| < flat_score_threshold or conflict",
        }


LIMITS = {
    "validated_only": "sirf verdict == validated signals fusion mein; rejected/thin/unavailable counts mein",
    "not_a_forecast": "composite ek weighted vote hai validated signals ka; naya signal ya probability nahi",
    "no_horizon_merge": "har horizon ka apna composite; koi overall merged score nahi",
    "redundancy_within_horizon": "clustering ek hi instrument x horizon ke andar; cross-instrument overlap cross-asset/spillover context mein",
    "signal_series_daily": "daily bars se signal series (06.04 rule engine); intraday signal series maujood nahi",
    "evidence_is_sharpe": "evidence = OOS net Sharpe (annualised) validation record se; sample chhota ho to validation ne validated nahi kaha hoga",
    "context_only": "cross-asset, spillover, timeframe aur regime sirf context hain — composite mein vote nahi dalte",
    "no_fills": "live fills / track record nahi; evidence walk-forward daily bars se",
}


def _rel(path, root):
    try:
        return str(Path(path).relative_to(Path(root))).replace("\\", "/")
    except ValueError:
        return str(path)


def latest_dated(folder, as_of):
    """(date, record) of the newest record dated on or before `as_of`."""
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = [p for p in sorted(folder.glob("*.json")) if p.stem <= str(as_of)]
    if not dated:
        return None, None
    path = dated[-1]
    try:
        return path.stem, json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return path.stem, None


def load_validations(root, as_of):
    """Latest validation file per hypothesis, dated on or before `as_of`."""
    base = Path(root) / "07_strategy" / "02_research_protocol" / "validation"
    out = []
    if not base.exists():
        return out
    for hyp_dir in sorted(base.iterdir()):
        if not hyp_dir.is_dir():
            continue
        dated = [p for p in sorted(hyp_dir.glob("*.json")) if p.stem <= str(as_of)]
        if not dated:
            continue
        path = dated[-1]
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"path": path, "date": path.stem, "record": record})
    return out


def load_bars(root, instrument, as_of):
    fixture = FIXTURES.get(instrument)
    if not fixture:
        return []
    path = Path(root) / "tests" / "fixtures" / f"{fixture}.json"
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    bars = payload.get("bars", []) if isinstance(payload, dict) else payload
    if rows_from_bars is None:
        return []
    return rows_from_bars(bars, as_of)


def signal_series(rows, rule):
    """Daily signal series {-1, 0, +1} from the 06.04 rule engine (online per bar)."""
    if _signal_directions is None or rule not in RULES or not rows:
        return None
    raw = _signal_directions(rows, rule)
    return [SIGNAL_MAP.get(value, 0) for value in raw]


def _evidence(record):
    metrics = record.get("metrics") or {}
    value = metrics.get("net_sharpe_annualised")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(number) or math.isinf(number):
        return 0.0
    return max(number, 0.0)


def _oos(record):
    metrics = record.get("metrics") or {}
    keys = ("n", "effective_n", "mean_net_pct", "hit_rate_net", "net_sharpe_annualised")
    return {key: metrics.get(key) for key in keys}


def _side(direction_spec):
    return DIRECTION_ALIASES.get(str(direction_spec or "two_sided").lower(), "both")


def classify_signal(entry, rows, horizon, spec, series=None):
    """Ek validated validation record -> candidate signal (direction, evidence, series)."""
    record = entry["record"]
    hypothesis = record.get("hypothesis") or {}
    hid = record.get("hypothesis_id") or entry["path"].parent.name
    rule = hypothesis.get("rule")
    direction_spec = str(hypothesis.get("direction") or "two_sided")
    side = _side(direction_spec)

    if series is None and rows and len(rows) >= spec.min_bars:
        series = signal_series(rows, rule)
    has_series = isinstance(series, list) and len(series) > 0

    if has_series:
        raw = series[-1]
        reason = "signal_at_as_of" if raw != 0 else "rule_inactive_at_as_of"
        current = raw
        if side == "long" and current == -1:
            current = 0
            reason = "filtered_by_direction"
        elif side == "short" and current == 1:
            current = 0
            reason = "filtered_by_direction"
    elif side == "long":
        current, reason = 1, "fixed_direction_no_rule_series"
    elif side == "short":
        current, reason = -1, "fixed_direction_no_rule_series"
    else:
        current, reason = 0, "no_executable_rule"

    return {
        "hypothesis_id": hid,
        "horizon": horizon,
        "rule": rule,
        "direction_spec": direction_spec,
        "side": side,
        "evidence": _evidence(record),
        "series": series if has_series else None,
        "current_direction": current,
        "direction": "up" if current > 0 else ("down" if current < 0 else "flat"),
        "status": "active" if current != 0 else "inactive",
        "reason": reason,
        "validation_as_of": entry["date"],
        "oos": _oos(record),
    }


def _pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return None, n
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    syy = sum((y - mean_y) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None, n
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return sxy / math.sqrt(sxx * syy), n


def _tail(series, lookback):
    return series[-lookback:] if len(series) > lookback else list(series)


def _pair_correlation(series_a, series_b, spec):
    if series_a is None or series_b is None:
        return None, 0, False, "series_unavailable"
    a = _tail(series_a, spec.corr_lookback_bars)
    b = _tail(series_b, spec.corr_lookback_bars)
    m = min(len(a), len(b))
    a, b = a[-m:], b[-m:]
    if m < spec.min_corr_observations:
        return None, m, False, "bars_short"
    nz_a = sum(1 for x in a if x != 0)
    nz_b = sum(1 for x in b if x != 0)
    if min(nz_a, nz_b) < spec.min_nonzero_signals:
        return None, m, False, "insufficient_series"
    corr, n = _pearson(a, b)
    if corr is None:
        return None, n, False, "zero_variance"
    return corr, n, True, None


def cluster_signals(candidates, spec):
    """Union-find over |corr| >= threshold. Returns (clusters, pairs, unverified)."""
    ordered = sorted(candidates, key=lambda c: c["hypothesis_id"])
    parent = {c["hypothesis_id"]: c["hypothesis_id"] for c in ordered}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    pair_raw = []
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            a, b = ordered[i], ordered[j]
            corr, n_obs, ok, why = _pair_correlation(a["series"], b["series"], spec)
            merged = ok and abs(corr) >= spec.correlation_threshold
            if merged:
                union(a["hypothesis_id"], b["hypothesis_id"])
            pair_raw.append((a, b, corr, n_obs, ok, why, merged))

    groups = {}
    for c in ordered:
        groups.setdefault(find(c["hypothesis_id"]), []).append(c)
    clusters = list(groups.values())

    pairs = []
    unverified = []
    for a, b, corr, n_obs, ok, why, merged in pair_raw:
        pair = {
            "horizon": a["horizon"],
            "a": a["hypothesis_id"],
            "b": b["hypothesis_id"],
            "correlation": round(corr, 4) if corr is not None else None,
            "observations": n_obs,
            "available": ok,
            "reason": why,
            "same_cluster": find(a["hypothesis_id"]) == find(b["hypothesis_id"]),
        }
        pairs.append(pair)
        if not ok:
            unverified.append({"horizon": a["horizon"], "a": a["hypothesis_id"], "b": b["hypothesis_id"], "reason": why})
    return clusters, pairs, unverified


def _proportional(values):
    total = sum(values)
    if total > 0:
        return [v / total for v in values]
    if not values:
        return []
    return [1.0 / len(values)] * len(values)


def _cap_weights(weights, cap):
    """Water-filling cap: no weight above cap when there are at least two."""
    n = len(weights)
    if n == 0:
        return []
    if n == 1:
        return [1.0]
    out = [0.0] * n
    free = list(range(n))
    remaining = 1.0
    while free:
        mass = sum(weights[i] for i in free)
        if mass <= 0:
            share = remaining / len(free)
            for i in free:
                out[i] = share
            break
        capped_any = False
        for i in list(free):
            proposed = remaining * weights[i] / mass
            if proposed > cap + 1e-12:
                out[i] = cap
                remaining -= cap
                free.remove(i)
                capped_any = True
        if not capped_any:
            for i in free:
                out[i] = remaining * weights[i] / mass
            free = []
    return out


def _round_to_total(weights, total, cap=None):
    if not weights:
        return []
    rounded = [round(w, 4) for w in weights]
    residual = round(total - sum(rounded), 4)
    if residual:
        order = sorted(range(len(rounded)), key=lambda k: rounded[k], reverse=True)
        for i in order:
            if cap is not None and rounded[i] + residual > cap + 1e-9:
                continue
            rounded[i] = round(rounded[i] + residual, 4)
            break
        else:
            rounded[order[0]] = round(rounded[order[0]] + residual, 4)
    return rounded


def _empty_horizon(reason):
    return {
        "available": False,
        "status": "no_validated_signals",
        "reason": reason,
        "validated_n": 0,
        "active_n": 0,
        "effective_signals": 0,
        "direction": "flat",
        "score": 0.0,
        "conflict": False,
        "opposing_share": 0.0,
        "weights_sum": 0.0,
        "clusters": [],
        "contributing_signals": [],
    }


def fuse_horizon(candidates, spec):
    """One horizon's composite from its validated signals."""
    if not candidates:
        return _empty_horizon("no validated signal in this horizon"), [], []

    clusters, pairs, unverified = cluster_signals(candidates, spec)
    active_ids = {c["hypothesis_id"] for c in candidates if c["current_direction"] != 0}
    active_clusters = [
        members
        for members in clusters
        if any(m["hypothesis_id"] in active_ids for m in members)
    ]
    active_n = len(active_ids)

    if not active_clusters:
        state = _empty_horizon("validated signals exist but none is active at as_of")
        state["status"] = "no_active_signal"
        state["available"] = True
        state["validated_n"] = len(candidates)
        state["weights_sum"] = 0.0
        state["clusters"] = [
            {
                "cluster_id": f"c{index + 1}",
                "members": sorted(m["hypothesis_id"] for m in members),
                "active_members": [],
                "size": len(members),
                "vote": 0.0,
                "evidence": round(sum(m["evidence"] for m in members) / len(members), 4),
                "weight": 0.0,
                "direction": "flat",
                "capped": False,
            }
            for index, members in enumerate(clusters)
        ]
        return state, pairs, unverified

    cluster_evidence = []
    cluster_votes = []
    cluster_members = []
    cluster_all_members = []
    for members in active_clusters:
        active = [m for m in members if m["hypothesis_id"] in active_ids]
        within = _proportional([m["evidence"] for m in active])
        vote = sum(w * (1 if m["current_direction"] > 0 else -1) for w, m in zip(within, active))
        cluster_votes.append(vote)
        cluster_evidence.append(sum(m["evidence"] for m in active) / len(active))
        cluster_members.append(active)
        cluster_all_members.append(members)

    raw_weights = _cap_weights(_proportional(cluster_evidence), spec.max_weight)
    cap_binding = len(raw_weights) > 1 and max(raw_weights) >= spec.max_weight - 1e-12
    cluster_weights = _round_to_total(raw_weights, 1.0, cap=spec.max_weight if len(raw_weights) > 1 else None)

    score = round(sum(w * v for w, v in zip(cluster_weights, cluster_votes)), 4)
    positive_w = round(sum(w for w, v in zip(cluster_weights, cluster_votes) if v > 0), 4)
    negative_w = round(sum(w for w, v in zip(cluster_weights, cluster_votes) if v < 0), 4)
    if score > 0:
        opposing = negative_w
    elif score < 0:
        opposing = positive_w
    else:
        opposing = max(positive_w, negative_w)
    opposing = round(opposing, 4)
    conflict = opposing >= spec.conflict_share_threshold - 1e-12
    flat = conflict or abs(score) < spec.flat_score_threshold

    clusters_out = []
    contributing = []
    for index, (members, everything, vote, evidence, weight) in enumerate(
        zip(cluster_members, cluster_all_members, cluster_votes, cluster_evidence, cluster_weights)
    ):
        cluster_id = f"c{index + 1}"
        within = _proportional([m["evidence"] for m in members])
        signal_weights = _round_to_total([weight * share for share in within], weight)
        clusters_out.append(
            {
                "cluster_id": cluster_id,
                "members": sorted(m["hypothesis_id"] for m in everything),
                "active_members": sorted(m["hypothesis_id"] for m in members),
                "size": len(everything),
                "vote": round(vote, 4),
                "evidence": round(evidence, 4),
                "weight": weight,
                "direction": "up" if vote > 0 else ("down" if vote < 0 else "flat"),
                "capped": cap_binding,
            }
        )
        for m, signal_weight in zip(members, signal_weights):
            contributing.append(
                {
                    "hypothesis_id": m["hypothesis_id"],
                    "rule": m["rule"],
                    "direction": "up" if m["current_direction"] > 0 else "down",
                    "evidence": round(m["evidence"], 4),
                    "weight": signal_weight,
                    "cluster_id": cluster_id,
                }
            )

    if conflict:
        direction = "flat"
        status = "composite_flat"
        reason = f"conflict: opposing share {opposing} >= {spec.conflict_share_threshold}"
    elif flat:
        direction = "flat"
        status = "composite_flat"
        reason = f"score {score} below flat threshold {spec.flat_score_threshold}"
    else:
        direction = "up" if score > 0 else "down"
        status = "composite_signal"
        reason = f"composite of {len(clusters_out)} effective signal(s) from {len(candidates)} validated"

    state = {
        "available": True,
        "status": status,
        "reason": reason,
        "validated_n": len(candidates),
        "active_n": active_n,
        "effective_signals": len(clusters_out),
        "direction": direction,
        "score": score,
        "conflict": conflict,
        "opposing_share": opposing,
        "weights_sum": round(sum(item["weight"] for item in contributing), 4),
        "clusters": clusters_out,
        "contributing_signals": contributing,
    }
    return state, pairs, unverified


def _signal_summary(candidate):
    keys = (
        "hypothesis_id",
        "horizon",
        "rule",
        "direction_spec",
        "evidence",
        "current_direction",
        "direction",
        "status",
        "reason",
        "validation_as_of",
        "oos",
    )
    return {key: candidate[key] for key in keys}


def _resolve_horizon(horizon, spec):
    if horizon in spec.horizons:
        return horizon
    if isinstance(horizon, str):
        for name in spec.horizons:
            if name.lower() == horizon.strip().lower():
                return name
    return None


def fuse_instrument(instrument, validations, rows, as_of, spec=None, series_override=None):
    """Validated signals of one instrument -> fused view fields (no disk context)."""
    spec = spec or FusionSpec()
    series_override = series_override or {}
    instrument_records = [
        entry
        for entry in validations
        if str((entry["record"].get("instrument") or "")).upper() == str(instrument).upper()
    ]

    counts = {"records": len(instrument_records), "validated": 0, "rejected": 0, "thin": 0, "unavailable": 0}
    counts_by_horizon = {name: {"validated": 0, "rejected": 0, "thin": 0, "unavailable": 0} for name in spec.horizons}
    as_of_dates = [entry["date"] for entry in instrument_records]
    counts["as_of"] = max(as_of_dates) if as_of_dates else None
    counts["by_horizon"] = counts_by_horizon

    candidates = []
    for entry in instrument_records:
        record = entry["record"]
        verdict = record.get("verdict")
        if verdict not in VERDICTS:
            continue
        horizon = _resolve_horizon(record.get("horizon"), spec)
        if horizon and verdict in counts_by_horizon[horizon]:
            counts_by_horizon[horizon][verdict] += 1
        counts[verdict] += 1
        if verdict != VALIDATED or horizon is None:
            continue
        hid = record.get("hypothesis_id") or entry["path"].parent.name
        series = series_override.get(hid)
        candidate = classify_signal(entry, rows, horizon, spec, series=series)
        candidates.append(candidate)

    horizons_out = {}
    all_pairs = []
    all_unverified = []
    all_clusters = []
    for name in spec.horizons:
        in_horizon = [c for c in candidates if c["horizon"] == name]
        state, pairs, unverified = fuse_horizon(in_horizon, spec)
        horizons_out[name] = state
        all_pairs.extend(pairs)
        all_unverified.extend(unverified)
        for cluster in state["clusters"]:
            all_clusters.append({"horizon": name, **cluster})

    validated_total = counts["validated"]
    statuses = [h["status"] for h in horizons_out.values()]
    if validated_total == 0:
        top_status = "no_validated_signals"
        available = False
        reason = f"no validated signals at or before {as_of} ({counts['records']} validation records: {counts['rejected']} rejected, {counts['thin']} thin, {counts['unavailable']} unavailable)"
    elif any(s == "composite_signal" for s in statuses):
        top_status = "composite_signal"
        available = True
        reason = "at least one horizon has a directional composite"
    elif any(s == "composite_flat" for s in statuses):
        top_status = "composite_flat"
        available = True
        reason = "validated signals exist but every horizon composite is flat"
    else:
        top_status = "no_active_signal"
        available = True
        reason = "validated signals exist but none is active at as_of"

    return {
        "instrument": instrument,
        "as_of": as_of,
        "available": available,
        "status": top_status,
        "reason": reason,
        "validation_counts": counts,
        "horizons": horizons_out,
        "signals": [_signal_summary(c) for c in candidates],
        "redundancy": {
            "method": "pearson_signal_series_abs_corr_union_find",
            "correlation_threshold": spec.correlation_threshold,
            "lookback_bars": spec.corr_lookback_bars,
            "min_corr_observations": spec.min_corr_observations,
            "min_nonzero_signals": spec.min_nonzero_signals,
            "pairs": all_pairs,
            "unverified_pairs": all_unverified,
            "clusters": all_clusters,
        },
    }


def _context_cross_asset(root, instrument, as_of):
    folder = Path(root) / "04_rates" / "07_cross_asset" / "dependency" / instrument
    day, record = latest_dated(folder, as_of)
    if record is None:
        return {
            "available": False,
            "record": None,
            "as_of": None,
            "reason": f"no cross-asset dependency record for {instrument} at or before {as_of}",
        }
    drivers = []
    for item in record.get("drivers") or []:
        if not isinstance(item, dict) or not item.get("available", False):
            continue
        drivers.append(
            {
                "driver": item.get("driver"),
                "correlation": item.get("correlation"),
                "label": item.get("label"),
            }
        )
    return {
        "available": bool(record.get("available", True)),
        "record": _rel(folder / f"{day}.json", root),
        "as_of": record.get("as_of") or day,
        "reason": None,
        "usable_drivers": record.get("usable_drivers"),
        "drivers": drivers,
    }


def _context_spillover(root, instrument, as_of):
    folder = Path(root) / "05_positioning" / "09_contagion_spillover" / "spillover"
    node = SPILLOVER_NODES.get(instrument, instrument)
    day, record = latest_dated(folder, as_of)
    if record is None:
        return {
            "available": False,
            "record": None,
            "as_of": None,
            "reason": f"no spillover record at or before {as_of}",
        }
    links = []
    for item in record.get("links") or []:
        if not isinstance(item, dict) or not item.get("available", True):
            continue
        if item.get("source") == node or item.get("target") == node:
            links.append(
                {
                    "source": item.get("source"),
                    "target": item.get("target"),
                    "shock_beta": item.get("shock_beta"),
                    "label": item.get("label"),
                }
            )
    return {
        "available": bool(record.get("available", True)),
        "record": _rel(folder / f"{day}.json", root),
        "as_of": record.get("as_of") or day,
        "reason": None,
        "node": node,
        "node_present": node in (record.get("nodes") or []),
        "links": links,
    }


def _context_timeframe(root, instrument, as_of):
    folder = Path(root) / "06_forecasting" / "01_multi_timeframe" / "state" / instrument
    day, record = latest_dated(folder, as_of)
    if record is None:
        return {
            "available": False,
            "record": None,
            "as_of": None,
            "reason": f"no multi-timeframe state record for {instrument} at or before {as_of}",
        }
    horizons = {}
    for name, item in (record.get("horizons") or {}).items():
        if not isinstance(item, dict) or not item.get("available", True):
            continue
        horizons[name] = {
            "label": item.get("label"),
            "return_pct": item.get("return_pct"),
            "z": item.get("z"),
            "days": item.get("days"),
        }
    return {
        "available": bool(record.get("available", True)),
        "record": _rel(folder / f"{day}.json", root),
        "as_of": record.get("as_of") or day,
        "reason": None,
        "horizons": horizons,
    }


def _context_regime(root, instrument, as_of):
    folder = Path(root) / "06_forecasting" / "02_market_regime" / "regime" / instrument
    day, record = latest_dated(folder, as_of)
    if record is None:
        return {
            "available": False,
            "record": None,
            "as_of": None,
            "reason": f"no market regime record for {instrument} at or before {as_of}",
        }
    return {
        "available": bool(record.get("available", True)),
        "record": _rel(folder / f"{day}.json", root),
        "as_of": record.get("as_of") or day,
        "reason": None,
        "regime": record.get("regime"),
        "trend": record.get("trend"),
        "vol_regime": record.get("vol_regime"),
        "features": record.get("features"),
    }


def context_state(root, instrument, as_of):
    return {
        "cross_asset": _context_cross_asset(root, instrument, as_of),
        "spillover": _context_spillover(root, instrument, as_of),
        "timeframe": _context_timeframe(root, instrument, as_of),
        "regime": _context_regime(root, instrument, as_of),
    }


def fusion_state(root, instrument, as_of, spec=None):
    """Full fused view record body for one instrument at `as_of`."""
    root = Path(root)
    spec = spec or FusionSpec()
    as_of = str(as_of)
    validations = load_validations(root, as_of)
    rows = load_bars(root, instrument, as_of)
    body = fuse_instrument(instrument, validations, rows, as_of, spec=spec)

    context = context_state(root, instrument, as_of)
    validation_dir = root / "07_strategy" / "02_research_protocol" / "validation"
    inputs = [
        {
            "kind": "validation",
            "path": _rel(validation_dir, root),
            "as_of": body["validation_counts"]["as_of"],
            "available": body["validation_counts"]["records"] > 0,
            "note": f"{body['validation_counts']['records']} record(s) for {instrument}",
        }
    ]
    for kind in ("cross_asset", "spillover", "timeframe", "regime"):
        item = context[kind]
        inputs.append(
            {
                "kind": kind,
                "path": item.get("record"),
                "as_of": item.get("as_of"),
                "available": bool(item.get("available")),
                "note": item.get("reason"),
            }
        )
    body["inputs"] = inputs
    body["context"] = context
    body["spec"] = spec.to_dict()
    body["limits"] = dict(LIMITS)
    return body
