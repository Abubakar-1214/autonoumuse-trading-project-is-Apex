"""Risk limits aur constraint gate — exposure, correlation, VaR/CVaR limits + verdict.

Contract: apex/07_strategy/09_risk_limits/CONTEXT.md

Ek deterministic, versioned policy ke against 07.08 portfolio proposals ko naapta hai:

    policy        exposure caps (gross / net / instrument / currency / cluster),
                  per-trade risk, VaR/CVaR budget, carry-crash stress, daily loss,
                  drawdown stop, event blackout — pct_equity aur quote_currency dono
                  units mein
    VaR/CVaR      07.06 daily bars se historical quantile returns (point-in-time,
                  as_of tak), horizon-scaled sqrt(days); joint history se correlation
                  credit, warna standalone sum
    correlation   cluster: cross-asset stable driver (04.07) ya shared currency leg
                  ya empirical return correlation; unstable driver link nahi
    tail          06.05 carry crash episodes (worst day / worst 5-day) se stress
    verdict       per proposal: allowed | capped (size_factor + adjusted_notional) |
                  blocked (reasons)
    account       account equity / peak / day P&L Layer 08 ke paas hain — available:
                  false; drawdown/daily-loss checks `unavailable` (invent nahi)

Koi proposal na ho to verdicts khali hain — status `no_proposals`, number invent nahi.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

DIRECTION_SIGN = {"long": 1, "short": -1}
HORIZONS = ("1w", "1m", "3m")
HORIZON_DAYS = {"1w": 5, "1m": 21, "3m": 63}
METALS = ("XAU", "XAG", "XPT", "XPD")
EXPOSURE_UNITS = ("quote_currency", "pct_equity")

# Cross-asset / spillover node names -> instrument symbol.
NODE_ALIASES = {
    "XAUUSD": ("XAUUSD", "GOLD", "XAU"),
    "EURUSD": ("EURUSD",),
}

HIGH_IMPACT_EVENT_TYPES = (
    "cpi_yoy",
    "cpi_mom",
    "core_cpi",
    "policy_rate",
    "fomc",
    "nfp",
    "nonfarm_payrolls",
    "gdp",
    "pce",
    "unemployment_rate",
)

LIMITS = {
    "policy_is_deterministic": "policy versioned hai; koi strategy ya signal isay override nahi kar sakta",
    "verdict_binding": "08 portfolio construction aur 10 decision gate isi verdict par chalte hain: capped trim, blocked drop",
    "equity_unavailable": "account equity / peak equity / day P&L Layer 08 ke paas hain — drawdown stop aur daily loss check `unavailable`, number invent nahi",
    "holdings_unavailable": "current open positions / fills record nahi — limits proposed book par evaluate hote hain, maujooda book par nahi",
    "var_method": "historical quantile VaR/CVaR daily bars se (as_of tak), joint history se correlation credit; overlap na ho to standalone sum (koi diversification credit nahi)",
    "horizon_scaling": "VaR/CVaR sqrt(horizon_days) se scale hote hain — auto-correlation / vol clustering se tail under-state ho sakta hai",
    "tail_stress": "06.05 carry crash episodes ek scenario hain, probability nahi; absolute worst episode dono sides par lagaya jata hai",
    "cluster_evidence": "cluster sirf stable evidence se: cross-asset stable driver (|r| >= threshold) ya shared currency leg ya empirical return correlation",
    "event_blackout": "events feed sparse ho to blackout `unverified` hota hai (known high-impact event window par hi block); farzi khali calendar nahi",
    "holiday_calendar": "holiday file load nahi — market-open sirf FX week session se; holiday par iliquid market open samajhne ka risk record mein hai",
    "point_in_time": "sirf as_of ya usse pehle ke records aur bars; stale/future source refuse",
    "no_invented_numbers": "koi proposal na ho to verdicts khali; account state na ho to drawdown/daily-loss check unavailable",
}


@dataclass(frozen=True)
class RiskPolicy:
    version: str = "v1"
    max_risk_per_trade_pct: float = 1.0
    max_gross_exposure: float = 20.0
    max_net_exposure: float = 15.0
    max_per_instrument_pct: float = 10.0
    max_per_currency_pct: float = 15.0
    max_cluster_pct: float = 12.0
    var_limit_pct: float = 2.0
    cvar_limit_pct: float = 3.0
    stress_limit_pct: float = 5.0
    daily_loss_limit_pct: float = 2.0
    max_drawdown_pct: float = 8.0
    max_gross_notional: float = 200000.0
    max_net_notional: float = 150000.0
    max_instrument_notional: float = 100000.0
    max_currency_notional: float = 150000.0
    max_cluster_notional: float = 120000.0
    var_limit_notional: float = 4000.0
    cvar_limit_notional: float = 6000.0
    stress_limit_notional: float = 10000.0
    var_confidence: float = 0.95
    var_lookback_days: int = 250
    var_min_observations: int = 60
    cluster_correlation_threshold: float = 0.5
    event_blackout_minutes: int = 30
    fail_closed_on_unverifiable_limit: bool = False
    max_source_age_days: int = 7

    def to_dict(self):
        return {
            "version": self.version,
            "unit_basis": {
                "pct_equity": {
                    "max_risk_per_trade_pct": self.max_risk_per_trade_pct,
                    "max_gross_exposure": self.max_gross_exposure,
                    "max_net_exposure": self.max_net_exposure,
                    "max_per_instrument_pct": self.max_per_instrument_pct,
                    "max_per_currency_pct": self.max_per_currency_pct,
                    "max_cluster_pct": self.max_cluster_pct,
                    "var_limit_pct": self.var_limit_pct,
                    "cvar_limit_pct": self.cvar_limit_pct,
                    "stress_limit_pct": self.stress_limit_pct,
                },
                "quote_currency": {
                    "max_gross_notional": self.max_gross_notional,
                    "max_net_notional": self.max_net_notional,
                    "max_instrument_notional": self.max_instrument_notional,
                    "max_currency_notional": self.max_currency_notional,
                    "max_cluster_notional": self.max_cluster_notional,
                    "var_limit_notional": self.var_limit_notional,
                    "cvar_limit_notional": self.cvar_limit_notional,
                    "stress_limit_notional": self.stress_limit_notional,
                },
            },
            "daily_loss_limit_pct": self.daily_loss_limit_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "var_confidence": self.var_confidence,
            "var_lookback_days": self.var_lookback_days,
            "var_min_observations": self.var_min_observations,
            "cluster_correlation_threshold": self.cluster_correlation_threshold,
            "event_blackout_minutes": self.event_blackout_minutes,
            "high_impact_event_types": list(HIGH_IMPACT_EVENT_TYPES),
            "fail_closed_on_unverifiable_limit": self.fail_closed_on_unverifiable_limit,
            "max_source_age_days": self.max_source_age_days,
        }

    def digest(self):
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class RiskLimitsSpec:
    horizons: tuple = HORIZONS
    horizon_days: dict = field(default_factory=lambda: dict(HORIZON_DAYS))
    metals: tuple = METALS
    node_aliases: dict = field(default_factory=lambda: dict(NODE_ALIASES))
    high_impact_event_types: tuple = HIGH_IMPACT_EVENT_TYPES

    def to_dict(self):
        return {
            "horizons": list(self.horizons),
            "horizon_days": dict(self.horizon_days),
            "direction_sign": dict(DIRECTION_SIGN),
            "exposure_units": list(EXPOSURE_UNITS),
            "metals": list(self.metals),
            "node_aliases": {k: list(v) for k, v in self.node_aliases.items()},
            "high_impact_event_types": list(self.high_impact_event_types),
            "proposal_contract": (
                "instrument, horizon, direction (long|short), notional (quote_currency) or "
                "notional_pct (pct_equity), optional strategy_id/candidate_id/risk_pct"
            ),
            "verdict_values": ["allowed", "capped", "blocked"],
            "gate_order": [
                "proposal_valid",
                "unit",
                "market_open",
                "event_blackout",
                "drawdown_stop",
                "daily_loss",
                "exposure_caps",
                "var_cvar",
                "stress",
            ],
            "cap_rule": "deterministic sorted (instrument, horizon, strategy_id, direction, candidate_id); scale to min headroom, bisection for VaR/CVaR",
        }


# ------------------------------------------------------------------------ helpers


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _round(value, digits=6):
    if value is None:
        return None
    return round(float(value), digits)


def _day(value):
    if not value:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parse_dt(value):
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _fresh(source_date, day, spec_policy):
    left, right = _day(source_date), _day(day)
    if left is None or right is None:
        return None
    age = (right - left).days
    if age < 0 or age > spec_policy.max_source_age_days:
        return None
    return age


def _usable(record, day, policy, label):
    if not isinstance(record, dict):
        return None, f"no {label} record"
    if record.get("available") is False:
        return None, record.get("reason") or f"{label} unavailable"
    source_date = record.get("as_of") or record.get("date")
    if source_date and _fresh(source_date, day, policy) is None:
        return None, f"{label} record dated {source_date} is stale or future as of {day}"
    return record, None


def _currency_kind(ccy, spec):
    return "metal" if ccy in spec.metals else "currency"


# ------------------------------------------------------------------- return series


def return_series(bars, as_of, lookback):
    """Point-in-time daily simple % returns: bars with time <= as_of, last `lookback`."""
    if not isinstance(bars, list):
        return []
    rows = []
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        stamp = bar.get("time") or bar.get("date")
        close = _num(bar.get("close"))
        day = _day(stamp)
        if day is None or close is None or close <= 0:
            continue
        if day > _day(as_of):
            continue
        rows.append((day, close))
    rows.sort(key=lambda item: item[0])
    series = []
    for index in range(1, len(rows)):
        prev_close = rows[index - 1][1]
        close = rows[index][1]
        series.append((rows[index][0], (close / prev_close - 1.0) * 100.0))
    if lookback and lookback > 0:
        series = series[-int(lookback):]
    return series


def _quantile(ordered, probability):
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * probability
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] + (ordered[high] - ordered[low]) * weight


def var_cvar(pnl_values, confidence=0.95):
    """Historical quantile VaR/CVaR (positive = loss) from P&L numbers."""
    values = [_num(item) for item in (pnl_values or [])]
    values = [item for item in values if item is not None]
    if not values:
        return {
            "available": False,
            "n": 0,
            "var": None,
            "cvar": None,
            "var_pct": None,
            "cvar_pct": None,
            "quantile_probability": None,
            "tail_count": 0,
            "reason": "no historical observations",
        }
    confidence = confidence if 0.0 < confidence < 1.0 else 0.95
    ordered = sorted(values)
    probability = 1.0 - confidence
    cut = _quantile(ordered, probability)
    tail = [item for item in ordered if item <= cut]
    var = max(0.0, -cut)
    cvar = max(0.0, -(sum(tail) / len(tail)))
    return {
        "available": True,
        "n": len(ordered),
        "var": _round(var),
        "cvar": _round(cvar),
        "quantile_probability": probability,
        "tail_count": len(tail),
        "reason": None,
    }


def standalone_risk(series, lookback, min_obs, confidence):
    """Single-instrument VaR/CVaR as % of notional + worst day / worst 5-day move."""
    if not series:
        return {
            "available": False,
            "n": 0,
            "as_of": None,
            "reason": "no daily bars on or before as_of",
        }
    recent = series[-int(lookback):] if lookback else series
    if len(recent) < min_obs:
        return {
            "available": False,
            "n": len(recent),
            "as_of": recent[-1][0].isoformat(),
            "reason": f"only {len(recent)} daily observations (< {min_obs} minimum)",
        }
    stats = var_cvar([item[1] for item in recent], confidence)
    returns = [item[1] for item in series]
    worst_day = min(returns) if returns else None
    worst_5day = None
    window = 5
    if len(returns) >= window:
        worst_5day = min(
            (1.0 + returns[i] / 100.0) * (1.0 + returns[i + 1] / 100.0)
            * (1.0 + returns[i + 2] / 100.0) * (1.0 + returns[i + 3] / 100.0)
            * (1.0 + returns[i + 4] / 100.0) - 1.0
            for i in range(len(returns) - window + 1)
        ) * 100.0
    return {
        "available": True,
        "n": stats["n"],
        "as_of": recent[-1][0].isoformat(),
        "var_1d_pct": _round(stats["var"], 4),
        "cvar_1d_pct": _round(stats["cvar"], 4),
        "tail_count": stats["tail_count"],
        "worst_day_pct": _round(worst_day, 4),
        "worst_5day_pct": _round(worst_5day, 4),
        "reason": None,
    }


# ------------------------------------------------------------------- market risk


def _crash_tail(carry_record, day, policy):
    record, why = _usable(carry_record, day, policy, "carry_premium")
    if record is None:
        return {"available": False, "as_of": None, "reason": why}
    crash = record.get("crash_risk") or {}
    episodes = [item for item in (crash.get("episodes") or []) if isinstance(item, dict)]
    worst_day = None
    for item in episodes:
        value = _num(item.get("return_pct"))
        if value is not None and (worst_day is None or abs(value) > abs(worst_day)):
            worst_day = value
    worst_5day = None
    for item in crash.get("worst_5day_episodes") or []:
        if not isinstance(item, dict):
            continue
        value = _num(item.get("return_pct"))
        if value is not None and (worst_5day is None or abs(value) > abs(worst_5day)):
            worst_5day = value
    jumps = crash.get("jumps") or {}
    return {
        "available": True,
        "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
        "label": crash.get("label"),
        "worst_day_return_pct": worst_day,
        "worst_day_abs_pct": _round(abs(worst_day), 4) if worst_day is not None else None,
        "worst_5day_return_pct": worst_5day,
        "worst_5day_abs_pct": _round(abs(worst_5day), 4) if worst_5day is not None else None,
        "adverse_jumps": jumps.get("against_carry"),
        "total_jumps": jumps.get("total"),
        "basis": "carry_crash_episodes_06_05",
        "note": "episodes carry-side crash returns hain; stress symmetric (absolute worst) lagta hai",
        "reason": None,
    }


def stress_factor(instrument, crash, standalone):
    """Absolute worst 5-day tail move (% of notional) for symmetric stress."""
    if crash and crash.get("available") and crash.get("worst_5day_abs_pct") is not None:
        worst_day = crash.get("worst_day_abs_pct") or 0.0
        return max(crash["worst_5day_abs_pct"], worst_day), crash.get("basis")
    if standalone and standalone.get("available") and standalone.get("worst_5day_pct") is not None:
        return abs(standalone["worst_5day_pct"]), "bars_worst_5day"
    return None, "unavailable"


def _aligned_pnl(positions, returns, lookback, min_obs):
    if not positions:
        return [], "empty"
    symbols = [item["instrument"] for item in positions]
    for symbol in symbols:
        if symbol not in returns or not returns[symbol]:
            return None, f"no return history for {symbol}"
    common = set(returns[symbols[0]])
    for symbol in symbols[1:]:
        common &= set(returns[symbol])
    dates = sorted(common)[-int(lookback):] if lookback else sorted(common)
    if len(dates) < min_obs:
        return None, f"joint history only {len(dates)} observations (< {min_obs})"
    pnl = []
    for day in dates:
        total = 0.0
        for item in positions:
            total += item["sign"] * item["notional"] * returns[item["instrument"]][day] / 100.0
        pnl.append(total)
    return pnl, "joint_history"


def portfolio_risk(positions, returns, standalone, policy, horizon="1w", spec=None):
    """1-day + horizon-scaled portfolio VaR/CVaR in the notional exponent unit."""
    if not positions:
        days = (spec or RiskLimitsSpec()).horizon_days.get(horizon, 1)
        return {
            "available": True,
            "basis": "empty",
            "n": 0,
            "var_1d": 0.0,
            "cvar_1d": 0.0,
            "horizon": horizon,
            "horizon_days": days,
            "scale": _round(days ** 0.5, 4),
            "var": 0.0,
            "cvar": 0.0,
            "reason": None,
        }
    spec = spec or RiskLimitsSpec()
    days = spec.horizon_days.get(horizon, 1)
    scale = days ** 0.5
    pnl, basis = _aligned_pnl(positions, returns, policy.var_lookback_days, policy.var_min_observations)
    if pnl is not None:
        stats = var_cvar(pnl, policy.var_confidence)
        result = {
            "available": stats["available"],
            "basis": "historical_quantile_joint_history",
            "n": stats["n"],
            "var_1d": stats["var"],
            "cvar_1d": stats["cvar"],
            "reason": stats["reason"],
        }
    else:
        missing = [item["instrument"] for item in positions if item["instrument"] not in returns or not returns[item["instrument"]]]
        var_sum, cvar_sum, n_min, ok = 0.0, 0.0, None, True
        for item in positions:
            stats = standalone.get(item["instrument"])
            if not stats or not stats.get("available"):
                ok = False
                break
            var_sum += abs(item["notional"]) * (stats["var_1d_pct"] or 0.0) / 100.0
            cvar_sum += abs(item["notional"]) * (stats["cvar_1d_pct"] or 0.0) / 100.0
            n_min = stats["n"] if n_min is None else min(n_min, stats["n"])
        if ok:
            result = {
                "available": True,
                "basis": "standalone_sum_no_correlation_credit",
                "n": n_min,
                "var_1d": _round(var_sum),
                "cvar_1d": _round(cvar_sum),
                "reason": None if not missing else f"joint history unavailable ({basis}) — standalone sum",
            }
        else:
            result = {
                "available": False,
                "basis": "unavailable",
                "n": 0,
                "var_1d": None,
                "cvar_1d": None,
                "reason": "no return history for every position — VaR/CVaR cannot be computed",
            }
    result["horizon"] = horizon
    result["horizon_days"] = days
    result["scale"] = _round(scale, 4)
    if result.get("available"):
        result["var"] = _round(result["var_1d"] * scale)
        result["cvar"] = _round(result["cvar_1d"] * scale)
    else:
        result["var"] = None
        result["cvar"] = None
    return result


# ------------------------------------------------------------------------- policy


def policy_caps(policy, unit):
    if unit == "pct_equity":
        return {
            "gross": policy.max_gross_exposure,
            "net": policy.max_net_exposure,
            "instrument": policy.max_per_instrument_pct,
            "currency": policy.max_per_currency_pct,
            "cluster": policy.max_cluster_pct,
            "var": policy.var_limit_pct,
            "cvar": policy.cvar_limit_pct,
            "stress": policy.stress_limit_pct,
        }
    return {
        "gross": policy.max_gross_notional,
        "net": policy.max_net_notional,
        "instrument": policy.max_instrument_notional,
        "currency": policy.max_currency_notional,
        "cluster": policy.max_cluster_notional,
        "var": policy.var_limit_notional,
        "cvar": policy.cvar_limit_notional,
        "stress": policy.stress_limit_notional,
    }


# ------------------------------------------------------------------------ clusters


def _node_map(instruments, spec):
    nodes = {}
    for symbol in instruments:
        names = {symbol}
        names.update(spec.node_aliases.get(symbol, ()))
        for name in names:
            nodes[str(name).upper()] = symbol
    return nodes


def _stable_drivers(record, policy):
    drivers = {}
    for item in record.get("drivers") or []:
        if not isinstance(item, dict) or not item.get("driver"):
            continue
        corr = _num(item.get("correlation"))
        if corr is None:
            continue
        label = item.get("label")
        if label == "stable" and abs(corr) >= policy.cluster_correlation_threshold:
            drivers[str(item["driver"]).upper()] = corr
    return drivers


def _return_correlation(left, right, returns, min_obs):
    series_left, series_right = returns.get(left) or {}, returns.get(right) or {}
    common = sorted(set(series_left) & set(series_right))
    if len(common) < min_obs:
        return None, len(common)
    xs = [series_left[day] for day in common]
    ys = [series_right[day] for day in common]
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x <= 0 or var_y <= 0:
        return None, n
    return _round(cov / (var_x * var_y) ** 0.5, 4), n


def build_clusters(instruments, legs_map, cross_asset, returns, day, policy, spec):
    instruments = sorted(instruments)
    nodes = _node_map(instruments, spec)
    drivers_by_inst = {}
    for symbol in instruments:
        record = (cross_asset or {}).get(symbol)
        usable, why = _usable(record, day, policy, "cross_asset")
        if usable is not None:
            drivers_by_inst[symbol] = _stable_drivers(usable, policy)

    parent = {symbol: symbol for symbol in instruments}

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    pairs = {}
    for i, left in enumerate(instruments):
        for right in instruments[i + 1:]:
            bases = []
            evidence = {}
            left_drivers = drivers_by_inst.get(left, {})
            right_drivers = drivers_by_inst.get(right, {})
            for symbol, drivers in ((left, left_drivers), (right, right_drivers)):
                other = right if symbol == left else left
                for driver, corr in sorted(drivers.items()):
                    if nodes.get(driver) == other:
                        bases.append(f"cross_asset_driver:{driver.lower()}")
                        evidence["cross_asset_driver"] = {
                            "instrument": symbol,
                            "driver": driver.lower(),
                            "correlation": corr,
                        }
            shared_drivers = sorted(set(left_drivers) & set(right_drivers))
            for driver in shared_drivers:
                corr_left, corr_right = left_drivers[driver], right_drivers[driver]
                if corr_left * corr_right > 0:
                    bases.append(f"shared_stable_driver:{driver.lower()}")
                    evidence["shared_stable_driver"] = {
                        "driver": driver.lower(),
                        "correlations": {left: corr_left, right: corr_right},
                    }
            legs_left = legs_map.get(left) or {}
            legs_right = legs_map.get(right) or {}
            shared_legs = sorted(
                {legs_left.get("base"), legs_left.get("quote")}
                & {legs_right.get("base"), legs_right.get("quote")}
                - {None}
            )
            for leg in shared_legs:
                bases.append(f"shared_currency_leg:{leg}")
            if shared_legs:
                evidence["shared_currency_leg"] = shared_legs
            corr, overlap = _return_correlation(left, right, returns, policy.var_min_observations)
            evidence["return_correlation"] = {"correlation": corr, "overlap": overlap}
            if corr is not None and abs(corr) >= policy.cluster_correlation_threshold:
                bases.append(f"return_correlation:{corr}")
            linked = bool(bases)
            pairs[f"{left}|{right}"] = {
                "instruments": [left, right],
                "linked": linked,
                "bases": bases,
                "evidence": evidence,
            }
            if linked:
                union(left, right)

    members = {}
    for symbol in instruments:
        members.setdefault(find(symbol), []).append(symbol)
    clusters, cluster_of = [], {}
    for index, key in enumerate(sorted(members, key=lambda item: members[item][0])):
        cluster_id = f"cluster_{index + 1}"
        group = members[key]
        basis = sorted(
            {
                base
                for pair in pairs.values()
                if pair["linked"] and len(set(pair["instruments"]) & set(group)) == 2
                for base in pair["bases"]
            }
        )
        clusters.append({"cluster_id": cluster_id, "members": group, "basis": basis})
        for symbol in group:
            cluster_of[symbol] = cluster_id
    return {
        "threshold": policy.cluster_correlation_threshold,
        "pairs": pairs,
        "clusters": clusters,
        "cluster_of": cluster_of,
    }


# ------------------------------------------------------------------------- gates


def _market_gate(day, at, spec):
    try:
        import trading_calendar

        moment = at or datetime(int(str(day)[:4]), int(str(day)[5:7]), int(str(day)[8:10]), 12, 0, tzinfo=timezone.utc)
        is_open = bool(trading_calendar.fx_market_open(moment))
        return {
            "available": True,
            "status": "open" if is_open else "closed",
            "basis": "trading_calendar.fx_market_open",
            "at": moment.isoformat(),
            "holiday_calendar": False,
            "reason": None if is_open else "FX week session closed at evaluation time",
        }
    except Exception:
        day_obj = _day(day)
        weekday = day_obj.weekday() if day_obj else None
        is_open = weekday is not None and weekday <= 4
        return {
            "available": True,
            "status": "open" if is_open else "closed",
            "basis": "weekday_only_fallback",
            "at": None,
            "holiday_calendar": False,
            "reason": None if is_open else "weekend — market closed",
        }


def _account_gate(account, policy):
    if not isinstance(account, dict):
        return {
            "available": False,
            "equity": None,
            "peak_equity": None,
            "day_pnl_pct": None,
            "drawdown_pct": None,
            "drawdown_limit_pct": policy.max_drawdown_pct,
            "daily_loss_limit_pct": policy.daily_loss_limit_pct,
            "drawdown_breached": None,
            "daily_loss_breached": None,
            "reason": "account equity / peak / day P&L unavailable — Layer 08 (Risk, Execution & Trade Lifecycle) owns the account; drawdown stop and daily loss limit cannot be verified",
        }
    equity = _num(account.get("equity"))
    peak = _num(account.get("peak_equity"))
    day_pnl_pct = _num(account.get("day_pnl_pct"))
    drawdown = None
    if equity is not None and peak is not None and peak > 0:
        drawdown = (peak - equity) / peak * 100.0
    drawdown_breached = None if drawdown is None else bool(drawdown > policy.max_drawdown_pct)
    daily_loss_breached = None if day_pnl_pct is None else bool(day_pnl_pct <= -policy.daily_loss_limit_pct)
    missing = []
    if equity is None or peak is None:
        missing.append("equity/peak_equity")
    if day_pnl_pct is None:
        missing.append("day_pnl_pct")
    return {
        "available": not missing,
        "equity": equity,
        "peak_equity": peak,
        "day_pnl_pct": day_pnl_pct,
        "drawdown_pct": _round(drawdown, 4),
        "drawdown_limit_pct": policy.max_drawdown_pct,
        "daily_loss_limit_pct": policy.daily_loss_limit_pct,
        "drawdown_breached": drawdown_breached,
        "daily_loss_breached": daily_loss_breached,
        "reason": None if not missing else "missing account fields: " + ", ".join(missing),
    }


def _event_gate(events, day, at, policy, spec):
    day_obj = _day(day)
    if not isinstance(events, list):
        return {
            "available": False,
            "active": False,
            "mode": "none",
            "events_considered": 0,
            "high_impact_events": [],
            "window_minutes": policy.event_blackout_minutes,
            "reason": "no events feed record — blackout unverified",
        }
    high_types = {item.lower() for item in spec.high_impact_event_types}
    relevant = []
    for event in events:
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("event_type") or "").lower()
        if event_type not in high_types:
            continue
        scheduled = _parse_dt(event.get("scheduled_at") or event.get("time"))
        if scheduled is None:
            continue
        if at is not None:
            delta = abs((scheduled - at).total_seconds()) / 60.0
            if delta <= policy.event_blackout_minutes:
                relevant.append(
                    {
                        "event_type": event_type,
                        "currency": event.get("currency"),
                        "scheduled_at": scheduled.isoformat(),
                        "minutes_from_evaluation": _round(delta, 2),
                    }
                )
        else:
            if day_obj is not None and scheduled.date() == day_obj:
                relevant.append(
                    {
                        "event_type": event_type,
                        "currency": event.get("currency"),
                        "scheduled_at": scheduled.isoformat(),
                        "minutes_from_evaluation": None,
                    }
                )
    return {
        "available": True,
        "active": bool(relevant),
        "mode": "time_window" if at is not None else "day_level",
        "events_considered": len([item for item in events if isinstance(item, dict)]),
        "high_impact_events": relevant,
        "window_minutes": policy.event_blackout_minutes,
        "reason": (
            f"high-impact event within {policy.event_blackout_minutes} min of evaluation — new trade blocked"
            if relevant
            else "no high-impact event in blackout window"
        ),
    }


# -------------------------------------------------------------------- proposals


def normalise_proposal(raw, unit_hint, day, policy, spec):
    """(proposal, None) ya (None, reason, detail)."""
    if not isinstance(raw, dict):
        return None, "proposal_invalid", "proposal is not an object"
    instrument = raw.get("instrument") or raw.get("pair")
    if not instrument:
        return None, "proposal_invalid", "proposal has no instrument"
    direction = str(raw.get("direction") or raw.get("side") or "").lower()
    if direction not in DIRECTION_SIGN:
        return None, "proposal_invalid", f"direction {raw.get('direction')!r} is not long/short"
    horizon = raw.get("horizon")
    if horizon not in spec.horizons:
        return None, "proposal_invalid", f"horizon {horizon!r} not in {list(spec.horizons)}"
    notional, unit = None, None
    for key, key_unit in (
        ("notional", "quote_currency"),
        ("notional_usd", "quote_currency"),
        ("notional_pct", "pct_equity"),
        ("weight_pct", "pct_equity"),
    ):
        value = _num(raw.get(key))
        if value is not None:
            notional, unit = value, key_unit
            break
    if notional is None:
        return None, "proposal_invalid", "proposal has no numeric notional"
    if notional <= 0:
        return None, "proposal_invalid", f"notional {notional} is not positive"
    if unit_hint and unit_hint != unit:
        return None, "proposal_invalid", f"proposal unit {unit} differs from portfolio unit {unit_hint}"
    candidate_id = raw.get("candidate_id") or raw.get("target_id")
    strategy_id = raw.get("strategy_id") or raw.get("hypothesis_id") or raw.get("strategy")
    return {
        "candidate_id": candidate_id or f"{instrument}|{horizon}|{strategy_id or 'none'}|{direction}",
        "target_id": raw.get("target_id"),
        "instrument": instrument,
        "horizon": horizon,
        "direction": direction,
        "sign": DIRECTION_SIGN[direction],
        "notional": _round(notional),
        "notional_unit": unit,
        "strategy_id": strategy_id,
        "risk_pct": _num(raw.get("risk_pct")),
    }, None, None


def proposals_from_portfolio(portfolio, day, policy, spec):
    """07.08 portfolio target record -> (proposals, bad, info)."""
    record, why = _usable(portfolio, day, policy, "portfolio_target")
    if record is None:
        return [], [], {
            "available": False,
            "status": "unavailable",
            "as_of": str(portfolio.get("as_of"))[:10] if isinstance(portfolio, dict) and portfolio.get("as_of") else None,
            "reason": why,
        }
    as_of = str(record.get("as_of"))[:10] if record.get("as_of") else None
    unit = record.get("exposure_unit") or "quote_currency"
    targets = [item for item in (record.get("targets") or []) if isinstance(item, dict)]
    info = {
        "available": True,
        "as_of": as_of,
        "status": record.get("status"),
        "empty": bool(record.get("empty")),
        "exposure_unit": unit,
        "target_count": len(targets),
        "reason": record.get("reason"),
    }
    if not targets:
        return [], [], info
    proposals, bad = [], []
    for row in targets:
        proposal, reason, detail = normalise_proposal(row, unit, day, policy, spec)
        if proposal is not None:
            proposals.append(proposal)
        else:
            bad.append(
                {
                    "candidate_id": row.get("target_id") or row.get("candidate_id"),
                    "instrument": row.get("instrument"),
                    "horizon": row.get("horizon"),
                    "direction": row.get("direction"),
                    "stage": "proposal_valid",
                    "reason": reason,
                    "detail": detail,
                }
            )
    return proposals, bad, info


# -------------------------------------------------------------------- evaluation


def _book_state():
    return {"gross": 0.0, "net": 0.0, "instrument": {}, "currency": {}, "cluster": {}}


def _book_positions(accepted):
    return [
        {"instrument": item["instrument"], "sign": item["sign"], "notional": item["notional"]}
        for item in accepted
    ]


def _stress_existing(positions, stress_by_inst):
    total = 0.0
    for item in positions:
        factor = stress_by_inst.get(item["instrument"])
        if factor is None:
            continue
        total += abs(item["notional"]) * factor / 100.0
    return total


def _check_row(name, unit, value, limit, status, detail=None, applied=None):
    return {
        "check": name,
        "unit": unit,
        "value": _round(value),
        "limit": _round(limit) if limit is not None else None,
        "status": status,
        "applied": _round(applied) if applied is not None else None,
        "detail": detail,
    }


def _solve_scale(positions_with_scale, returns, standalone, policy, horizon, spec, caps):
    """Largest s in [0, 1] such that VaR/CVaR at horizon stay within caps."""
    def within(scale):
        trial = []
        for item in positions_with_scale:
            if item.get("scale_key"):
                trial.append(
                    {
                        "instrument": item["instrument"],
                        "sign": item["sign"],
                        "notional": item["notional"] * scale,
                    }
                )
            else:
                trial.append(
                    {
                        "instrument": item["instrument"],
                        "sign": item["sign"],
                        "notional": item["notional"],
                    }
                )
        risk = portfolio_risk(trial, returns, standalone, policy, horizon, spec)
        if not risk.get("available"):
            return None, risk
        ok = risk["var"] <= caps["var"] + 1e-9 and risk["cvar"] <= caps["cvar"] + 1e-9
        return ok, risk

    ok_full, risk_full = within(1.0)
    if ok_full is None:
        return None, None, None, risk_full
    if ok_full:
        return 1.0, risk_full, risk_full, True
    low, high = 0.0, 1.0
    for _ in range(48):
        mid = (low + high) / 2.0
        ok_mid, _ = within(mid)
        if ok_mid:
            low = mid
        else:
            high = mid
    ok_low, risk_low = within(low)
    return low, risk_low, risk_full, False


def evaluate_proposals(
    proposals,
    day,
    *,
    returns,
    standalone,
    clusters,
    legs_map,
    stress_by_inst,
    gates,
    policy,
    spec,
    unit="quote_currency",
):
    """Deterministic order mein proposals ko limits ke against naapta hai."""
    caps = policy_caps(policy, unit)
    accepted = []
    book = _book_state()
    verdicts = []

    ordered = sorted(
        proposals,
        key=lambda item: (
            item["instrument"],
            item["horizon"],
            item["strategy_id"] or "",
            item["direction"],
            item["candidate_id"],
        ),
    )

    for proposal in ordered:
        checks = []
        reasons = []
        # ---- non-cappable global gates
        if gates["market_open"]["status"] != "open":
            reasons.append("market_closed")
        if gates["event_blackout"]["active"]:
            reasons.append("event_blackout")
        account = gates["account"]
        if account.get("drawdown_breached"):
            reasons.append("drawdown_stop_breached")
        if account.get("daily_loss_breached"):
            reasons.append("daily_loss_limit_breached")
        if policy.fail_closed_on_unverifiable_limit and not account.get("available"):
            reasons.append("account_state_unavailable")
        if reasons:
            verdicts.append(
                {
                    "candidate_id": proposal["candidate_id"],
                    "target_id": proposal.get("target_id"),
                    "instrument": proposal["instrument"],
                    "horizon": proposal["horizon"],
                    "direction": proposal["direction"],
                    "strategy_id": proposal["strategy_id"],
                    "notional_requested": proposal["notional"],
                    "notional_unit": unit,
                    "notional": proposal["notional"],
                    "adjusted_notional": 0.0,
                    "size_factor": 0.0,
                    "verdict": "blocked",
                    "blocking": True,
                    "reason": f"blocked by {', '.join(reasons)}",
                    "reasons": reasons,
                    "checks": checks,
                    "var": None,
                }
            )
            continue

        instrument = proposal["instrument"]
        sign = proposal["sign"]
        notional = proposal["notional"]
        horizon = proposal["horizon"]
        legs = legs_map.get(instrument) or {}
        currencies = [item for item in (legs.get("base"), legs.get("quote")) if item]
        cluster = clusters["cluster_of"].get(instrument)

        scale_limit = 1.0
        binding = []
        cappable_breaches = []

        # ---- per-trade risk
        risk_pct = proposal.get("risk_pct")
        if risk_pct is not None:
            if risk_pct > policy.max_risk_per_trade_pct:
                factor = policy.max_risk_per_trade_pct / risk_pct
                if factor < scale_limit:
                    scale_limit = max(0.0, factor)
                    binding = ["risk_per_trade"]
                elif abs(factor - scale_limit) < 1e-9:
                    binding.append("risk_per_trade")
                cappable_breaches.append(
                    _check_row(
                        "risk_per_trade",
                        "pct_equity",
                        risk_pct,
                        policy.max_risk_per_trade_pct,
                        "breach",
                        "proposal risk_pct above policy maximum",
                    )
                )
            else:
                checks.append(
                    _check_row(
                        "risk_per_trade",
                        "pct_equity",
                        risk_pct,
                        policy.max_risk_per_trade_pct,
                        "pass",
                    )
                )
        else:
            checks.append(
                _check_row(
                    "risk_per_trade",
                    "pct_equity",
                    None,
                    policy.max_risk_per_trade_pct,
                    "unavailable",
                    "proposal has no risk_pct",
                )
            )

        # ---- exposure caps (linear headroom)
        headroom = {}
        if caps["gross"] is not None:
            headroom["gross_exposure"] = caps["gross"] - book["gross"]
        if caps["net"] is not None:
            headroom["net_exposure"] = caps["net"] - sign * book["net"]
        if caps["instrument"] is not None:
            headroom["instrument_exposure"] = caps["instrument"] - book["instrument"].get(instrument, 0.0)
        for ccy in currencies:
            if caps["currency"] is not None:
                key = f"currency_exposure:{ccy}"
                headroom[key] = caps["currency"] - book["currency"].get(ccy, 0.0)
        if caps["cluster"] is not None and cluster:
            headroom["cluster_exposure"] = caps["cluster"] - book["cluster"].get(cluster, 0.0)

        for name, head in sorted(headroom.items()):
            limit = {
                "gross_exposure": caps["gross"],
                "net_exposure": caps["net"],
                "instrument_exposure": caps["instrument"],
                "cluster_exposure": caps["cluster"],
            }.get(name, caps["currency"])
            value = notional if name not in ("net_exposure",) else abs(book["net"] + sign * notional)
            if head < notional - 1e-9:
                factor = max(0.0, head) / notional if notional else 0.0
                if factor < scale_limit - 1e-9:
                    scale_limit = factor
                    binding = [name]
                elif abs(factor - scale_limit) < 1e-9:
                    binding.append(name)
                cappable_breaches.append(_check_row(name, unit, value, limit, "breach"))
            else:
                checks.append(_check_row(name, unit, value, limit, "pass"))

        # ---- stress (linear headroom)
        stress_pct = stress_by_inst.get(instrument)
        if caps["stress"] is not None and stress_pct is not None:
            existing_stress = _stress_existing(_book_positions(accepted), stress_by_inst)
            unit_loss = notional * stress_pct / 100.0
            head = caps["stress"] - existing_stress
            value = existing_stress + unit_loss
            if value > caps["stress"] + 1e-9:
                factor = max(0.0, head) / unit_loss if unit_loss > 0 else 0.0
                if factor < scale_limit - 1e-9:
                    scale_limit = factor
                    binding = ["stress_5d"]
                elif abs(factor - scale_limit) < 1e-9:
                    binding.append("stress_5d")
                cappable_breaches.append(
                    _check_row(
                        "stress_5d",
                        unit,
                        value,
                        caps["stress"],
                        "breach",
                        f"{instrument} carry crash worst 5-day move {stress_pct}% of notional (symmetric scenario)",
                    )
                )
            else:
                checks.append(
                    _check_row(
                        "stress_5d",
                        unit,
                        value,
                        caps["stress"],
                        "pass",
                        f"{instrument} carry crash worst 5-day move {stress_pct}% of notional (symmetric scenario)",
                    )
                )
        else:
            checks.append(
                _check_row(
                    "stress_5d",
                    unit,
                    None,
                    caps["stress"],
                    "unavailable",
                    "no carry crash tail record or bars for instrument",
                )
            )

        # ---- VaR / CVaR (joint history)
        base_positions = [
            {"instrument": item["instrument"], "sign": item["sign"], "notional": item["notional"], "scale_key": False}
            for item in accepted
        ]
        scale_var, risk_at_scale, risk_full, within_full = _solve_scale(
            base_positions
            + [{"instrument": instrument, "sign": sign, "notional": notional, "scale_key": True}],
            returns,
            standalone,
            policy,
            horizon,
            spec,
            caps,
        )
        if risk_full is None or not risk_full.get("available"):
            checks.append(_check_row("var", unit, None, caps["var"], "unavailable", (risk_full or {}).get("reason")))
            checks.append(_check_row("cvar", unit, None, caps["cvar"], "unavailable", "VaR unavailable"))
            var_full = None
        else:
            trial_full = base_positions + [
                {"instrument": instrument, "sign": sign, "notional": notional, "scale_key": True}
            ]
            risk_probe = portfolio_risk(
                [{"instrument": item["instrument"], "sign": item["sign"], "notional": item["notional"]} for item in trial_full],
                returns,
                standalone,
                policy,
                horizon,
                spec,
            )
            var_full = risk_probe
            if within_full:
                checks.append(
                    _check_row(
                        "var",
                        unit,
                        risk_full["var"],
                        caps["var"],
                        "pass",
                        f"{horizon} horizon = 1d {risk_full['var_1d']} x sqrt({risk_full['horizon_days']})",
                    )
                )
                checks.append(
                    _check_row("cvar", unit, risk_full["cvar"], caps["cvar"], "pass")
                )
            else:
                factor = max(0.0, scale_var) if scale_var is not None else 0.0
                if factor < scale_limit - 1e-9:
                    scale_limit = factor
                    binding = ["var" if risk_probe["var"] > caps["var"] else "cvar"]
                elif abs(factor - scale_limit) < 1e-9:
                    binding.append("var" if risk_probe["var"] > caps["var"] else "cvar")
                cappable_breaches.append(
                    _check_row(
                        "var",
                        unit,
                        risk_probe["var"],
                        caps["var"],
                        "breach",
                        f"{horizon} horizon scaled from 1d; basis {risk_probe.get('basis')}",
                    )
                )
                cappable_breaches.append(
                    _check_row("cvar", unit, risk_probe["cvar"], caps["cvar"], "breach")
                )

        # ---- verdict from scale_limit
        if scale_limit <= 1e-9:
            checks.extend(cappable_breaches)
            verdict = {
                "candidate_id": proposal["candidate_id"],
                "target_id": proposal.get("target_id"),
                "instrument": instrument,
                "horizon": horizon,
                "direction": proposal["direction"],
                "strategy_id": proposal["strategy_id"],
                "notional_requested": notional,
                "notional_unit": unit,
                "notional": notional,
                "adjusted_notional": 0.0,
                "size_factor": 0.0,
                "verdict": "blocked",
                "blocking": True,
                "reason": f"no headroom under {', '.join(sorted(set(binding)) or ['cap'])}",
                "reasons": ["cap_no_headroom"] + sorted(set(binding)),
                "checks": checks,
                "var": var_full,
                "cluster": cluster,
            }
            verdicts.append(verdict)
            continue

        capped = scale_limit < 1.0 - 1e-9
        allowed = _round(notional * scale_limit)
        factor = _round(scale_limit, 6)
        if capped:
            checks.extend(cappable_breaches)
            for row in checks:
                if row["status"] == "breach":
                    row["status"] = "capped"
            trial = _book_positions(accepted) + [
                {"instrument": instrument, "sign": sign, "notional": allowed}
            ]
            risk_applied = portfolio_risk(trial, returns, standalone, policy, horizon, spec)
            existing_stress = _stress_existing(_book_positions(accepted), stress_by_inst)
            for row in checks:
                if row["status"] in ("pass", "capped") and row.get("value") is not None:
                    if row["check"] == "stress_5d":
                        row["applied"] = _round(existing_stress + allowed * (stress_pct or 0.0) / 100.0)
                    else:
                        row["applied"] = _round(row["value"] * scale_limit)
                if row["check"] in ("var", "cvar") and risk_applied and risk_applied.get("available"):
                    row["applied"] = risk_applied["var"] if row["check"] == "var" else risk_applied["cvar"]
        else:
            risk_applied = var_full

        # account checks stay unavailable unless Layer 08 state arrived
        checks.append(
            _check_row(
                "drawdown_stop",
                "pct_equity",
                account.get("drawdown_pct"),
                policy.max_drawdown_pct,
                "unavailable" if account.get("drawdown_breached") is None else ("breach" if account.get("drawdown_breached") else "pass"),
                account.get("reason"),
            )
        )
        checks.append(
            _check_row(
                "daily_loss",
                "pct_equity",
                account.get("day_pnl_pct"),
                -policy.daily_loss_limit_pct,
                "unavailable" if account.get("daily_loss_breached") is None else ("breach" if account.get("daily_loss_breached") else "pass"),
                account.get("reason"),
            )
        )
        checks.append(
            _check_row("event_blackout", "boolean", 1.0 if gates["event_blackout"]["active"] else 0.0, 0.0, "pass")
        )
        checks.append(
            _check_row("market_open", "boolean", 1.0 if gates["market_open"]["status"] == "open" else 0.0, 1.0, "pass")
        )

        reasons = sorted({row["check"] for row in checks if row["status"] in ("breach", "capped")})
        verdict_value = "capped" if capped else "allowed"
        verdict = {
            "candidate_id": proposal["candidate_id"],
            "target_id": proposal.get("target_id"),
            "instrument": instrument,
            "horizon": horizon,
            "direction": proposal["direction"],
            "strategy_id": proposal["strategy_id"],
            "notional_requested": notional,
            "notional_unit": unit,
            "notional": allowed,
            "adjusted_notional": allowed,
            "size_factor": factor,
            "verdict": verdict_value,
            "blocking": True,
            "reason": (
                f"capped by {', '.join(sorted(set(binding)))}: {notional} -> {allowed} (size_factor {factor})"
                if capped
                else "within all verifiable limits"
            ),
            "reasons": reasons if capped else [],
            "checks": checks,
            "var": risk_applied,
            "cluster": cluster,
        }
        verdicts.append(verdict)
        accepted.append(
            {
                "candidate_id": proposal["candidate_id"],
                "instrument": instrument,
                "horizon": horizon,
                "direction": proposal["direction"],
                "sign": sign,
                "notional": allowed,
                "legs": currencies,
                "cluster": cluster,
            }
        )
        book["gross"] += allowed
        book["net"] += sign * allowed
        book["instrument"][instrument] = book["instrument"].get(instrument, 0.0) + allowed
        for ccy in currencies:
            book["currency"][ccy] = book["currency"].get(ccy, 0.0) + allowed
        if cluster:
            book["cluster"][cluster] = book["cluster"].get(cluster, 0.0) + allowed

    return verdicts, book, accepted


# ------------------------------------------------------------------------- state


def limits_state(
    day,
    *,
    portfolio=None,
    proposals=None,
    cross_asset=None,
    carry=None,
    strength=None,
    bars=None,
    volatility=None,
    risk_appetite=None,
    events=None,
    at=None,
    legs=None,
    account_state=None,
    spec=None,
    policy=None,
) -> dict:
    """Full risk-limit record for one as-of day. Pure and deterministic."""
    spec = spec or RiskLimitsSpec()
    policy = policy or RiskPolicy()
    cross_asset = cross_asset or {}
    carry = carry or {}
    bars = bars or {}
    volatility = volatility or {}
    legs_map = dict(legs or {})
    day_text = str(day)
    at_dt = _parse_dt(at)

    # ---- proposal source
    from_portfolio = proposals is None
    if from_portfolio:
        proposals_list, bad, portfolio_info = proposals_from_portfolio(portfolio, day, policy, spec)
    else:
        unit_hint = None
        proposals_list, bad = [], []
        for raw in proposals or []:
            proposal, reason, detail = normalise_proposal(raw, unit_hint, day, policy, spec)
            if proposal is not None:
                proposals_list.append(proposal)
            else:
                bad.append(
                    {
                        "candidate_id": raw.get("candidate_id") if isinstance(raw, dict) else None,
                        "instrument": raw.get("instrument") if isinstance(raw, dict) else None,
                        "horizon": raw.get("horizon") if isinstance(raw, dict) else None,
                        "direction": raw.get("direction") if isinstance(raw, dict) else None,
                        "stage": "proposal_valid",
                        "reason": reason,
                        "detail": detail,
                    }
                )
        portfolio_info = {
            "available": True,
            "as_of": None,
            "status": "direct_proposals",
            "empty": not proposals_list,
            "exposure_unit": proposals_list[0]["notional_unit"] if proposals_list else "quote_currency",
            "target_count": len(proposals_list),
            "reason": None,
        }

    instruments = sorted(
        set(portfolio_info.get("instruments") or [])
        | set(legs_map)
        | set(bars)
        | set(cross_asset)
        | set(carry)
        | {item["instrument"] for item in proposals_list}
    )
    if not legs_map:
        legs_map = {symbol: {"base": symbol[:3], "quote": symbol[3:]} for symbol in instruments if len(symbol) == 6}

    # ---- return series + standalone risk
    returns, standalone = {}, {}
    for symbol in instruments:
        series = return_series(bars.get(symbol), day, policy.var_lookback_days)
        returns[symbol] = {stamp.isoformat(): value for stamp, value in series}
        standalone[symbol] = standalone_risk(
            series, policy.var_lookback_days, policy.var_min_observations, policy.var_confidence
        )

    # ---- market risk summary
    market_risk = {}
    stress_by_inst = {}
    crash_tails = {}
    for symbol in instruments:
        crash = _crash_tail(carry.get(symbol), day, policy)
        crash_tails[symbol] = crash
        factor, factor_basis = stress_factor(symbol, crash, standalone[symbol])
        stress_by_inst[symbol] = factor
        base = standalone[symbol]
        horizons = {}
        if base.get("available"):
            for name in spec.horizons:
                scale = spec.horizon_days.get(name, 1) ** 0.5
                horizons[name] = {
                    "scale": _round(scale, 4),
                    "var_pct": _round(base["var_1d_pct"] * scale, 4),
                    "cvar_pct": _round(base["cvar_1d_pct"] * scale, 4),
                }
        market_risk[symbol] = {
            "standalone": base,
            "var_by_horizon_pct": horizons,
            "stress_5d_pct": _round(factor, 4) if factor is not None else None,
            "stress_basis": factor_basis,
        }

    # ---- cross-asset context
    cross_asset_ctx = {}
    for symbol in instruments:
        record, why = _usable(cross_asset.get(symbol), day, policy, "cross_asset")
        if record is None:
            cross_asset_ctx[symbol] = {"available": False, "as_of": None, "reason": why}
            continue
        drivers = []
        for item in record.get("drivers") or []:
            if not isinstance(item, dict) or not item.get("driver"):
                continue
            drivers.append(
                {
                    "driver": item.get("driver"),
                    "correlation": item.get("correlation"),
                    "label": item.get("label"),
                    "stable_evidence": item.get("label") == "stable" and abs(_num(item.get("correlation")) or 0.0) >= policy.cluster_correlation_threshold,
                }
            )
        cross_asset_ctx[symbol] = {
            "available": True,
            "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
            "observations": record.get("observations"),
            "drivers": drivers,
            "note": "driver correlation/beta context hai — instrument-pair correlation nahi",
        }

    strength_ctx = {"available": False, "as_of": None, "reason": "no currency_strength record"}
    strength_record, strength_why = _usable(strength, day, policy, "currency_strength")
    if strength_record is not None:
        coverage = strength_record.get("coverage") or {}
        limits = strength_record.get("limits") or {}
        strength_ctx = {
            "available": True,
            "as_of": str(strength_record.get("as_of"))[:10] if strength_record.get("as_of") else None,
            "cross_section": bool(coverage.get("cross_section")),
            "pairs_available": list(coverage.get("pairs_available") or []),
            "currencies_present": list(coverage.get("currencies_present") or []),
            "currencies_missing": list(coverage.get("currencies_missing") or []),
            "portfolio_usefulness": limits.get("portfolio_usefulness"),
            "note": "cross_section false hai to strength se correlation/concentration ranking nahi — per-currency exposure look-through se aati hai",
        }
    else:
        strength_ctx["reason"] = strength_why

    risk_appetite_ctx = {"available": False, "as_of": None, "reason": "no risk_appetite record"}
    appetite_record, appetite_why = _usable(risk_appetite, day, policy, "risk_appetite")
    if appetite_record is not None:
        appetite = appetite_record.get("appetite") or {}
        risk_appetite_ctx = {
            "available": True,
            "as_of": str(appetite_record.get("as_of"))[:10] if appetite_record.get("as_of") else None,
            "label": appetite.get("label") if isinstance(appetite, dict) else appetite,
            "agreement": appetite.get("agreement") if isinstance(appetite, dict) else None,
        }
    else:
        risk_appetite_ctx["reason"] = appetite_why

    volatility_ctx = {}
    for symbol in instruments:
        record, why = _usable(volatility.get(symbol), day, policy, "volatility")
        if record is None:
            volatility_ctx[symbol] = {"available": False, "as_of": None, "reason": why}
            continue
        realized = record.get("realized") or {}
        volatility_ctx[symbol] = {
            "available": True,
            "as_of": str(record.get("as_of"))[:10] if record.get("as_of") else None,
            "regime": record.get("regime"),
            "realized_short_pct": realized.get("short"),
            "realized_long_pct": realized.get("long"),
            "jumps": (record.get("jumps") or {}).get("count"),
        }

    # ---- clusters
    clusters = build_clusters(instruments, legs_map, cross_asset, returns, day, policy, spec)

    # ---- gates
    gates = {
        "market_open": _market_gate(day, at_dt, spec),
        "event_blackout": _event_gate(events, day, at_dt, policy, spec),
        "account": _account_gate(account_state, policy),
    }

    # ---- unit + verdicts
    units = sorted({item["notional_unit"] for item in proposals_list})
    unit_conflicts = []
    if len(units) > 1:
        keep = units[0]
        keepers = []
        for item in proposals_list:
            if item["notional_unit"] == keep:
                keepers.append(item)
            else:
                unit_conflicts.append(
                    {
                        "candidate_id": item["candidate_id"],
                        "target_id": item.get("target_id"),
                        "instrument": item["instrument"],
                        "horizon": item["horizon"],
                        "direction": item["direction"],
                        "strategy_id": item["strategy_id"],
                        "notional_requested": item["notional"],
                        "notional_unit": item["notional_unit"],
                        "verdict": "blocked",
                        "blocking": True,
                        "reason": "unit_mismatch",
                        "reasons": ["unit_mismatch"],
                        "size_factor": 0.0,
                        "adjusted_notional": 0.0,
                        "checks": [],
                        "var": None,
                    }
                )
        proposals_list = keepers
    unit = units[0] if units else (portfolio_info.get("exposure_unit") or "quote_currency")

    verdicts, book, accepted = evaluate_proposals(
        proposals_list,
        day,
        returns=returns,
        standalone=standalone,
        clusters=clusters,
        legs_map=legs_map,
        stress_by_inst=stress_by_inst,
        gates=gates,
        policy=policy,
        spec=spec,
        unit=unit,
    )
    for item in unit_conflicts:
        verdicts.append(item)

    # invalid proposals become blocked rows too
    invalid_rows = []
    for entry in bad:
        invalid_rows.append(
            {
                "candidate_id": entry.get("candidate_id"),
                "target_id": None,
                "instrument": entry.get("instrument"),
                "horizon": entry.get("horizon"),
                "direction": entry.get("direction"),
                "strategy_id": None,
                "notional_requested": None,
                "notional_unit": unit,
                "notional": None,
                "adjusted_notional": 0.0,
                "size_factor": 0.0,
                "verdict": "blocked",
                "blocking": True,
                "reason": entry.get("reason") or "proposal_invalid",
                "reasons": [entry.get("reason") or "proposal_invalid"],
                "detail": entry.get("detail"),
                "checks": [],
                "var": None,
            }
        )
    verdicts.extend(invalid_rows)

    # ---- final portfolio risk (accepted book) at 1d + per horizon bucket
    accepted_positions = [
        {"instrument": item["instrument"], "sign": item["sign"], "notional": item["notional"]}
        for item in accepted
    ]
    portfolio_1d = portfolio_risk(accepted_positions, returns, standalone, policy, "1w", spec)
    by_horizon = {}
    for name in spec.horizons:
        bucket = [
            {"instrument": item["instrument"], "sign": item["sign"], "notional": item["notional"]}
            for item in accepted
            if item["horizon"] == name
        ]
        risk = portfolio_risk(bucket, returns, standalone, policy, name, spec)
        by_horizon[name] = {
            "positions": len(bucket),
            "gross": _round(sum(item["notional"] for item in bucket)),
            "net": _round(sum(item["sign"] * item["notional"] for item in bucket)),
            "var": risk.get("var"),
            "cvar": risk.get("cvar"),
            "basis": risk.get("basis"),
            "available": risk.get("available"),
        }
    book_risk = {
        "unit": unit,
        "var_1d": portfolio_1d.get("var_1d") if accepted else 0.0,
        "cvar_1d": portfolio_1d.get("cvar_1d") if accepted else 0.0,
        "basis": portfolio_1d.get("basis"),
        "n": portfolio_1d.get("n"),
        "available": True if not accepted else portfolio_1d.get("available"),
        "by_horizon": by_horizon,
        "caps": policy_caps(policy, unit),
    }

    summary = {
        "proposals": len(proposals_list) + len(invalid_rows) + len(unit_conflicts),
        "allowed": sum(1 for row in verdicts if row["verdict"] == "allowed"),
        "capped": sum(1 for row in verdicts if row["verdict"] == "capped"),
        "blocked": sum(1 for row in verdicts if row["verdict"] == "blocked"),
        "accepted_gross": _round(book["gross"]),
        "accepted_net": _round(book["net"]),
        "by_instrument": {k: _round(v) for k, v in sorted(book["instrument"].items())},
        "by_currency": {k: _round(v) for k, v in sorted(book["currency"].items())},
        "by_cluster": {k: _round(v) for k, v in sorted(book["cluster"].items())},
        "gross_utilization": _round(book["gross"] / policy_caps(policy, unit)["gross"], 4)
        if policy_caps(policy, unit)["gross"]
        else None,
        "unverified_checks": [
            "drawdown_stop",
            "daily_loss",
        ]
        if not gates["account"].get("available")
        else [],
    }

    # ---- status
    if not portfolio_info.get("available"):
        available, status = True, "portfolio_unavailable"
        reason = f"07.08 portfolio target unavailable: {portfolio_info.get('reason')}"
    elif not verdicts:
        available, status = True, "no_proposals"
        if from_portfolio:
            reason = (
                f"07.08 portfolio status {portfolio_info.get('status')} "
                f"(targets {portfolio_info.get('target_count', 0)}): "
                f"{portfolio_info.get('reason') or 'no proposals to evaluate'} — no verdict needed, no exposure allowed"
            )
        else:
            reason = "no proposals supplied — nothing to allow or block"
    else:
        available, status = True, "evaluated"
        parts = [
            f"{summary['allowed']} allowed",
            f"{summary['capped']} capped",
            f"{summary['blocked']} blocked",
        ]
        reason = "; ".join(parts)
        if not gates["account"].get("available"):
            reason += "; account equity unavailable (Layer 08) — drawdown stop and daily loss limit unverified"

    # ---- data_through
    dates = []
    if portfolio_info.get("as_of"):
        dates.append(str(portfolio_info["as_of"])[:10])
    for symbol in instruments:
        base = standalone.get(symbol) or {}
        if base.get("available") and base.get("as_of"):
            dates.append(base["as_of"])
        crash = crash_tails.get(symbol) or {}
        if crash.get("available") and crash.get("as_of"):
            dates.append(crash["as_of"])
    if strength_ctx.get("available") and strength_ctx.get("as_of"):
        dates.append(strength_ctx["as_of"])
    data_through = max(dates) if dates else day_text

    policy_dict = policy.to_dict()
    policy_dict["digest"] = policy.digest()
    policy_dict["policy_id"] = "apex.risk_limits.policy"

    return {
        "as_of": day_text,
        "available": available,
        "status": status,
        "reason": reason,
        "data_through": data_through,
        "policy": policy_dict,
        "account": gates["account"],
        "inputs": {
            "portfolio": portfolio_info,
            "instruments": instruments,
            "instrument_legs": {
                symbol: {"base": legs_map[symbol].get("base"), "quote": legs_map[symbol].get("quote")}
                for symbol in instruments
                if symbol in legs_map
            },
            "cross_asset": cross_asset_ctx,
            "carry_crash_tail": crash_tails,
            "currency_strength": strength_ctx,
            "volatility": volatility_ctx,
            "risk_appetite": risk_appetite_ctx,
            "events": {
                "available": gates["event_blackout"]["available"],
                "considered": gates["event_blackout"]["events_considered"],
                "mode": gates["event_blackout"]["mode"],
            },
            "bars": {
                symbol: {
                    "available": bool(returns.get(symbol)),
                    "observations": (standalone.get(symbol) or {}).get("n"),
                    "last_bar": (standalone.get(symbol) or {}).get("as_of"),
                }
                for symbol in instruments
            },
        },
        "market_risk": market_risk,
        "clusters": {
            "threshold": clusters["threshold"],
            "pairs": clusters["pairs"],
            "clusters": clusters["clusters"],
        },
        "gates": gates,
        "verdicts": verdicts,
        "summary": summary,
        "book_risk": book_risk,
        "spec": spec.to_dict(),
        "limits": dict(LIMITS),
    }
