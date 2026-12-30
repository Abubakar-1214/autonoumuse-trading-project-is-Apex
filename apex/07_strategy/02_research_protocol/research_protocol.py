"""Strategy validation protocol — walk-forward, baselines, multiple-testing correction.

Contract: apex/07_strategy/02_research_protocol/CONTEXT.md

Har pre-registered hypothesis ko ek hi sawal ka jawab dena hai: is rule ka cost ke baad
koi out-of-sample edge hai, ya woh shor / data-mining hai?

Teen filters hain aur verdict sirf tab `validated` hai jab teeno guzrein:

    1. walk-forward    train window ke baad ke folds par hi test; signal bar i ka outcome
                       usi fold ke andar resolve hona chahiye (i + h <= fold end), aur
                       signal sirf bar i tak ke data se banta hai
    2. baselines       random walk (hit 0.5, gross mean 0) aur unconditional side ke
                       muqable net return — gross number verdict nahi deta
    3. multiple tests  deflated Sharpe (Bailey & Lopez de Prado 2014) + Bonferroni,
                       tests_family = registry (ya built-in family) ki tadaad se

Verdict: `validated` | `rejected` | `thin` (sample chhota) | `unavailable` (data/rule nahi).
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path

from trend_momentum import (
    LONG,
    NONE,
    POINT_SIZES,
    SHORT,
    TrendSpec,
    round_trip_cost_pct,
    rows_from_bars,
    signal_at,
)

VALIDATED = "validated"
REJECTED = "rejected"
THIN = "thin"
UNAVAILABLE = "unavailable"

RULES = ("momentum_persistence", "trend_continuation", "reversal")
INSTRUMENTS = ("EURUSD", "XAUUSD")
DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63}
EULER_GAMMA = 0.5772156649015329
DIRECTION_ALIASES = {
    "long": LONG,
    "long_only": LONG,
    "up": LONG,
    "bullish": LONG,
    "short": SHORT,
    "short_only": SHORT,
    "down": SHORT,
    "bearish": SHORT,
    "both": "both",
    "two_sided": "both",
    "two-sided": "both",
    "either": "both",
    "long_short": "both",
    "any": "both",
}

RULE_MECHANISMS = {
    "momentum_persistence": (
        "Time-series momentum 1-12 mahine persist karta hai (Moskowitz, Ooi & Pedersen 2012); "
        "skip-week 63-din ROC ka z-score |z| >= 0.5 ho to direction follow"
    ),
    "trend_continuation": (
        "55-din channel breakout ke baad continuation (Hurst, Ooi & Pedersen 2017)"
    ),
    "reversal": (
        "ATR se stretched price short horizon par mean-revert karta hai "
        "(short-term reversal literature)"
    ),
}


@dataclass(frozen=True)
class ValidationSpec:
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    train_bars: int = 300
    n_folds: int = 5
    min_bars: int = 320
    min_samples: int = 30
    min_effective_n: float = 10.0
    alpha: float = 0.05

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "train_bars": self.train_bars,
            "n_folds": self.n_folds,
            "min_bars": self.min_bars,
            "min_samples": self.min_samples,
            "min_effective_n": self.min_effective_n,
            "alpha": self.alpha,
            "walk_forward": "expanding train window; har fold ka outcome usi fold ke andar (i+h <= fold end)",
            "multiple_testing": "deflated Sharpe (Bailey & Lopez de Prado 2014) + Bonferroni; corrected_p = max(dono)",
            "verdict_rule": "validated = sample + net edge > 0 + beats baselines + corrected p <= alpha + second half same side",
        }


LIMITS = {
    "gross_vs_net": "verdict sirf net-of-cost; gross sirf comparison ke liye",
    "overlapping": "h-bar forward returns overlap karte hain — effective_n = n / h; HAC lag = h",
    "deflated_sharpe": "DSR effective_n aur tests_family par based hai; variance floor 1/(effective_n - 1)",
    "daily_bars_only": "sirf daily bars (EURUSD/XAUUSD); intraday, options aur live track record maujood nahi",
    "no_fills": "fills / slippage record nahi — cost bar ke spread points + point size se (ya cost model override)",
    "in_sample_regime": "yeh OOS validation hai magar volume aur micro-structure cost proxy spread-based hai",
}


def _normalise_hypothesis(hypothesis):
    """Registry record (07.01) ya compact dict -> ek uniform shape."""
    if not isinstance(hypothesis, dict):
        hypothesis = {}
    executable = hypothesis.get("executable")
    if not isinstance(executable, dict):
        executable = {}
    mechanism = hypothesis.get("mechanism")
    if isinstance(mechanism, dict):
        mechanism_key = mechanism.get("key")
        mechanism_text = mechanism.get("rationale") or mechanism_key
    else:
        mechanism_key = mechanism
        mechanism_text = mechanism
    horizon = hypothesis.get("horizon", executable.get("horizon"))
    direction = hypothesis.get("direction") or hypothesis.get("side") or executable.get("direction") or "both"
    h_id = hypothesis.get("id") or hypothesis.get("hypothesis_id") or "unknown"
    return {
        "id": str(h_id),
        "claim": hypothesis.get("claim"),
        "mechanism": mechanism_text,
        "falsification": hypothesis.get("falsification"),
        "instrument": hypothesis.get("instrument") or hypothesis.get("pair") or executable.get("instrument"),
        "horizon": horizon,
        "horizon_name": str(horizon) if horizon is not None else str(hypothesis.get("horizon_name") or "unknown"),
        "rule": hypothesis.get("rule") or hypothesis.get("signal") or executable.get("rule") or mechanism_key,
        "direction": str(direction),
        "status": hypothesis.get("status") or "proposed",
        "data_ready": hypothesis.get("data_ready"),
        "data_required": hypothesis.get("data_required"),
        "created_from": hypothesis.get("created_from"),
        "source": hypothesis.get("source") or "registry",
    }


def _missing_data_names(data_required):
    if isinstance(data_required, list):
        missing = []
        for item in data_required:
            if isinstance(item, dict):
                if item.get("available") is False:
                    missing.append(str(item.get("name") or "unknown"))
            else:
                missing.append(str(item))
        if missing:
            return missing
        names = [item.get("name") for item in data_required if isinstance(item, dict) and item.get("name")]
        if names:
            return [str(name) for name in names]
    return ["unknown"]


def _resolve_horizon(horizon, spec):
    if isinstance(horizon, bool):
        return None, None
    if isinstance(horizon, int) and horizon > 0:
        return f"{horizon}d", horizon
    if isinstance(horizon, str):
        text = horizon.strip()
        if text in spec.horizons:
            return text, int(spec.horizons[text])
        if text.isdigit() and int(text) > 0:
            days = int(text)
            return f"{days}d", days
        lowered = {name.lower(): (name, days) for name, days in spec.horizons.items()}
        if text.lower() in lowered:
            name, days = lowered[text.lower()]
            return name, int(days)
    return None, None


def signal_directions(rows, rule, trend_spec=None):
    """Har bar par rule ka direction — `signal_at` online hai, sirf rows[:index+1] dekhta hai."""
    trend_spec = trend_spec or TrendSpec()
    out = []
    for index in range(len(rows)):
        if index + 1 < 3:
            out.append(NONE)
            continue
        out.append(signal_at(rows, index, trend_spec)[rule]["direction"])
    return out


def walk_forward_folds(n_bars, horizon, spec):
    """Chronological folds: fold k ka train = [0, test_start), test = [test_start, test_end].

    Signal bar i ka outcome bar i + h par resolve hota hai, is liye fold ke andar sirf
    woh signal bars liye jate hain jinka outcome bhi usi fold ke andar khatam ho
    (purge: signal_end = test_end - h).
    """
    last_index = n_bars - 1 - horizon
    first_test = spec.train_bars
    if first_test > last_index:
        return []
    q = last_index - first_test + 1
    n_folds = max(1, min(spec.n_folds, q // (horizon + 1)))
    fold_size = q // n_folds
    folds = []
    for k in range(n_folds):
        start = first_test + k * fold_size
        end = last_index if k == n_folds - 1 else start + fold_size - 1
        signal_end = end - horizon
        if signal_end < start:
            continue
        folds.append(
            {
                "fold": k + 1,
                "train_start_index": 0,
                "train_end_index": start - 1,
                "test_start_index": start,
                "test_end_index": end,
                "signal_start_index": start,
                "signal_end_index": signal_end,
            }
        )
    return folds


def trade_cost_pct(row, point_size, side_costs=None, direction=None, cost_bps=None):
    """Ek round-trip cost, percent mein.

    Precedence: cost model ka per-side `round_trip_bps` (07.06) -> scalar `cost_bps`
    override -> bar ke apne spread points × point size (06.04 wala tareeqa).
    """
    if side_costs and direction in side_costs and side_costs[direction] is not None:
        return float(side_costs[direction]) / 100.0
    if cost_bps is not None:
        return float(cost_bps) / 100.0
    return round_trip_cost_pct(row, point_size)


def _fold_trades(rows, directions, fold, horizon, side, point_size, side_costs=None, cost_bps=None):
    trades = []
    unconditional_net = []
    raw_by_index = {}
    skipped_cost = 0
    base_direction = LONG if side in (LONG, "both") else SHORT
    for index in range(fold["signal_start_index"], fold["signal_end_index"] + 1):
        start_price = rows[index]["close"]
        end_price = rows[index + horizon]["close"]
        if start_price <= 0 or end_price <= 0:
            continue
        raw = (end_price / start_price - 1.0) * 100.0
        raw_by_index[index] = raw

        base_cost = trade_cost_pct(rows[index], point_size, side_costs, base_direction, cost_bps)
        if base_cost is None:
            skipped_cost += 1
            continue
        base_sign = 1.0 if base_direction == LONG else -1.0
        unconditional_net.append(base_sign * raw - base_cost)

        direction = directions[index]
        if direction not in (LONG, SHORT):
            continue
        if side == LONG and direction != LONG:
            continue
        if side == SHORT and direction != SHORT:
            continue
        cost = trade_cost_pct(rows[index], point_size, side_costs, direction, cost_bps)
        if cost is None:
            skipped_cost += 1
            continue
        sign = 1.0 if direction == LONG else -1.0
        gross = sign * raw
        net = gross - cost
        trades.append(
            {
                "index": index,
                "date": rows[index]["date"],
                "fold": fold["fold"],
                "direction": direction,
                "gross": gross,
                "net": net,
                "cost": cost,
                "hit": net > 0,
            }
        )
    return trades, unconditional_net, raw_by_index, skipped_cost


def _rate(value):
    return round(value, 3) if value is not None else None


def _sharpe(values):
    if len(values) < 2:
        return None
    sigma = statistics.stdev(values)
    if sigma <= 0:
        return None
    return statistics.fmean(values) / sigma


def _max_drawdown_pct(values):
    equity = 0.0
    peak = 0.0
    worst = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        worst = max(worst, peak - equity)
    return worst


def _skew(values):
    n = len(values)
    if n < 3:
        return 0.0
    mean = statistics.fmean(values)
    sigma = statistics.stdev(values)
    if sigma <= 0:
        return 0.0
    return sum(((value - mean) / sigma) ** 3 for value in values) / n


def _kurtosis(values):
    n = len(values)
    if n < 4:
        return 3.0
    mean = statistics.fmean(values)
    sigma = statistics.stdev(values)
    if sigma <= 0:
        return 3.0
    return sum(((value - mean) / sigma) ** 4 for value in values) / n


def newey_west_t(values, lag):
    """HAC t-stat (Newey-West, Bartlett weights) — overlapping h-bar returns ke liye."""
    n = len(values)
    if n < 3:
        return None
    mean = statistics.fmean(values)
    deviations = [value - mean for value in values]
    gamma0 = sum(value * value for value in deviations) / n
    if gamma0 <= 0:
        return None
    total = gamma0
    for step in range(1, min(lag, n - 1) + 1):
        gamma = sum(deviations[t] * deviations[t - step] for t in range(step, n)) / n
        weight = 1.0 - step / (lag + 1.0)
        total += 2.0 * weight * gamma
    if total <= 0:
        total = gamma0
    se = math.sqrt(total / n)
    if se <= 0:
        return None
    return mean / se


def deflated_sharpe(values, effective_n, n_trials, trial_sharpes=None):
    """Bailey & Lopez de Prado (2014) deflated Sharpe ratio — max of N trials ke against."""
    n = len(values)
    if n < 3 or effective_n is None or effective_n <= 1:
        return {"available": False, "reason": "effective_n chhota"}
    sigma = statistics.stdev(values)
    if sigma <= 0:
        return {"available": False, "reason": "net returns ki volatility zero"}
    sr = statistics.fmean(values) / sigma
    floor = 1.0 / max(effective_n - 1.0, 1.0)
    variance = None
    basis = "null_sampling_variance"
    if trial_sharpes and len(trial_sharpes) >= 2:
        spread = statistics.variance(trial_sharpes)
        if spread > 0:
            variance = spread
            basis = "trial_sharpe_variance" if spread >= floor else "null_sampling_variance"
    if variance is None or variance < floor:
        variance = floor
        basis = "null_sampling_variance"
    trials = max(int(n_trials), 1)
    normal = statistics.NormalDist()
    if trials > 1:
        expected_max = math.sqrt(variance) * (
            (1.0 - EULER_GAMMA) * normal.inv_cdf(1.0 - 1.0 / trials)
            + EULER_GAMMA * normal.inv_cdf(1.0 - 1.0 / (trials * math.e))
        )
    else:
        expected_max = 0.0
    skew = _skew(values)
    kurt = _kurtosis(values)
    denom_sq = 1.0 - skew * sr + ((kurt - 1.0) / 4.0) * sr * sr
    if denom_sq <= 1e-12:
        denom_sq = 1e-12
    z = (sr - expected_max) * math.sqrt(max(effective_n - 1.0, 1.0)) / math.sqrt(denom_sq)
    dsr = normal.cdf(z)
    return {
        "available": True,
        "sharpe_per_trade": sr,
        "expected_max_sharpe": expected_max,
        "sharpe_variance": variance,
        "sharpe_variance_basis": basis,
        "skew": skew,
        "kurtosis": kurt,
        "deflated_sharpe_ratio": dsr,
        "deflated_p": 1.0 - dsr,
        "z": z,
    }


def _half_metrics(trades, horizon):
    ordered = sorted(trades, key=lambda row: row["index"])
    middle = len(ordered) // 2
    halves = []
    for chunk in (ordered[:middle], ordered[middle:]):
        nets = [row["net"] for row in chunk]
        halves.append(
            {
                "n": len(nets),
                "mean_net_pct": round(statistics.fmean(nets), 4) if nets else None,
                "hit_rate_net": _rate(sum(1 for v in nets if v > 0) / len(nets)) if nets else None,
                "sharpe_per_trade": round(_sharpe(nets), 4) if _sharpe(nets) is not None else None,
                "effective_n": round(len(nets) / horizon, 1),
            }
        )
    return halves


def _evaluate(hypothesis, rows, directions, spec, point_size, cost_models=None, cost_bps=None):
    """Ek hypothesis ka core walk-forward evidence (DSR/verdict baad mein)."""
    horizon_name, horizon = _resolve_horizon(hypothesis["horizon"], spec)
    if horizon is None:
        return None, {"reason": f"horizon {hypothesis['horizon']!r} samajh nahi aaya"}
    folds = walk_forward_folds(len(rows), horizon, spec)
    if not folds:
        return None, {"reason": f"walk-forward ke liye bars kam (n={len(rows)}, train={spec.train_bars}, h={horizon})"}

    side = DIRECTION_ALIASES.get(hypothesis["direction"].strip().lower())
    if side is None:
        return None, {"reason": f"direction {hypothesis['direction']!r} samajh nahi aaya"}

    side_costs = None
    if isinstance(cost_models, dict):
        side_costs = cost_models.get(horizon_name)
        if not isinstance(side_costs, dict):
            side_costs = None
    if side_costs:
        cost_source = "cost_model"
    elif cost_bps is not None:
        cost_source = "override"
    else:
        cost_source = "bar_spread"

    all_trades = []
    all_unconditional = []
    all_raw = []
    fold_summaries = []
    costs = []
    skipped_cost = 0
    for fold in folds:
        trades, unconditional, raw, skipped = _fold_trades(
            rows, directions, fold, horizon, side, point_size, side_costs, cost_bps
        )
        skipped_cost += skipped
        all_trades.extend(trades)
        all_unconditional.extend(unconditional)
        all_raw.extend(raw.values())
        costs.extend(row["cost"] for row in trades)
        train_cut = fold["train_end_index"]
        train_resolved = [
            index
            for index in range(0, train_cut - horizon + 1)
            if index >= 0
        ]
        train_returns = [
            (rows[index + horizon]["close"] / rows[index]["close"] - 1.0) * 100.0
            for index in train_resolved
            if rows[index]["close"] > 0 and rows[index + horizon]["close"] > 0
        ]
        fold_summaries.append(
            {
                "fold": fold["fold"],
                "train_period": [rows[fold["train_start_index"]]["date"], rows[train_cut]["date"]],
                "train_bars": train_cut - fold["train_start_index"] + 1,
                "test_period": [rows[fold["test_start_index"]]["date"], rows[fold["test_end_index"]]["date"]],
                "test_bars": fold["test_end_index"] - fold["test_start_index"] + 1,
                "signal_bars": fold["signal_end_index"] - fold["signal_start_index"] + 1,
                "purged": horizon,
                "trades": len(trades),
                "unconditional_n": len(unconditional),
                "baseline_up_rate_train": _rate(
                    sum(1 for value in train_returns if value > 0) / len(train_returns)
                ) if train_returns else None,
                "mean_net_pct": round(statistics.fmean([t["net"] for t in trades]), 4) if trades else None,
                "hit_rate_net": _rate(sum(1 for t in trades if t["hit"]) / len(trades)) if trades else None,
            }
        )

    nets = [row["net"] for row in all_trades]
    gross = [row["gross"] for row in all_trades]
    n = len(nets)
    effective_n = round(n / horizon, 1)
    unconditional_n = len(all_unconditional)
    unconditional_mean_net = statistics.fmean(all_unconditional) if all_unconditional else None
    unconditional_hit = (
        sum(1 for value in all_unconditional if value > 0) / unconditional_n
        if unconditional_n else None
    )
    baseline_up_rate = (
        sum(1 for value in all_raw if value > 0) / len(all_raw) if all_raw else None
    )
    mean_cost = statistics.fmean(costs) if costs else 0.0
    net_sharpe_per_trade = _sharpe(nets)
    annualisation = math.sqrt(252.0 / horizon)

    metrics = {
        "available": n > 0,
        "n": n,
        "effective_n": effective_n,
        "period": [all_trades[0]["date"], all_trades[-1]["date"]] if n else None,
        "hit_rate_gross": _rate(sum(1 for value in gross if value > 0) / n) if n else None,
        "hit_rate_net": _rate(sum(1 for value in nets if value > 0) / n) if n else None,
        "mean_gross_pct": round(statistics.fmean(gross), 4) if n else None,
        "mean_net_pct": round(statistics.fmean(nets), 4) if n else None,
        "median_net_pct": round(statistics.median(nets), 4) if n else None,
        "net_sharpe_per_trade": round(net_sharpe_per_trade, 4) if net_sharpe_per_trade is not None else None,
        "net_sharpe_annualised": round(net_sharpe_per_trade * annualisation, 3) if net_sharpe_per_trade is not None else None,
        "max_drawdown_pct": round(_max_drawdown_pct(nets), 3) if n else None,
        "cost_bps_round_trip_median": round(statistics.median(costs) * 100.0, 2) if costs else None,
        "skipped_missing_cost": skipped_cost,
    }
    cost = {
        "available": True,
        "source": cost_source,
        "round_trip_bps_median": round(statistics.median(costs) * 100.0, 2) if costs else None,
        "side_costs_bps": dict(side_costs) if side_costs else None,
    }

    baselines = {
        "available": True,
        "random_walk": {
            "hit_rate": 0.5,
            "mean_gross_pct": 0.0,
            "mean_net_pct": round(-mean_cost, 4) if n else None,
            "note": "zero mean, direction 0.5 — net = -cost",
        },
        "unconditional": {
            "n": unconditional_n,
            "side_used": "long" if side in (LONG, "both") else "short",
            "hit_rate_net": _rate(unconditional_hit) if unconditional_hit is not None else None,
            "mean_net_pct": round(unconditional_mean_net, 4) if unconditional_mean_net is not None else None,
        },
        "baseline_up_rate": _rate(baseline_up_rate),
        "edge_hit_vs_random_walk": round(metrics["hit_rate_net"] - 0.5, 3) if n else None,
        "edge_net_vs_unconditional_pct": (
            round(metrics["mean_net_pct"] - unconditional_mean_net, 4)
            if n and unconditional_mean_net is not None else None
        ),
    }

    if n >= 2:
        halves = _half_metrics(all_trades, horizon)
        first_mean = halves[0]["mean_net_pct"]
        second_mean = halves[1]["mean_net_pct"]
        both = first_mean is not None and second_mean is not None
        same_side = bool(both and (first_mean > 0) == (second_mean > 0))
        stability = {
            "available": bool(both),
            "first_half": halves[0],
            "second_half": halves[1],
            "same_side": same_side,
            "second_half_positive": bool(second_mean is not None and second_mean > 0),
            "decay_pct": round(second_mean - first_mean, 4) if both else None,
        }
    else:
        stability = {"available": False, "reason": "half split ke liye kam az kam 2 trades chahiye"}

    raw_t = newey_west_t(nets, lag=horizon) if n >= 3 else None
    raw_p = 1.0 - statistics.NormalDist().cdf(raw_t) if raw_t is not None else None

    return {
        "horizon_name": horizon_name,
        "horizon_days": horizon,
        "side": side,
        "trades": all_trades,
        "metrics": metrics,
        "cost": cost,
        "baselines": baselines,
        "stability": stability,
        "folds": fold_summaries,
        "raw_t_hac": raw_t,
        "raw_p": raw_p,
    }, None


def _empty_record(hypothesis, as_of, spec, reason):
    return {
        "hypothesis_id": hypothesis["id"],
        "hypothesis": {
            "claim": hypothesis.get("claim"),
            "mechanism": hypothesis.get("mechanism"),
            "rule": hypothesis.get("rule"),
            "direction": hypothesis.get("direction"),
            "status": hypothesis.get("status"),
            "data_required": hypothesis.get("data_required"),
            "created_from": hypothesis.get("created_from"),
            "source": hypothesis.get("source"),
        },
        "instrument": hypothesis.get("instrument") or "unknown",
        "horizon": hypothesis.get("horizon_name") or "unknown",
        "as_of": as_of,
        "available": False,
        "verdict": UNAVAILABLE,
        "reason": reason,
        "data": {"available": False, "reason": reason},
        "walk_forward": {"available": False, "reason": reason},
        "metrics": {"available": False, "reason": reason},
        "cost": {"available": False, "reason": reason},
        "baselines": {"available": False, "reason": reason},
        "multiple_testing": {"available": False, "reason": reason},
        "stability": {"available": False, "reason": reason},
        "checks": {"available": False, "reason": reason},
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }


def _assemble(hypothesis, as_of, spec, rows, outcome):
    metrics = outcome["metrics"]
    baselines = outcome["baselines"]
    stability = outcome["stability"]
    n = metrics["n"]
    effective_n = metrics["effective_n"]
    mean_net = metrics["mean_net_pct"]
    unconditional_mean = baselines["unconditional"]["mean_net_pct"]

    checks = {
        "sample": bool(n >= spec.min_samples and effective_n >= spec.min_effective_n),
        "net_edge": bool(n and mean_net is not None and mean_net > 0),
        "beats_random_walk": bool(n and mean_net is not None and mean_net > baselines["random_walk"]["mean_net_pct"]),
        "beats_unconditional": bool(
            n and mean_net is not None and unconditional_mean is not None and mean_net > unconditional_mean
        ),
        "second_half_same_side": bool(
            stability.get("available") and stability.get("same_side") and stability.get("second_half_positive")
        ),
    }

    return {
        "hypothesis_id": hypothesis["id"],
        "hypothesis": {
            "claim": hypothesis.get("claim"),
            "mechanism": hypothesis.get("mechanism"),
            "rule": hypothesis.get("rule"),
            "direction": hypothesis.get("direction"),
            "status": hypothesis.get("status"),
            "falsification": hypothesis.get("falsification"),
            "data_required": hypothesis.get("data_required"),
            "created_from": hypothesis.get("created_from"),
            "source": hypothesis.get("source"),
        },
        "instrument": hypothesis["instrument"],
        "horizon": outcome["horizon_name"],
        "as_of": as_of,
        "available": True,
        "verdict": None,
        "data": {
            "observations": len(rows),
            "period": [rows[0]["date"], rows[-1]["date"]],
            "data_through": rows[-1]["date"],
            "horizon_days": outcome["horizon_days"],
            "bars": "daily close; outcomes close-to-close simple returns",
        },
        "walk_forward": {
            "available": True,
            "train_bars": spec.train_bars,
            "folds": outcome["folds"],
            "n": n,
            "effective_n": effective_n,
            "purged_bars_per_fold": outcome["horizon_days"],
            "point_in_time": "signal bar i sirf rows[:i+1] se; outcome i+h fold ke andar",
        },
        "metrics": metrics,
        "cost": outcome["cost"],
        "baselines": baselines,
        "multiple_testing": {
            "available": True,
            "raw_t_hac": round(outcome["raw_t_hac"], 3) if outcome["raw_t_hac"] is not None else None,
            "hac_lag": outcome["horizon_days"],
            "raw_p": round(outcome["raw_p"], 5) if outcome["raw_p"] is not None else None,
        },
        "stability": stability,
        "checks": checks,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }


def _finalise_multiple_testing(record, outcome, family_ids, family_source, trial_sharpes):
    family_n = max(len(family_ids), 1)
    raw_p = outcome["raw_p"]
    dsr = deflated_sharpe(
        [row["net"] for row in outcome["trades"]],
        outcome["metrics"]["effective_n"],
        family_n,
        trial_sharpes,
    )
    bonferroni_p = min(1.0, raw_p * family_n) if raw_p is not None else None
    deflated_p = dsr.get("deflated_p") if dsr.get("available") else None
    candidates = [value for value in (bonferroni_p, deflated_p) if value is not None]
    corrected_p = max(candidates) if candidates else None
    record["multiple_testing"] = {
        "available": True,
        "method": "deflated_sharpe_and_bonferroni",
        "tests_family": family_n,
        "tests_family_source": family_source,
        "family_ids": list(family_ids),
        "raw_p": round(raw_p, 5) if raw_p is not None else None,
        "bonferroni_p": round(bonferroni_p, 5) if bonferroni_p is not None else None,
        "deflated_p": round(deflated_p, 5) if deflated_p is not None else None,
        "corrected_p": round(corrected_p, 5) if corrected_p is not None else None,
        "alpha": record["spec"]["alpha"],
        "deflated_sharpe_ratio": round(dsr["deflated_sharpe_ratio"], 4) if dsr.get("available") else None,
        "expected_max_sharpe": round(dsr["expected_max_sharpe"], 4) if dsr.get("available") else None,
        "sharpe_variance_basis": dsr.get("sharpe_variance_basis") if dsr.get("available") else None,
        "raw_t_hac": record["multiple_testing"].get("raw_t_hac"),
        "hac_lag": record["multiple_testing"].get("hac_lag"),
    }
    record["checks"]["significant"] = bool(
        corrected_p is not None and corrected_p <= record["spec"]["alpha"]
    )
    if not record["checks"]["sample"]:
        record["verdict"] = THIN
        record["reason"] = (
            f"sample chhota: n={record['metrics']['n']} (min {record['spec']['min_samples']}), "
            f"effective_n={record['metrics']['effective_n']} (min {record['spec']['min_effective_n']})"
        )
    elif all(record["checks"].values()):
        record["verdict"] = VALIDATED
    else:
        failed = [name for name, passed in record["checks"].items() if not passed]
        record["verdict"] = REJECTED
        record["reason"] = "failed: " + ", ".join(failed)


def validate_family(
    hypotheses,
    bars_by_instrument,
    as_of,
    spec=None,
    cost_model_by_instrument=None,
    cost_bps_by_instrument=None,
    trend_spec=None,
    family_source="supplied",
):
    """Hypotheses ki family ko walk-forward validate karo — sab par ek hi tests_family."""
    spec = spec or ValidationSpec()
    trend_spec = trend_spec or TrendSpec()
    as_of_text = str(as_of)[:10]
    hypotheses = list(hypotheses)
    family_ids = [_normalise_hypothesis(h)["id"] for h in hypotheses]
    cost_model_by_instrument = cost_model_by_instrument or {}
    cost_bps_by_instrument = cost_bps_by_instrument or {}

    rows_by_instrument = {}
    directions_cache = {}
    results = []

    for raw_hypothesis in hypotheses:
        hypothesis = _normalise_hypothesis(raw_hypothesis)
        instrument = hypothesis["instrument"]
        if hypothesis.get("status") == "blocked" or hypothesis.get("data_ready") is False:
            reason = "hypothesis blocked — missing data: " + ", ".join(
                _missing_data_names(hypothesis.get("data_required"))
            )
            results.append((hypothesis, None, reason, None, None))
            continue
        if hypothesis["rule"] not in RULES:
            results.append(
                (
                    hypothesis,
                    None,
                    f"rule {hypothesis['rule']!r} ke liye daily-bar executable rule protocol mein nahi "
                    f"(supported: {', '.join(RULES)})",
                    None,
                    None,
                )
            )
            continue
        if instrument not in bars_by_instrument:
            results.append((hypothesis, None, f"instrument {instrument!r} ke bars maujood nahi", None, None))
            continue

        if instrument not in rows_by_instrument:
            rows_by_instrument[instrument] = rows_from_bars(bars_by_instrument[instrument], as_of_text)
        rows = rows_by_instrument[instrument]
        if len(rows) < spec.min_bars:
            results.append(
                (hypothesis, None, f"only {len(rows)} daily bars; {spec.min_bars} needed", None, None)
            )
            continue

        if instrument not in directions_cache:
            directions_cache[instrument] = {}
        if hypothesis["rule"] not in directions_cache[instrument]:
            directions_cache[instrument][hypothesis["rule"]] = signal_directions(rows, hypothesis["rule"], trend_spec)

        point_size = POINT_SIZES.get(instrument)
        cost_models = cost_model_by_instrument.get(instrument)
        cost_bps = cost_bps_by_instrument.get(instrument)
        if point_size is None and cost_models is None and cost_bps is None:
            results.append(
                (hypothesis, None, f"instrument {instrument!r} ka point size nahi aur cost override bhi nahi", None, None)
            )
            continue

        outcome, error = _evaluate(
            hypothesis,
            rows,
            directions_cache[instrument][hypothesis["rule"]],
            spec,
            point_size,
            cost_models,
            cost_bps,
        )
        if error:
            results.append((hypothesis, None, error["reason"], rows, None))
            continue
        results.append((hypothesis, outcome, None, rows, None))

    trial_sharpes = [
        outcome["metrics"]["net_sharpe_per_trade"]
        for _hypothesis, outcome, reason, _rows, _extra in results
        if outcome is not None and outcome["metrics"]["net_sharpe_per_trade"] is not None
    ]

    records = []
    for hypothesis, outcome, reason, rows, _extra in results:
        if outcome is None:
            records.append(_empty_record(hypothesis, as_of_text, spec, reason))
            continue
        record = _assemble(hypothesis, as_of_text, spec, rows, outcome)
        _finalise_multiple_testing(record, outcome, family_ids, family_source, trial_sharpes)
        records.append(record)
    return records


def validate_hypothesis(
    hypothesis,
    bars,
    as_of,
    spec=None,
    cost_models=None,
    cost_bps=None,
    trend_spec=None,
    family_ids=None,
    family_source="single",
):
    """Ek hypothesis — tests_family default 1 (standalone); family ke saath `validate_family` use karo."""
    spec = spec or ValidationSpec()
    trend_spec = trend_spec or TrendSpec()
    as_of_text = str(as_of)[:10]
    h = _normalise_hypothesis(hypothesis)
    instrument = h["instrument"]
    rows = rows_from_bars(bars, as_of_text)
    if instrument is None:
        return _empty_record(h, as_of_text, spec, "instrument missing")
    if len(rows) < spec.min_bars:
        return _empty_record(h, as_of_text, spec, f"only {len(rows)} daily bars; {spec.min_bars} needed")
    if h["status"] == "blocked" or h.get("data_ready") is False:
        return _empty_record(
            h, as_of_text, spec, "hypothesis blocked — missing data: " + ", ".join(_missing_data_names(h.get("data_required")))
        )
    if h["rule"] not in RULES:
        return _empty_record(h, as_of_text, spec, f"rule {h['rule']!r} supported nahi")
    point_size = POINT_SIZES.get(instrument)
    if point_size is None and cost_models is None and cost_bps is None:
        return _empty_record(h, as_of_text, spec, f"instrument {instrument!r} ka point size nahi")
    directions = signal_directions(rows, h["rule"], trend_spec)
    outcome, error = _evaluate(h, rows, directions, spec, point_size, cost_models, cost_bps)
    if error:
        return _empty_record(h, as_of_text, spec, error["reason"])
    record = _assemble(h, as_of_text, spec, rows, outcome)
    family_ids = list(family_ids) if family_ids else [h["id"]]
    trial_sharpes = [outcome["metrics"]["net_sharpe_per_trade"]] if outcome["metrics"]["net_sharpe_per_trade"] is not None else None
    _finalise_multiple_testing(record, outcome, family_ids, family_source, trial_sharpes)
    return record


def default_family():
    """Built-in pre-registered family (jab 07.01 registry disk par na ho): 3 rules x 2 instruments x 3 horizons."""
    out = []
    for rule in RULES:
        for instrument in INSTRUMENTS:
            for horizon in ("1w", "1m", "3m"):
                out.append(
                    {
                        "id": f"{rule}__{instrument}__{horizon}",
                        "claim": (
                            f"{instrument} {horizon}: {rule} ka active signal cost ke baad "
                            f"positive net directional return deta hai"
                        ),
                        "mechanism": RULE_MECHANISMS[rule],
                        "instrument": instrument,
                        "horizon": horizon,
                        "rule": rule,
                        "direction": "both",
                        "status": "proposed",
                        "source": "builtin_default",
                    }
                )
    return out


def load_registry(registry_dir):
    """07.01 registry folder -> (hypotheses, source). Missing/empty -> (None, reason)."""
    registry_dir = Path(registry_dir)
    if not registry_dir.exists():
        return None, "missing"
    items = []
    index_path = registry_dir / "index.json"
    if index_path.exists():
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            data = None
        if isinstance(data, dict):
            data = data.get("hypotheses") or data.get("entries") or data.get("records") or []
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, str):
                    path = registry_dir / f"{entry}.json"
                    if path.exists():
                        try:
                            items.append(json.loads(path.read_text(encoding="utf-8")))
                        except (ValueError, OSError):
                            continue
                elif isinstance(entry, dict):
                    merged = dict(entry)
                    h_id = merged.get("id") or merged.get("hypothesis_id")
                    if h_id and "rule" not in merged and not isinstance(merged.get("executable"), dict):
                        path = registry_dir / f"{h_id}.json"
                        if path.exists():
                            try:
                                loaded = json.loads(path.read_text(encoding="utf-8"))
                                if isinstance(loaded, dict):
                                    merged = dict(loaded)
                                    for key, value in entry.items():
                                        if key not in merged or merged[key] is None:
                                            merged[key] = value
                            except (ValueError, OSError):
                                pass
                    items.append(merged)
    if not items:
        for path in sorted(registry_dir.glob("*.json")):
            if path.name == "index.json":
                continue
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if isinstance(loaded, dict):
                items.append(loaded)
            elif isinstance(loaded, list):
                items.extend(entry for entry in loaded if isinstance(entry, dict))
    if not items:
        return None, "empty"
    return items, "registry"


def cost_overrides_from_model(cost_dir, instrument, as_of):
    """07.06 cost model -> {horizon: {"long": bps, "short": bps}} (round trip, bps).

    Record maujood nahi ya `horizons` na ho to None (phir bar spread lagta hai).
    """
    folder = Path(cost_dir) / instrument
    if not folder.exists():
        return None
    candidates = sorted(path for path in folder.glob("*.json") if path.stem <= str(as_of)[:10])
    if not candidates:
        return None
    try:
        record = json.loads(candidates[-1].read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    horizons = record.get("horizons")
    out = {}
    if isinstance(horizons, dict):
        for name, item in horizons.items():
            sides = item.get("sides") if isinstance(item, dict) else None
            if not isinstance(sides, dict):
                continue
            costs = {}
            for side in ("long", "short"):
                value = (sides.get(side) or {}).get("round_trip_bps")
                if isinstance(value, (int, float)) and value >= 0:
                    costs[side] = float(value)
            if costs:
                out[str(name)] = costs
    if out:
        return out
    value = record.get("round_trip_bps")
    if isinstance(value, (int, float)) and value >= 0:
        days = {"1w": 5, "1m": 21, "3m": 63}
        return {name: {"long": float(value), "short": float(value)} for name in days}
    return None
