"""Scenario tree: base / upside / downside / tail — triggers, assumptions, invalidation.

Contract: apex/06_forecasting/08_scenarios/CONTEXT.md

Scenario tree ko probability kahani se nahi milti. Har horizon par resolved forward
outcomes ko us waqt ki vol se standardise karte hain:

    eps_j = r_{j, j+h} / (sigma_j * sqrt(h))

aur chaar mutually exclusive zones banate hain (fixed ±1σ / ±2σ, data par fit nahi):

    base      |eps| < 1            upside   1 <= eps < 2
    downside  -2 < eps <= -1       tail     |eps| >= 2

Har scenario ka likelihood us zone ke outcomes ka hissa hai pool mein — Wilson 90%
range ke saath. Gaussian reference (68.3 / 13.6 / 13.6 / 4.6) sirf baseline hai, dawa
nahi. Pool mein sirf woh outcomes hain jo bar `i` tak resolve ho chuke the
(j + h <= i), is liye likelihood point-in-time hai.

Price levels current realized vol (04.06) se bante hain: 1w/1m par 21-din vol, 3m par
63-din vol (09 ka max(21, h) finding). Trigger aur invalidation observable levels hain.
Regime (02), horizon state (01) aur crowding (05) assumption/link mein aate hain —
likelihood ko positioning se nahi badalte.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from crowding import CrowdingSpec, crowding_state
from market_regime import RegimeSpec, market_regime_state, regime_series
from multi_timeframe import MTFSpec, multi_timeframe_state
from trend_momentum import rows_from_bars
from volatility import VolSpec, vol_state

BASE = "base"
UPSIDE = "upside"
DOWNSIDE = "downside"
TAIL = "tail"
SCENARIO_ORDER = (BASE, UPSIDE, DOWNSIDE, TAIL)

DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63}
TRADING_DAYS = 252

_NORMAL = statistics.NormalDist()
GAUSSIAN_REFERENCE = {
    BASE: round(_NORMAL.cdf(1.0) - _NORMAL.cdf(-1.0), 4),
    UPSIDE: round(_NORMAL.cdf(2.0) - _NORMAL.cdf(1.0), 4),
    DOWNSIDE: round(_NORMAL.cdf(-1.0) - _NORMAL.cdf(-2.0), 4),
    TAIL: round(1.0 - (_NORMAL.cdf(2.0) - _NORMAL.cdf(-2.0)), 4),
}


@dataclass(frozen=True)
class ScenarioSpec:
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    band_sigma: float = 1.0
    tail_sigma: float = 2.0
    confidence: float = 0.90
    min_samples: int = 250
    regime_min_samples: int = 60
    min_bars: int = 320
    vol_short_window: int = 21
    vol_long_window: int = 63

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "band_sigma": self.band_sigma,
            "tail_sigma": self.tail_sigma,
            "confidence": self.confidence,
            "min_samples": self.min_samples,
            "regime_min_samples": self.regime_min_samples,
            "min_bars": self.min_bars,
            "vol_short_window": self.vol_short_window,
            "vol_long_window": self.vol_long_window,
            "vol_window_rule": "max(vol_short_window, horizon)",
            "vol_basis_rule": "short for horizon <= 21 bars, long for horizon > 21 bars",
        }


def bars_through(bars, as_of):
    cutoff = str(as_of)[:10]
    out = []
    for bar in bars:
        day = str(bar.get("time", ""))[:10]
        if day and day <= cutoff:
            out.append(bar)
    return out


def daily_sigmas(rows, window):
    """sigma[i] = bar i par khatam hone wali `window` log returns ka stdev; warna None."""
    out = [None] * len(rows)
    returns = []
    for index in range(1, len(rows)):
        previous = rows[index - 1]["close"]
        current = rows[index]["close"]
        if previous <= 0 or current <= 0:
            returns.append(None)
            continue
        returns.append(math.log(current / previous))
        chunk = [value for value in returns[-window:] if value is not None]
        if len(returns) >= window and len(chunk) == window:
            sigma = statistics.stdev(chunk)
            out[index] = sigma if sigma > 0 else None
    return out


def standardised_outcomes(rows, horizon, sigmas):
    """eps[j] = forward log return / (sigma[j] * sqrt(h)); sirf resolved outcomes."""
    out = [None] * len(rows)
    root = math.sqrt(horizon)
    for index in range(len(rows) - horizon):
        sigma = sigmas[index]
        if not sigma:
            continue
        start = rows[index]["close"]
        end = rows[index + horizon]["close"]
        if start <= 0 or end <= 0:
            continue
        out[index] = math.log(end / start) / (sigma * root)
    return out


def classify_eps(value, band_sigma, tail_sigma):
    if value >= tail_sigma or value <= -tail_sigma:
        return TAIL
    if value >= band_sigma:
        return UPSIDE
    if value <= -band_sigma:
        return DOWNSIDE
    return BASE


def partition(values, band_sigma, tail_sigma):
    counts = {name: 0 for name in SCENARIO_ORDER}
    tail_down = 0
    tail_up = 0
    for value in values:
        name = classify_eps(value, band_sigma, tail_sigma)
        counts[name] += 1
        if name == TAIL:
            if value < 0:
                tail_down += 1
            else:
                tail_up += 1
    counts["n"] = len(values)
    counts["tail_down"] = tail_down
    counts["tail_up"] = tail_up
    return counts


def wilson_interval(successes, n, confidence):
    """Wilson score interval for a binomial share — chhote n par bhi theek."""
    if n <= 0:
        return None
    z = _NORMAL.inv_cdf(0.5 + confidence / 2.0)
    share = successes / n
    denominator = 1.0 + z * z / n
    center = (share + z * z / (2.0 * n)) / denominator
    half = z * math.sqrt((share * (1.0 - share) + z * z / (4.0 * n)) / n) / denominator
    return [round(max(0.0, center - half), 3), round(min(1.0, center + half), 3)]


def regime_by_index(rows, regime_spec=None):
    """02 ka online regime label har bar par (jahan pura ho)."""
    regime_spec = regime_spec or RegimeSpec()
    pairs = [(row["date"], row["close"]) for row in rows]
    label = {
        entry["date"]: entry["regime"]
        for entry in regime_series(pairs, regime_spec)
        if entry.get("regime")
    }
    return [label.get(row["date"]) for row in rows]


def _likelihood(
    count, cell_count, pool_n, horizon, outcomes_through, spec, cell_n, regime, gaussian_reference
):
    share = count / pool_n
    out = {
        "available": True,
        "basis": "realized_standardized_outcomes",
        "pool_n": pool_n,
        "effective_n": round(pool_n / horizon, 1),
        "outcomes_through": outcomes_through,
        "realized_share": round(share, 3),
        "range": wilson_interval(count, pool_n, spec.confidence),
        "confidence": spec.confidence,
        "gaussian_reference": gaussian_reference,
    }
    if regime and cell_n >= spec.regime_min_samples:
        out["conditional_on_regime"] = {
            "available": True,
            "regime": regime,
            "n": cell_n,
            "realized_share": round(cell_count / cell_n, 3),
            "range": wilson_interval(cell_count, cell_n, spec.confidence),
        }
    else:
        out["conditional_on_regime"] = {
            "available": False,
            "regime": regime,
            "n": cell_n,
            "reason": (
                f"regime cell mein {cell_n} resolved outcomes; {spec.regime_min_samples} chahiye"
                if regime
                else "is bar par regime label available nahi"
            ),
        }
    return out


def _positioning_context(crowding):
    if not crowding or not crowding.get("available"):
        return {
            "available": False,
            "reason": (crowding or {}).get("reason", "crowding record diya nahi gaya"),
        }
    positioning = crowding.get("positioning") or {}
    scenarios = crowding.get("scenarios") or {}
    return {
        "available": True,
        "label": crowding.get("label"),
        "score": crowding.get("score"),
        "driver_category": positioning.get("driver_category"),
        "net_side": positioning.get("net_side"),
        "percentile": positioning.get("percentile"),
        "squeeze_side": scenarios.get("squeeze_side"),
        "trapped": (crowding.get("price") or {}).get("trapped"),
        "report_date": positioning.get("report_date"),
        "lag_days": positioning.get("lag_days"),
        "timing": (crowding.get("timing") or {}).get("reason"),
    }


def _positioning_link(scenario, context):
    if not context.get("available"):
        return {"available": False, "reason": context.get("reason")}
    label = context.get("label")
    active = label in ("crowded", "extreme")
    squeeze = context.get("squeeze_side")
    net_side = context.get("net_side")
    if scenario == BASE:
        relation = "neutral"
        note = (
            "crowded book ka unwind range tod sakta hai"
            if active
            else "positioning light/building — squeeze risk likelihood mein count nahi"
        )
    elif scenario == TAIL:
        relation = "amplifier" if active else "neutral"
        note = (
            f"crowding {label}, net {net_side} — trigger aane par move amplify ho sakta hai"
            if active
            else f"crowding {label} — tail share sirf realized distribution se aaya hai"
        )
    else:
        want = "long" if scenario == UPSIDE else "short"
        if active and squeeze == want:
            relation = "tailwind"
            note = f"crowding {label}, net {net_side} — squeeze {squeeze} taraf push karega"
        elif active:
            relation = "headwind"
            note = (
                f"crowding {label}, net {net_side} — squeeze risk {squeeze} taraf hai, {want} taraf nahi"
            )
        else:
            relation = "neutral"
            note = f"crowding {label} — koi squeeze edge report nahi hua"
    return {
        "available": True,
        "label": label,
        "score": context.get("score"),
        "net_side": net_side,
        "squeeze_side": squeeze,
        "report_date": context.get("report_date"),
        "lag_days": context.get("lag_days"),
        "relation": relation,
        "note": note,
        "timing": "positioning trigger nahi deti; sirf condition",
    }


def _state_link(label, scenario):
    wanted = {BASE: "flat", UPSIDE: "up", DOWNSIDE: "down"}.get(scenario)
    agrees = None
    if scenario != TAIL and label is not None and wanted is not None:
        agrees = label == wanted
    return {"state_label": label, "agrees": agrees}


def _price(close, pct):
    return round(close * math.exp(pct / 100.0), 5)


def _scenario(
    name,
    levels_pct,
    levels_price,
    likelihood,
    assumption,
    trigger,
    invalidation,
    label,
    positioning_link,
):
    if name == BASE:
        direction = "range"
        band = [levels_pct["down"], levels_pct["up"]]
        prices = [levels_price["down"], levels_price["up"]]
    elif name == UPSIDE:
        direction = "up"
        band = [levels_pct["up"], levels_pct["tail_high"]]
        prices = [levels_price["up"], levels_price["tail_high"]]
    elif name == DOWNSIDE:
        direction = "down"
        band = [levels_pct["tail_low"], levels_pct["down"]]
        prices = [levels_price["tail_low"], levels_price["down"]]
    else:
        direction = "both"
        band = {
            "lower": [None, levels_pct["tail_low"]],
            "upper": [levels_pct["tail_high"], None],
        }
        prices = {
            "lower": [None, levels_price["tail_low"]],
            "upper": [levels_price["tail_high"], None],
        }
    return {
        "direction": direction,
        "return_band_pct": band,
        "price_band": prices,
        "trigger": trigger,
        "assumption": assumption,
        "invalidation": invalidation,
        "likelihood": likelihood,
        "state_link": _state_link(label, name),
        "positioning_link": positioning_link,
    }


def horizon_tree(
    rows,
    index,
    horizon,
    sigmas,
    regime_labels,
    spec,
    *,
    horizon_name=None,
    annualised_vol_pct=None,
    vol_basis=None,
    vol_window=None,
    regime=None,
    state_label=None,
    positioning=None,
    jump_context=None,
):
    """Ek horizon ka scenario tree bar `index` par — sirf pichhle resolved outcomes se."""
    sigma_index = sigmas[index] if index < len(sigmas) else None
    if not sigma_index:
        return {"days": horizon, "available": False, "reason": "is bar par vol compute nahi hui"}

    eps = standardised_outcomes(rows, horizon, sigmas)
    upto = index - horizon
    pool = []
    pool_regimes = []
    for spot in range(spec.vol_short_window, upto + 1):
        if spot >= len(eps):
            break
        value = eps[spot]
        if value is None:
            continue
        pool.append(value)
        pool_regimes.append(regime_labels[spot] if spot < len(regime_labels) else None)
    if len(pool) < spec.min_samples:
        return {
            "days": horizon,
            "available": False,
            "reason": f"pool mein {len(pool)} resolved outcomes; {spec.min_samples} chahiye",
        }

    if annualised_vol_pct is None:
        annualised_vol_pct = sigma_index * math.sqrt(TRADING_DAYS) * 100.0
        vol_basis = "short" if horizon <= spec.vol_short_window else "long"
        vol_window = max(spec.vol_short_window, horizon)
    scale_pct = annualised_vol_pct * math.sqrt(horizon / TRADING_DAYS)

    current_regime = regime_labels[index] if index < len(regime_labels) else None
    cell_values = [
        value for value, label in zip(pool, pool_regimes) if current_regime and label == current_regime
    ]

    band = spec.band_sigma
    tail = spec.tail_sigma
    counts = partition(pool, band, tail)
    cell_counts = partition(cell_values, band, tail)
    close = rows[index]["close"]
    levels_pct = {
        "tail_low": round(-tail * scale_pct, 4),
        "down": round(-band * scale_pct, 4),
        "up": round(band * scale_pct, 4),
        "tail_high": round(tail * scale_pct, 4),
    }
    levels_price = {key: _price(close, value) for key, value in levels_pct.items()}
    outcomes_through = rows[index]["date"]

    likelihoods = {
        name: _likelihood(
            counts[name],
            cell_counts[name],
            len(pool),
            horizon,
            outcomes_through,
            spec,
            len(cell_values),
            current_regime,
            GAUSSIAN_REFERENCE[name],
        )
        for name in SCENARIO_ORDER
    }
    likelihoods[TAIL]["tail_split"] = {
        "down_share": round(counts["tail_down"] / len(pool), 3),
        "up_share": round(counts["tail_up"] / len(pool), 3),
    }

    jumps = jump_context or {}
    jump_count = jumps.get("count")
    jump_per_year = jumps.get("per_year")
    jump_share = jumps.get("share_of_variance")
    jump_z = jumps.get("threshold_z", 4.0)
    regime_label = regime if regime else "unavailable"
    vol_regime = jumps.get("vol_regime", "unavailable")
    expansion = jumps.get("expansion", "unavailable")
    label = state_label

    assumptions = {
        BASE: (
            f"regime '{regime_label}' barqarar rahe aur vol {annualised_vol_pct:.2f}% annualised "
            f"({vol_basis} window) ke qareeb rahe; koi jump ±{tail:g}σ se bahar nahi"
        ),
        UPSIDE: (
            f"upside ko continue karne ke liye horizon state '{label}' aur regime '{regime_label}' "
            f"ka saath chahiye; trigger level ke ooper vol expansion confirm kare"
        ),
        DOWNSIDE: (
            f"downside ko continue karne ke liye horizon state '{label}' aur regime '{regime_label}' "
            f"ka saath chahiye; trigger level ke neeche vol expansion confirm kare"
        ),
        TAIL: (
            f"jump risk live hai: {jump_count} historical jumps ({jump_per_year}/yr) ne "
            f"{jump_share:.1%} variance uthaya; vol regime '{vol_regime}', expansion '{expansion}'"
            if jump_count is not None and jump_share is not None
            else f"jump history available nahi; vol regime '{vol_regime}'"
        ),
    }

    triggers = {
        BASE: {
            "type": "band_hold",
            "condition": (
                f"daily close {levels_price['down']}..{levels_price['up']} ke andar rahe "
                f"agle {horizon} bars tak"
            ),
            "levels_price": [levels_price["down"], levels_price["up"]],
            "levels_pct": [levels_pct["down"], levels_pct["up"]],
        },
        UPSIDE: {
            "type": "breakout_up",
            "condition": (
                f"daily close {levels_price['up']} ke ooper (+{band:g}σ, {levels_pct['up']:+.2f}%)"
            ),
            "level_price": levels_price["up"],
            "level_pct": levels_pct["up"],
        },
        DOWNSIDE: {
            "type": "breakdown",
            "condition": (
                f"daily close {levels_price['down']} ke neeche (-{band:g}σ, {levels_pct['down']:+.2f}%)"
            ),
            "level_price": levels_price["down"],
            "level_pct": levels_pct["down"],
        },
        TAIL: {
            "type": "jump_or_extreme",
            "condition": (
                f"daily close {levels_price['tail_low']} se neeche ya {levels_price['tail_high']} "
                f"se ooper (±{tail:g}σ) ya 04.06 jump test |r| > {jump_z:g} * local sigma"
            ),
            "levels_price": {"low": levels_price["tail_low"], "high": levels_price["tail_high"]},
            "levels_pct": {"low": levels_pct["tail_low"], "high": levels_pct["tail_high"]},
            "jump_test": f"|return| > {jump_z:g} * local volatility",
            "jump_evidence": {
                "count": jump_count,
                "per_year": jump_per_year,
                "share_of_variance": jump_share,
                "biggest": jumps.get("biggest", [])[:3],
            },
        },
    }

    invalidations = {
        BASE: {
            "type": "band_break",
            "condition": (
                f"daily close {levels_price['down']}..{levels_price['up']} band se bahar"
            ),
            "levels_price": [levels_price["down"], levels_price["up"]],
        },
        UPSIDE: {
            "type": "failed_breakout",
            "condition": f"daily close wapas {levels_price['up']} ke neeche",
            "level_price": levels_price["up"],
        },
        DOWNSIDE: {
            "type": "failed_breakdown",
            "condition": f"daily close wapas {levels_price['down']} ke ooper",
            "level_price": levels_price["down"],
        },
        TAIL: {
            "type": "no_tail",
            "condition": (
                f"{horizon} bars baad move ±{band:g}σ band ke andar rahe aur koi jump "
                f"z>{jump_z:g} na aaye"
            ),
            "levels_price": [levels_price["down"], levels_price["up"]],
        },
    }

    scenarios = {}
    for name in SCENARIO_ORDER:
        scenarios[name] = _scenario(
            name,
            levels_pct,
            levels_price,
            likelihoods[name],
            assumptions[name],
            triggers[name],
            invalidations[name],
            label,
            _positioning_link(name, positioning or {"available": False, "reason": "positioning diya nahi gaya"}),
        )

    return {
        "days": horizon,
        "available": True,
        "scale": {
            "vol_basis": vol_basis,
            "vol_window": vol_window,
            "annualised_vol_pct": round(annualised_vol_pct, 3),
            "scale_pct": round(scale_pct, 4),
            "band_sigma": band,
            "tail_sigma": tail,
        },
        "pool": {
            "n": len(pool),
            "effective_n": round(len(pool) / horizon, 1),
            "outcomes_through": outcomes_through,
        },
        "scenarios": scenarios,
    }


LIMITS = {
    "likelihood_not_story": "shares realized standardized outcomes se hain; trigger/assumption text se nahi",
    "overlapping": "h-bar forward outcomes overlap karte hain — effective_n = pool_n / h",
    "gaussian_reference": "68.3 / 13.6 / 13.6 / 4.6 sirf baseline hai; realized share isse hat sakta hai",
    "fixed_bands": "±1σ aur ±2σ thresholds pehle se tay hain, data par fit nahi",
    "vol_basis": "1w/1m par 21-din vol, 3m par 63-din vol (09 ka max(21, h) rule)",
    "triggers_not_signals": "levels observable hain; scenario ka hona trade signal nahi",
    "conditional_thin": f"regime cell chhota ho to conditional share unavailable — guess nahi",
    "positioning_lag": "COT report lag ke saath aati hai; crowding vulnerability hai, timing nahi",
    "gross_of_costs": "bands gross log-returns ke hain; spread/slippage alag lagega",
    "point_in_time": "pool sirf resolved outcomes (j + h <= i); as_of ke baad ke bars state nahi badalte",
}


def scenario_state(
    pair,
    bars,
    as_of,
    crowding=None,
    spec=None,
    regime_spec=None,
    mtf_spec=None,
    vol_spec=None,
):
    """Poora scenario tree ek pair ke liye (per horizon, koi merged probability nahi)."""
    spec = spec or ScenarioSpec()
    regime_spec = regime_spec or RegimeSpec()
    mtf_spec = mtf_spec or MTFSpec()
    vol_spec = vol_spec or VolSpec()
    day = str(as_of)[:10]
    rows = rows_from_bars(bars, day)
    if len(rows) < spec.min_bars:
        return {
            "pair": pair,
            "as_of": day,
            "available": False,
            "reason": f"only {len(rows)} bars; {spec.min_bars} needed",
            "horizons": {},
            "spec": spec.to_dict(),
            "limits": LIMITS,
        }

    filtered = bars_through(bars, day)
    vol = vol_state(pair, filtered, day, spec=vol_spec)
    if not vol.get("available"):
        return {
            "pair": pair,
            "as_of": day,
            "available": False,
            "reason": f"volatility unavailable: {vol.get('reason')}",
            "horizons": {},
            "spec": spec.to_dict(),
            "limits": LIMITS,
        }

    regime_state = market_regime_state(pair, filtered, day, regime_spec)
    mtf = multi_timeframe_state(pair, filtered, day, mtf_spec)
    labels = {
        name: item.get("label")
        for name, item in (mtf.get("horizons") or {}).items()
        if item.get("available")
    } if mtf.get("available") else {}
    regime_labels = regime_by_index(rows, regime_spec)

    realized = vol["realized"]
    jumps = vol.get("jumps") or {}
    jump_context = {
        "count": jumps.get("count"),
        "per_year": jumps.get("per_year"),
        "share_of_variance": jumps.get("share_of_variance"),
        "threshold_z": jumps.get("threshold_z", vol_spec.jump_z),
        "biggest": jumps.get("biggest", []),
        "vol_regime": vol.get("regime"),
        "expansion": (vol.get("expansion") or {}).get("label"),
    }
    positioning = _positioning_context(crowding)
    current_regime = regime_state.get("regime") if regime_state.get("available") else None

    horizons = {}
    for name, horizon in spec.horizons.items():
        window = max(spec.vol_short_window, horizon)
        sigmas = daily_sigmas(rows, window)
        if horizon <= spec.vol_short_window:
            vol_basis = "short"
            vol_window = spec.vol_short_window
            annualised = realized["short"]
        else:
            vol_basis = "long"
            vol_window = spec.vol_long_window
            annualised = realized["long"]
        horizons[name] = horizon_tree(
            rows,
            len(rows) - 1,
            horizon,
            sigmas,
            regime_labels,
            spec,
            horizon_name=name,
            annualised_vol_pct=annualised,
            vol_basis=vol_basis,
            vol_window=vol_window,
            regime=current_regime,
            state_label=labels.get(name),
            positioning=positioning,
            jump_context=jump_context,
        )

    return {
        "pair": pair,
        "as_of": day,
        "available": any(item.get("available") for item in horizons.values()),
        "data_through": rows[-1]["date"],
        "observations": len(rows),
        "period": [rows[0]["date"], rows[-1]["date"]],
        "reference": {"date": rows[-1]["date"], "close": rows[-1]["close"]},
        "context": {
            "regime": {
                "available": bool(regime_state.get("available")),
                "regime": regime_state.get("regime"),
                "trend": regime_state.get("trend"),
                "vol_regime": regime_state.get("vol_regime"),
                "features": regime_state.get("features"),
                "transition_alert": (regime_state.get("transitions") or {}).get("transition_alert"),
                "flip_rate": (regime_state.get("transitions") or {}).get("flip_rate"),
                "reason": regime_state.get("reason"),
            },
            "volatility": {
                "available": True,
                "short_vol": realized.get("short"),
                "long_vol": realized.get("long"),
                "short_window": realized.get("short_window"),
                "long_window": realized.get("long_window"),
                "history_percentile": realized.get("history_percentile"),
                "regime": vol.get("regime"),
                "expansion": vol.get("expansion"),
                "jumps": {
                    "count": jump_context["count"],
                    "per_year": jump_context["per_year"],
                    "share_of_variance": jump_context["share_of_variance"],
                    "threshold_z": jump_context["threshold_z"],
                },
            },
            "timeframe": {
                "available": bool(mtf.get("available")),
                "labels": labels,
                "conflicts": mtf.get("conflicts", []) if mtf.get("available") else [],
                "reason": mtf.get("reason"),
            },
            "positioning": positioning,
        },
        "horizons": horizons,
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }
