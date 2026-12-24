"""Structural break detection: mean aur variance CUSUM, persistence ke saath.

Contract: apex/06_forecasting/03_change_point/CONTEXT.md

Sawal: kya is instrument ka data-generating process badla hai — aur kya woh badlav
**persistent** hai ya sirf ek din ka spike? Do alag tests, dono Brownian-bridge CUSUM:

    mean CUSUM      returns ka standardized bridge, krit = 1.358 (5%)
    variance CUSUM  squared deviations ka kurtosis-adjusted bridge (ICSS), wahi krit

Candidate split window ka argmax hota hai (in-sample). Is liye ek persistence test lazmi
hai: post-break segment ke non-overlapping blocks ek hi taraf hon, aur sab se bari post
observation drop karne ke baad bhi effect bache. Sirf tab break "active" hai — aur sirf
tab `affected_models` bharti hai.

Sab kuch online hai: index i ka test sirf returns[:i + 1] dekhta hai.
"""

from __future__ import annotations

import json
import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

MEAN = "mean"
VARIANCE = "variance"

PERSISTENT = "persistent"
TRANSIENT = "transient"
INSUFFICIENT = "insufficient"

PERSISTENT_BREAK = "persistent_break"
HISTORICAL_BREAK = "historical_break"
TRANSIENT_SPIKE = "transient_spike"
NO_BREAK = "no_break"

TRADING_DAYS = 252


@dataclass(frozen=True)
class ChangePointSpec:
    window: int = 252
    min_segment: int = 21
    threshold: float = 1.358
    persistence_blocks: int = 3
    min_block: int = 7
    robust_drop_fraction: float = 0.5
    recent_bars: int = 42
    min_bars: int = 300
    calibration_trials: int = 200
    calibration_seed: int = 20261224
    delay_mean_shift_sd: float = 0.25
    delay_variance_ratio: float = 1.5
    delay_horizon: int = 126

    def to_dict(self):
        return {
            "window": self.window,
            "min_segment": self.min_segment,
            "threshold": self.threshold,
            "threshold_note": "Brownian bridge / Kolmogorov 5% critical value (1.358)",
            "persistence_blocks": self.persistence_blocks,
            "min_block": self.min_block,
            "robust_drop_fraction": self.robust_drop_fraction,
            "recent_bars": self.recent_bars,
            "min_bars": self.min_bars,
            "calibration_trials": self.calibration_trials,
            "calibration_seed": self.calibration_seed,
            "delay_mean_shift_sd": self.delay_mean_shift_sd,
            "delay_variance_ratio": self.delay_variance_ratio,
            "delay_horizon": self.delay_horizon,
        }


MODEL_CATALOGUE = {
    MEAN: (
        {
            "model": "trend_momentum",
            "component": "06_forecasting/04_trend_momentum",
            "action": "re-estimate signal frequencies on post-break sample",
            "why": "hit rates aur edge pre-break drift par naape gaye hain",
        },
        {
            "model": "multi_timeframe",
            "component": "06_forecasting/01_multi_timeframe",
            "action": "recompute horizon returns from post-break window",
            "why": "horizon return aur vol-scaled z window mean shift ko mila rahe hain",
        },
        {
            "model": "market_regime",
            "component": "06_forecasting/02_market_regime",
            "action": "treat trend axis as unstable",
            "why": "efficiency ratio ka window do drift regimes mila raha hai",
        },
        {
            "model": "calibration",
            "component": "06_forecasting/09_calibration",
            "action": "suspend calibration until post-break sample is rebuilt",
            "why": "calibrated probabilities purane drift par fit hain",
        },
    ),
    VARIANCE: (
        {
            "model": "volatility",
            "component": "04_rates/06_volatility",
            "action": "re-estimate realized vol windows",
            "why": "vol level shift ho gaya; purana history doosri distribution ka hai",
        },
        {
            "model": "market_regime",
            "component": "06_forecasting/02_market_regime",
            "action": "recompute vol quantile bands on post-break sample",
            "why": "vol bands pre-break series ke quantiles hain",
        },
        {
            "model": "calibration",
            "component": "06_forecasting/09_calibration",
            "action": "recalibrate interval widths",
            "why": "forecast error variance badal gaya",
        },
        {
            "model": "trend_momentum",
            "component": "06_forecasting/04_trend_momentum",
            "action": "downweight regime-conditioned evidence",
            "why": "jis risk regime par evidence condition hua woh badal gaya",
        },
    ),
}


def closes(bars):
    rows = []
    for bar in bars:
        close = bar.get("close")
        day = str(bar.get("time", ""))[:10]
        if close is not None and day and float(close) > 0:
            rows.append((day, float(close)))
    return sorted(rows)


def returns_from_bars(bars, as_of=None):
    """Daily log returns (date, r) — `as_of` ke baad ke bars drop ho jate hain."""
    cutoff = str(as_of)[:10] if as_of else None
    rows = closes(bars)
    if cutoff:
        rows = [row for row in rows if row[0] <= cutoff]
    out = []
    for index in range(1, len(rows)):
        day, price = rows[index]
        previous = rows[index - 1][1]
        if price > 0 and previous > 0:
            out.append((day, math.log(price / previous)))
    return out


def _mean(values):
    return math.fsum(values) / len(values)


def _variance(values):
    n = len(values)
    if n < 2:
        return 0.0
    mean = _mean(values)
    return math.fsum((value - mean) ** 2 for value in values) / (n - 1)


def mean_cusum(values, min_segment):
    """Brownian-bridge CUSUM on standardized levels (Brown-Durbin-Evans style)."""
    n = len(values)
    if n < 2 * min_segment:
        return None
    mean = _mean(values)
    sd = math.sqrt(_variance(values))
    if sd == 0:
        return None
    running = 0.0
    best_stat = 0.0
    best_split = None
    for k in range(1, n - min_segment + 1):
        running += values[k - 1] - mean
        if k < min_segment:
            continue
        stat = abs(running) / (sd * math.sqrt(n))
        if stat > best_stat:
            best_stat = stat
            best_split = k
    if best_split is None:
        return None
    return {"statistic": round(best_stat, 4), "split": best_split}


def variance_cusum(values, min_segment):
    """Kurtosis-adjusted CUSUM of squared deviations (ICSS, Inclan-Tiao 1994)."""
    n = len(values)
    if n < 2 * min_segment:
        return None
    mean = _mean(values)
    deviations = [(value - mean) ** 2 for value in values]
    total = math.fsum(deviations)
    if total <= 0:
        return None
    mu = total / n
    kurtosis = math.fsum(dev * dev for dev in deviations) / (n * mu * mu)
    scale = math.sqrt(max(kurtosis - 1.0, 0.5))
    running = 0.0
    best_stat = 0.0
    best_split = None
    for k in range(1, n - min_segment + 1):
        running += deviations[k - 1]
        if k < min_segment:
            continue
        bridge = running / total - k / n
        stat = abs(bridge) * math.sqrt(n) / scale
        if stat > best_stat:
            best_stat = stat
            best_split = k
    if best_split is None:
        return None
    return {"statistic": round(best_stat, 4), "split": best_split}


def effect_at(values, split, kind):
    pre = values[:split]
    post = values[split:]
    if kind == MEAN:
        full_sd = math.sqrt(_variance(values))
        pre_mean = _mean(pre)
        post_mean = _mean(post)
        shift = post_mean - pre_mean
        return {
            "pre_mean_daily_pct": round(pre_mean * 100.0, 4),
            "post_mean_daily_pct": round(post_mean * 100.0, 4),
            "pre_drift_ann_pct": round(pre_mean * TRADING_DAYS * 100.0, 2),
            "post_drift_ann_pct": round(post_mean * TRADING_DAYS * 100.0, 2),
            "shift_ann_pct": round(shift * TRADING_DAYS * 100.0, 2),
            "shift_sd": round(shift / full_sd, 3) if full_sd > 0 else 0.0,
            "direction": "up" if shift > 0 else ("down" if shift < 0 else "flat"),
        }
    pre_var = _variance(pre)
    post_var = _variance(post)
    if pre_var > 0:
        ratio = post_var / pre_var
        direction = "expansion" if ratio > 1 else ("contraction" if ratio < 1 else "flat")
        ratio_value = round(ratio, 3)
    else:
        ratio_value = None
        direction = "flat" if post_var == 0 else "expansion"
    return {
        "pre_vol_ann_pct": round(math.sqrt(pre_var * TRADING_DAYS) * 100.0, 2),
        "post_vol_ann_pct": round(math.sqrt(post_var * TRADING_DAYS) * 100.0, 2),
        "ratio": ratio_value,
        "direction": direction,
    }


def persistence_test(values, split, kind, spec):
    """Ek spike break nahi: post-break blocks same side + drop-one ke baad effect bacha."""
    pre = values[:split]
    post = values[split:]
    needed = spec.persistence_blocks * spec.min_block
    if len(post) < needed:
        return {
            "verdict": INSUFFICIENT,
            "post_bars": len(post),
            "min_post_bars": needed,
            "reason": f"post-break {len(post)} bars; {needed} needed",
        }

    blocks = []
    for index in range(spec.persistence_blocks):
        start = index * len(post) // spec.persistence_blocks
        end = (index + 1) * len(post) // spec.persistence_blocks
        blocks.append(post[start:end])

    if kind == MEAN:
        pre_mean = _mean(pre)
        shift = _mean(post) - pre_mean
        if shift == 0:
            return {"verdict": TRANSIENT, "post_bars": len(post), "reason": "post-break mean shift zero", "blocks": []}
        sign = 1 if shift > 0 else -1
        block_rows = []
        for block in blocks:
            block_shift = _mean(block) - pre_mean
            block_rows.append(
                {
                    "bars": len(block),
                    "shift_ann_pct": round(block_shift * TRADING_DAYS * 100.0, 2),
                    "same_side": bool(block_shift * sign > 0),
                }
            )
        all_same = all(row["same_side"] for row in block_rows)
        influential = max(range(len(post)), key=lambda i: sign * (post[i] - pre_mean))
        trimmed = post[:influential] + post[influential + 1:]
        robust_shift = _mean(trimmed) - pre_mean
        retained = abs(robust_shift) / abs(shift)
        robust_ok = bool(robust_shift * sign > 0 and retained >= spec.robust_drop_fraction)
        verdict = PERSISTENT if (all_same and robust_ok) else TRANSIENT
        return {
            "verdict": verdict,
            "post_bars": len(post),
            "blocks": block_rows,
            "all_blocks_same_side": all_same,
            "robust_drop_fraction_retained": round(retained, 3),
            "robust_ok": robust_ok,
            "why": "blocks ek hi taraf aur drop-one ke baad shift bacha" if verdict == PERSISTENT else "shift blocks ya drop-one test mein toota",
        }

    pre_var = _variance(pre)
    post_var = _variance(post)
    if pre_var <= 0:
        return {"verdict": INSUFFICIENT, "post_bars": len(post), "reason": "pre-break variance zero"}
    ratio = post_var / pre_var
    if ratio == 1:
        return {"verdict": TRANSIENT, "post_bars": len(post), "reason": "variance ratio one", "blocks": []}
    expanding = ratio > 1
    block_rows = []
    for block in blocks:
        block_var = _variance(block)
        block_ratio = block_var / pre_var
        block_rows.append(
            {
                "bars": len(block),
                "ratio": round(block_ratio, 3),
                "same_side": (block_ratio > 1) if expanding else (block_ratio < 1),
            }
        )
    all_same = all(row["same_side"] for row in block_rows)
    pre_mean = _mean(pre)
    influential = max(range(len(post)), key=lambda i: (post[i] - pre_mean) ** 2)
    trimmed = post[:influential] + post[influential + 1:]
    robust_ratio = _variance(trimmed) / pre_var
    robust_side = (robust_ratio > 1) if expanding else (robust_ratio < 1)
    retained = abs(robust_ratio - 1.0) / abs(ratio - 1.0)
    robust_ok = bool(robust_side and retained >= spec.robust_drop_fraction)
    verdict = PERSISTENT if (all_same and robust_ok) else TRANSIENT
    return {
        "verdict": verdict,
        "post_bars": len(post),
        "blocks": block_rows,
        "all_blocks_same_side": all_same,
        "robust_drop_fraction_retained": round(retained, 3),
        "robust_ok": robust_ok,
        "why": "variance shift blocks aur drop-one mein barqarar" if verdict == PERSISTENT else "variance shift blocks ya drop-one mein toota",
    }


def detect_series(returns, spec):
    """Har bar ka online test — index i sirf returns[:i + 1] dekhta hai."""
    rows = []
    events = []
    previous = {MEAN: False, VARIANCE: False}
    detectors = {MEAN: mean_cusum, VARIANCE: variance_cusum}
    for index in range(2 * spec.min_segment, len(returns)):
        start = max(0, index - spec.window + 1)
        window = returns[start:index + 1]
        values = [value for _, value in window]
        row = {"date": returns[index][0]}
        for kind in (MEAN, VARIANCE):
            result = detectors[kind](values, spec.min_segment)
            statistic = result["statistic"] if result else 0.0
            flagged = bool(result and result["statistic"] >= spec.threshold)
            row[kind] = {"statistic": statistic, "flag": flagged}
            if flagged and not previous[kind]:
                break_index = start + result["split"]
                events.append(
                    {
                        "kind": kind,
                        "detected_at": returns[index][0],
                        "break_date": returns[break_index][0],
                        "delay_bars": index - break_index,
                        "statistic": statistic,
                    }
                )
            previous[kind] = flagged
        rows.append(row)
    return rows, events


def summarise_detections(events, keep=8):
    summary = {"count": len(events), "by_kind": {}}
    for kind in (MEAN, VARIANCE):
        selected = [event for event in events if event["kind"] == kind]
        delays = [event["delay_bars"] for event in selected]
        summary["by_kind"][kind] = {
            "count": len(selected),
            "median_delay_bars": round(statistics.median(delays), 1) if delays else None,
            "recent": selected[-keep:],
        }
    return summary


def calibrate(spec=None, trials=None):
    """Gaussian null par false-alarm rate aur injected shift par detection delay."""
    spec = spec or ChangePointSpec()
    trials = max(1, int(trials if trials is not None else spec.calibration_trials))
    rng = random.Random(spec.calibration_seed)
    false_alarms = {MEAN: 0, VARIANCE: 0, "any": 0}
    for _ in range(trials):
        values = [rng.gauss(0.0, 1.0) for _ in range(spec.window)]
        mean_result = mean_cusum(values, spec.min_segment)
        var_result = variance_cusum(values, spec.min_segment)
        mean_flag = bool(mean_result and mean_result["statistic"] >= spec.threshold)
        var_flag = bool(var_result and var_result["statistic"] >= spec.threshold)
        false_alarms[MEAN] += int(mean_flag)
        false_alarms[VARIANCE] += int(var_flag)
        false_alarms["any"] += int(mean_flag or var_flag)

    horizon = min(spec.delay_horizon, spec.window - 2 * spec.min_segment)
    start = spec.window - horizon
    delays = {MEAN: [], VARIANCE: []}
    censored = {MEAN: 0, VARIANCE: 0}
    detectors = {MEAN: mean_cusum, VARIANCE: variance_cusum}
    for kind in (MEAN, VARIANCE):
        for _ in range(trials):
            pre = [rng.gauss(0.0, 1.0) for _ in range(start)]
            if kind == MEAN:
                post = [rng.gauss(spec.delay_mean_shift_sd, 1.0) for _ in range(horizon)]
            else:
                post = [rng.gauss(0.0, math.sqrt(spec.delay_variance_ratio)) for _ in range(horizon)]
            series = pre + post
            detected = None
            for index in range(start, len(series)):
                result = detectors[kind](series[:index + 1], spec.min_segment)
                if result and result["statistic"] >= spec.threshold:
                    detected = index - start + 1
                    break
            if detected is None:
                censored[kind] += 1
            else:
                delays[kind].append(detected)

    return {
        "trials": trials,
        "seed": spec.calibration_seed,
        "null_false_alarm_rate": {
            MEAN: round(false_alarms[MEAN] / trials, 3),
            VARIANCE: round(false_alarms[VARIANCE] / trials, 3),
            "any": round(false_alarms["any"] / trials, 3),
            "note": "Gaussian iid null, ek 252-bar window; nominal 5% per test",
        },
        "detection_delay": {
            MEAN: {
                "shift_sd": spec.delay_mean_shift_sd,
                "detected_share": round(len(delays[MEAN]) / trials, 3),
                "median_bars": round(statistics.median(delays[MEAN]), 1) if delays[MEAN] else None,
                "horizon_bars": horizon,
            },
            VARIANCE: {
                "ratio": spec.delay_variance_ratio,
                "detected_share": round(len(delays[VARIANCE]) / trials, 3),
                "median_bars": round(statistics.median(delays[VARIANCE]), 1) if delays[VARIANCE] else None,
                "horizon_bars": horizon,
            },
        },
        "note": "yeh simulation calibration hai (Gaussian null), is instrument ka market evidence nahi",
    }


def affected_models(breaks):
    """Active (persistent + recent) breaks se downstream models ki list."""
    active = {row["kind"]: row for row in breaks if row.get("active")}
    merged = {}
    order = []
    for kind in (VARIANCE, MEAN):
        if kind not in active:
            continue
        for item in MODEL_CATALOGUE[kind]:
            key = item["model"]
            if key not in merged:
                merged[key] = {
                    "model": key,
                    "component": item["component"],
                    "triggers": [],
                    "break_dates": [],
                    "actions": [],
                    "why": [],
                }
                order.append(key)
            merged[key]["triggers"].append(kind)
            merged[key]["break_dates"].append(active[kind]["break_date"])
            merged[key]["actions"].append(item["action"])
            merged[key]["why"].append(item["why"])
    return [merged[key] for key in order]


def _latest_record(folder, as_of):
    if not folder.exists():
        return None
    candidates = sorted(
        path for path in folder.glob("*.json") if path.stem <= str(as_of)[:10]
    )
    return candidates[-1] if candidates else None


def load_context(apex_root, instrument, as_of):
    """Upstream snapshots (vol state, cross-asset dependency) — context, detector ka input nahi."""
    root = Path(apex_root)
    cutoff = str(as_of)[:10]
    context = {}

    vol_path = _latest_record(root / "04_rates" / "06_volatility" / "vol" / instrument, cutoff)
    if vol_path is None:
        context["volatility"] = {
            "available": False,
            "reason": f"koi vol state nahi {instrument} ke liye {cutoff} tak",
        }
    else:
        data = json.loads(vol_path.read_text(encoding="utf-8"))
        realized = data.get("realized", {})
        context["volatility"] = {
            "available": True,
            "source": str(vol_path.relative_to(root)).replace("\\", "/"),
            "as_of": vol_path.stem,
            "vol_regime": data.get("regime"),
            "expansion": data.get("expansion"),
            "realized_short_pct": realized.get("short"),
            "realized_long_pct": realized.get("long"),
            "jumps_recent": len(data.get("jumps", {}).get("recent", [])),
            "note": "snapshot; detector ka input nahi, sirf context",
        }

    dep_path = _latest_record(root / "04_rates" / "07_cross_asset" / "dependency" / instrument, cutoff)
    if dep_path is None:
        context["relationship"] = {
            "available": False,
            "reason": f"koi cross-asset dependency state nahi {instrument} ke liye {cutoff} tak",
        }
    else:
        data = json.loads(dep_path.read_text(encoding="utf-8"))
        drivers = []
        for driver in data.get("drivers", []):
            stability = driver.get("stability") or {}
            drivers.append(
                {
                    "driver": driver.get("driver"),
                    "label": driver.get("label"),
                    "correlation": driver.get("correlation"),
                    "flips": stability.get("flips"),
                }
            )
        context["relationship"] = {
            "available": True,
            "source": str(dep_path.relative_to(root)).replace("\\", "/"),
            "as_of": dep_path.stem,
            "observations": data.get("observations"),
            "drivers": drivers,
            "unstable_drivers": [
                row["driver"] for row in drivers if row["label"] in ("unstable", "regime_dependent")
            ],
            "note": "monthly correlation snapshot; correlation break ho sakta hai sirf vol change (Forbes-Rigobon)",
        }

    return context


def _unavailable_context(reason="context not supplied"):
    return {
        "volatility": {"available": False, "reason": reason},
        "relationship": {"available": False, "reason": reason},
    }


def change_point_state(
    instrument, bars, as_of, spec=None, context=None, calibration=None
):
    spec = spec or ChangePointSpec()
    context = context or _unavailable_context()
    cutoff = str(as_of)[:10]
    returns = returns_from_bars(bars, as_of=cutoff)
    calibration = calibration if calibration is not None else {}

    if len(returns) < spec.min_bars:
        period = [returns[0][0], returns[-1][0]] if returns else []
        return {
            "instrument": instrument,
            "as_of": cutoff,
            "available": False,
            "observations": len(returns),
            "period": period,
            "tests": {},
            "persistence": {},
            "breaks": [],
            "break_state": "unavailable",
            "active_breaks": [],
            "affected_models": [],
            "detections": {"count": 0, "by_kind": {}},
            "calibration": calibration,
            "context": context,
            "spec": spec.to_dict(),
            "limits": {
                "reason": f"only {len(returns)} returns; {spec.min_bars} needed",
                "not_a_trade_signal": "break process change batata hai, direction nahi",
                "calibration": "simulation only, market evidence nahi",
            },
        }

    window = returns[-spec.window:]
    values = [value for _, value in window]
    detectors = {MEAN: mean_cusum, VARIANCE: variance_cusum}

    tests = {}
    persistence = {}
    breaks = []
    for kind in (MEAN, VARIANCE):
        result = detectors[kind](values, spec.min_segment)
        if result is None:
            tests[kind] = {
                "kind": kind,
                "available": False,
                "window_bars": len(values),
                "critical": spec.threshold,
                "reason": "window has no dispersion",
            }
            persistence[kind] = {"verdict": "not_tested", "reason": "test unavailable"}
            continue
        statistic = result["statistic"]
        split = result["split"]
        break_date = window[split][0]
        bars_since = len(values) - split
        exceeded = statistic >= spec.threshold
        effect = effect_at(values, split, kind)
        tests[kind] = {
            "kind": kind,
            "available": True,
            "window_bars": len(values),
            "statistic": statistic,
            "critical": spec.threshold,
            "threshold_pct": 5.0,
            "exceeded": exceeded,
            "split_index": split,
            "break_date": break_date,
            "bars_since_break": bars_since,
            "effect": effect,
        }
        if exceeded:
            verdict = persistence_test(values, split, kind, spec)
            recent = bars_since <= spec.recent_bars
            active = verdict["verdict"] == PERSISTENT and recent
            breaks.append(
                {
                    "kind": kind,
                    "break_date": break_date,
                    "statistic": statistic,
                    "bars_since_break": bars_since,
                    "persistence": verdict["verdict"],
                    "recent": recent,
                    "active": active,
                    "effect": effect,
                }
            )
        else:
            verdict = {"verdict": "not_applicable", "reason": "statistic below threshold"}
        persistence[kind] = verdict

    active_kinds = [row["kind"] for row in breaks if row["active"]]
    if active_kinds:
        break_state = PERSISTENT_BREAK
    elif any(row["persistence"] == PERSISTENT for row in breaks):
        break_state = HISTORICAL_BREAK
    elif breaks:
        break_state = TRANSIENT_SPIKE
    else:
        break_state = NO_BREAK

    _, events = detect_series(returns, spec)
    detections = summarise_detections(events)

    return {
        "instrument": instrument,
        "as_of": cutoff,
        "available": True,
        "observations": len(returns),
        "period": [returns[0][0], returns[-1][0]],
        "break_state": break_state,
        "active_breaks": active_kinds,
        "tests": tests,
        "persistence": persistence,
        "breaks": breaks,
        "affected_models": affected_models(breaks),
        "detections": detections,
        "calibration": calibration,
        "context": context,
        "spec": spec.to_dict(),
        "limits": {
            "not_a_trade_signal": "break process change batata hai, direction nahi; direction effect.direction hai",
            "single_window": "candidate split isi window ka argmax hai (in-sample) — isi liye persistence test hai",
            "monitoring": "rolling window scanner hai; formal monitoring boundary (Chu-Stinchcombe-White) nahi",
            "calibration": "false-alarm aur delay numbers Gaussian null simulation se hain, market evidence nahi",
            "daily_only": "sirf daily bars; intraday break detect nahi hota",
            "narrow_universe": "sirf EURUSD aur XAUUSD; cross-section nahi",
            "relationship_context_only": "cross-asset dependency snapshot detector ka input nahi, sirf context hai",
        },
    }
