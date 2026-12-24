"""Causal channel checklist — mechanism, evidence level aur falsification test.

Contract: apex/06_forecasting/07_mechanism/CONTEXT.md

Correlation se aage: har price move ke liye paanch channels — rate differential, real
yield, risk appetite, dollar funding, positioning — aur har channel ke saath:

    theory           mechanism kya kehta hai aur kyun
    evidence_level   measured / contradicted / theoretical / untested
    falsification    ek testable implication + woh cheez jo usay ghalat sabit kare

Observational data causality sabit nahi karta. Isliye `causal: false` default hai, aur
"measured" sirf tab hai jab us channel ke **apne** proxy ki captured history mein theory
ka sign mila ho. Theory ko evidence nahi gina jata — woh `theoretical` ya `untested`
rehti hai. Jo cheez theory ke khilaf nikle woh `contradicted` hai, chhupayi nahi jati.
"""

from __future__ import annotations

import math
import statistics
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, timedelta

MEASURED = "measured"
CONTRADICTED = "contradicted"
THEORETICAL = "theoretical"
UNTESTED = "untested"
LEVELS = (MEASURED, CONTRADICTED, THEORETICAL, UNTESTED)

CHANNELS = (
    "rate_differential",
    "real_yield",
    "risk_appetite",
    "dollar_funding",
    "positioning",
)

SUPPORTS = "supports"
CONTRADICTS = "contradicts"
INCONCLUSIVE = "inconclusive"
THIN = "thin"
ABSENT = "absent"

UP = "up"
DOWN = "down"
NEUTRAL = "neutral"
UNAVAILABLE = "unavailable"

HOLDS = "holds_in_capture"
FALSIFIED = "falsified_in_capture"
PENDING = "pending"

# Sirf woh pairs jinka doosra currency maujood hai. Gold ka koi counterparty currency nahi.
PAIR_CURRENCIES = {"EURUSD": ("EUR", "USD")}


@dataclass(frozen=True)
class MechanismSpec:
    min_obs: int = 24
    strength_floor: float = 0.20
    positioning_horizon_days: int = 20
    positioning_crowding_quantile: float = 0.90
    cot_lag_days: int = 3
    min_cot_history: int = 30
    min_months: int = 24
    change_window: int = 3

    def to_dict(self):
        return {
            "min_obs": self.min_obs,
            "strength_floor": self.strength_floor,
            "positioning_horizon_days": self.positioning_horizon_days,
            "positioning_crowding_quantile": self.positioning_crowding_quantile,
            "cot_lag_days": self.cot_lag_days,
            "min_cot_history": self.min_cot_history,
            "min_months": self.min_months,
            "change_window": self.change_window,
        }


def _round(value, places=3):
    return round(value, places) if value is not None else None


def daily_closes(bars, as_of=None):
    """Daily bars -> sorted [(day, close)], sirf as_of tak."""
    cutoff = str(as_of)[:10] if as_of else None
    by_day = {}
    for bar in bars or []:
        close = bar.get("close")
        day = str(bar.get("time", ""))[:10]
        if not close or not day:
            continue
        if cutoff and day > cutoff:
            continue
        try:
            close = float(close)
        except (TypeError, ValueError):
            continue
        if close <= 0:
            continue
        by_day[day] = close
    return sorted(by_day.items())


def monthly_closes(bars, as_of=None):
    """Daily bars -> month-end closes [(YYYY-MM, close)] — wohi shape jo FRED deta hai."""
    closes = {}
    for day, close in daily_closes(bars, as_of):
        closes[day[:7]] = close
    return sorted(closes.items())


def monthly_returns(rows):
    """Month-over-month percentage return, pehla month drop."""
    out = {}
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous:
            out[rows[index][0]] = (rows[index][1] / previous - 1.0) * 100.0
    return out


def upto(rows, as_of):
    """[(period, value)] sirf as_of ke mahine / din tak."""
    cutoff = str(as_of)[:10]
    out = []
    for period, value in rows or []:
        text = str(period)[:10]
        if text > cutoff:
            continue
        try:
            out.append((text, float(value)))
        except (TypeError, ValueError):
            continue
    return sorted(out)


def changes(rows, scale=1.0):
    """Period-over-period change (scale=100 -> basis points for yield levels)."""
    out = {}
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        out[rows[index][0]] = (rows[index][1] - previous) * scale
    return out


def difference(rows_a, rows_b):
    """Do level series ka month-wise farq: a − b."""
    b = dict(rows_b)
    return [(month, value - b[month]) for month, value in rows_a if month in b]


def pearson(xs, ys):
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    dx = [value - mean_x for value in xs]
    dy = [value - mean_y for value in ys]
    numerator = sum(a * b for a, b in zip(dx, dy))
    denominator = math.sqrt(sum(a * a for a in dx) * sum(b * b for b in dy))
    if denominator == 0:
        return None
    return numerator / denominator


def _verdict(r, n, expected_sign, spec):
    if n < spec.min_obs:
        return THIN
    if r is None:
        return INCONCLUSIVE
    if abs(r) >= spec.strength_floor:
        return SUPPORTS if (r > 0) == (expected_sign > 0) else CONTRADICTS
    return INCONCLUSIVE


def _halves(xs, ys, spec):
    if len(xs) < 2 * spec.min_obs:
        return None
    middle = len(xs) // 2
    first = pearson(xs[:middle], ys[:middle])
    second = pearson(xs[middle:], ys[middle:])
    return {
        "first": {"n": middle, "correlation": _round(first)},
        "second": {"n": len(xs) - middle, "correlation": _round(second)},
        "same_sign": (first > 0) == (second > 0) if first is not None and second is not None else None,
    }


def correlation_test(
    name, proxy_map, return_map, expected_sign, spec, scope="direct", signal="", note=None, hit_rate_meaningful=True
):
    """Ek proxy-change series ka next-period return ke saath sign test."""
    months = sorted(set(proxy_map) & set(return_map))
    n = len(months)
    base = {
        "name": name,
        "scope": scope,
        "signal": signal,
        "expected_sign": expected_sign,
        "n": n,
        "min_obs": spec.min_obs,
        "strength_floor": spec.strength_floor,
        "note": note,
    }
    if n == 0:
        base.update(
            {
                "verdict": ABSENT,
                "period": None,
                "correlation": None,
                "hit_rate": None,
                "baseline_up_rate": None,
                "halves": None,
            }
        )
        return base
    xs = [proxy_map[month] for month in months]
    ys = [return_map[month] for month in months]
    r = pearson(xs, ys)
    nonzero = [(x, y) for x, y in zip(xs, ys) if x != 0]
    hits = sum(1 for x, y in nonzero if (y > 0) == ((x * expected_sign) > 0))
    ups = sum(1 for y in ys if y > 0)
    base.update(
        {
            "verdict": _verdict(r, n, expected_sign, spec),
            "period": [months[0], months[-1]],
            "correlation": _round(r),
            "hit_rate": _round(hits / len(nonzero)) if (nonzero and hit_rate_meaningful) else None,
            "baseline_up_rate": _round(ups / n),
            "halves": _halves(xs, ys, spec),
        }
    )
    return base


def _int(record, key):
    try:
        return int(float(record.get(key) or 0))
    except (TypeError, ValueError):
        return 0


def _spec_net(record):
    """Speculative net: TFF (asset_mgr + lev_money + other_rept) ya legacy non-commercial."""
    if "lev_money_positions_long" in record:
        asset = _int(record, "asset_mgr_positions_long") - _int(record, "asset_mgr_positions_short")
        leveraged = _int(record, "lev_money_positions_long") - _int(record, "lev_money_positions_short")
        other = _int(record, "other_rept_positions_long") - _int(record, "other_rept_positions_short")
        return asset + leveraged + other
    if "noncomm_positions_long_all" in record:
        return _int(record, "noncomm_positions_long_all") - _int(record, "noncomm_positions_short_all")
    return 0


def parse_cot(cot_records):
    """COT records -> oldest-first [(report_date, speculative net)], ISO week par deduped."""
    by_week = {}
    for record in cot_records or []:
        day = str(record.get("report_date_as_yyyy_mm_dd", ""))[:10]
        if not day:
            continue
        try:
            week = date.fromisoformat(day).isocalendar()[:2]
        except ValueError:
            continue
        previous = by_week.get(week)
        if previous is None or day > previous[0]:
            by_week[week] = (day, _spec_net(record))
    return sorted(by_week.values())


def positioning_series(daily, cot_rows, spec):
    """Online expanding percentile + forward return rows: [(report_date, percentile, forward %)]."""
    rows = sorted((day, net) for day, net in cot_rows)
    day_list = [day for day, _ in daily]
    observed = []
    for index, (report_date, net) in enumerate(rows):
        if index + 1 < spec.min_cot_history:
            continue
        history = [value for _, value in rows[: index + 1]]
        percentile = sum(1 for value in history if value <= net) / len(history)
        release = (date.fromisoformat(report_date) + timedelta(days=spec.cot_lag_days)).isoformat()
        start = bisect_left(day_list, release)
        if start + spec.positioning_horizon_days >= len(daily):
            continue
        forward = (daily[start + spec.positioning_horizon_days][1] / daily[start][1] - 1.0) * 100.0
        observed.append((report_date, round(percentile, 4), forward))
    return observed


def positioning_test(daily, cot_rows, expected_sign, spec):
    observed = positioning_series(daily, cot_rows, spec)
    n = len(observed)
    signal = (
        f"COT speculative net ka expanding percentile vs forward {spec.positioning_horizon_days}-trading-day return % "
        f"(report date + {spec.cot_lag_days} din lag)"
    )
    base = {
        "name": "cot_net_percentile",
        "scope": "direct",
        "signal": signal,
        "expected_sign": expected_sign,
        "n": n,
        "min_obs": spec.min_obs,
        "strength_floor": spec.strength_floor,
        "note": "weekly reports + overlapping 4-week forward returns; non-overlapping every 4th report bhi diya hai",
    }
    if n == 0:
        base.update(
            {
                "verdict": ABSENT,
                "period": None,
                "correlation": None,
                "hit_rate": None,
                "baseline_up_rate": None,
                "halves": None,
                "extremes": {"n": 0},
                "non_overlapping": {"n": 0, "correlation": None},
            }
        )
        return base

    percentiles = [row[1] for row in observed]
    forwards = [row[2] for row in observed]
    r = pearson(percentiles, forwards)
    high = spec.positioning_crowding_quantile
    low = 1.0 - high
    extreme_rows = []
    for _, percentile, forward in observed:
        if percentile >= high:
            extreme_rows.append((percentile, forward, forward < 0))
        elif percentile <= low:
            extreme_rows.append((percentile, forward, forward > 0))
    rest = [forward for _, percentile, forward in observed if low < percentile < high]
    outliers = [row for row in observed if row[1] >= high or row[1] <= low]
    non_overlapping = observed[::4]
    r_non = pearson([row[1] for row in non_overlapping], [row[2] for row in non_overlapping])

    base.update(
        {
            "verdict": _verdict(r, n, expected_sign, spec),
            "period": [observed[0][0], observed[-1][0]],
            "correlation": _round(r),
            "hit_rate": _round(sum(1 for row in extreme_rows if row[2]) / len(extreme_rows)) if extreme_rows else None,
            "baseline_up_rate": _round(sum(1 for value in forwards if value > 0) / n),
            "halves": _halves(percentiles, forwards, spec),
            "extremes": {
                "n": len(extreme_rows),
                "thresholds": [round(low, 3), round(high, 3)],
                "hit_rate": _round(sum(1 for row in extreme_rows if row[2]) / len(extreme_rows)) if extreme_rows else None,
                "mean_forward_pct": round(statistics.fmean(row[1] for row in extreme_rows), 4) if extreme_rows else None,
                "rest_n": len(rest),
                "rest_mean_forward_pct": round(statistics.fmean(rest), 4) if rest else None,
            },
            "non_overlapping": {
                "n": len(non_overlapping),
                "correlation": _round(r_non),
                "every_weeks": 4,
            },
        }
    )
    return base


def _upstream(context, as_of):
    labels = {
        "curve_usd": "04_rates/01_yield_curve",
        "curve_eur": "04_rates/01_yield_curve",
        "funding": "04_rates/08_dollar_funding",
        "risk": "04_rates/09_risk_appetite",
        "cross_asset": "04_rates/07_cross_asset",
        "crowding": "05_positioning/10_crowding",
    }
    out = {}
    for key, source in labels.items():
        record = (context or {}).get(key)
        if not record:
            out[key] = {"available": False, "source": source, "reason": "record nahi diya gaya"}
        elif str(record.get("as_of", ""))[:10] > as_of:
            out[key] = {"available": False, "source": source, "reason": "record as_of ke baad ka hai"}
        elif not record.get("available", True):
            out[key] = {"available": False, "source": source, "reason": record.get("reason", "upstream record unavailable")}
        else:
            out[key] = {"available": True, "source": source, "as_of": record.get("as_of")}
    return out


def implied_direction(change, expected_sign):
    if change is None or expected_sign is None:
        return UNAVAILABLE
    if change == 0:
        return NEUTRAL
    return UP if change * expected_sign > 0 else DOWN


def _roll_up(tests, applicable=True):
    if not applicable:
        return UNTESTED, "is pair par channel applicable nahi — koi proxy ya test define nahi"
    if not tests or all(test["verdict"] == ABSENT for test in tests):
        return THEORETICAL, "proxy series capture mein nahi — mechanism sirf theory mein hai"
    contradicted = [test for test in tests if test["verdict"] == CONTRADICTS]
    if contradicted:
        detail = ", ".join(f"{t['name']} (r {t['correlation']:+.3f}, n {t['n']})" for t in contradicted)
        return CONTRADICTED, f"theory ke khilaf sign: {detail}"
    supporting = [test for test in tests if test["scope"] == "direct" and test["verdict"] == SUPPORTS]
    if supporting:
        detail = ", ".join(f"{t['name']} (r {t['correlation']:+.3f}, n {t['n']})" for t in supporting)
        return MEASURED, f"direct test theory ka sign deta hai: {detail}"
    details = ", ".join(
        f"{t['name']} {t['verdict']}" + (f" (r {t['correlation']:+.3f}, n {t['n']})" if t.get("correlation") is not None else "")
        for t in tests
    )
    return UNTESTED, f"koi direct test verdict tak nahi pahuncha: {details}"


def _falsification(level, claim, falsified_if):
    status = {MEASURED: HOLDS, CONTRADICTED: FALSIFIED}.get(level, PENDING)
    return {"claim": claim, "falsified_if": falsified_if, "status": status}


def _channel(channel, applicable, theory, expected_sign, proxy, frequency, current, tests, claim, falsified_if):
    level, reason = _roll_up(tests, applicable)
    current = dict(current)
    current["usable"] = level == MEASURED and current.get("available", False) and current.get("direction") in (UP, DOWN, NEUTRAL)
    return {
        "channel": channel,
        "applicable": applicable,
        "theory": theory,
        "expected_sign": expected_sign,
        "proxy": proxy,
        "frequency": frequency,
        "current": current,
        "tests": tests,
        "evidence_level": level,
        "evidence_reason": reason,
        "falsification": _falsification(level, claim, falsified_if),
    }


def _unavailable_current(reason):
    return {"available": False, "direction": UNAVAILABLE, "reason": reason}


def _rate_differential_channel(pair, series, returns_map, context, upstream, as_of_month, spec):
    applicable = pair in PAIR_CURRENCIES
    if not applicable:
        theory = (
            "Gold ka koi counterparty currency nahi — bilateral rate differential is pair par define nahi hota. "
            "Rates ka channel gold ke liye real yield hai (alag channel)."
        )
        return _channel(
            "rate_differential",
            False,
            theory,
            None,
            "USD−EUR 10y yield differential",
            "monthly",
            _unavailable_current("gold par rate differential define nahi hota"),
            [],
            "not applicable: gold has no bilateral rate differential",
            "not applicable",
        )

    us = upto(series.get("us_10y"), as_of_month)
    eur = upto(series.get("eur_10y"), as_of_month)
    diff = difference(us, eur)
    tests = [
        correlation_test(
            "differential_change",
            changes(diff, scale=100.0),
            returns_map,
            -1,
            spec,
            "direct",
            "monthly change in USD−EUR 10y differential (bp) vs next-month return %",
        ),
        correlation_test(
            "us_yield_only",
            changes(us, scale=100.0),
            returns_map,
            -1,
            spec,
            "partial",
            "monthly change in US 10y yield (bp) vs next-month return %",
            note="sirf US leg — differential nahi; EUR yield history maujood nahi",
        ),
    ]

    curve_usd = context.get("curve_usd") if upstream["curve_usd"]["available"] else None
    curve_eur = context.get("curve_eur") if upstream["curve_eur"]["available"] else None
    relative = (curve_usd or {}).get("relative") or {}
    if curve_usd and curve_eur and relative.get("available") and relative.get("long_differential") is not None:
        value = relative["long_differential"]
        change_bp = round(
            (curve_usd.get("long_change_bps") or 0.0) - (curve_eur.get("long_change_bps") or 0.0), 1
        )
        current = {
            "available": True,
            "period": f"{curve_usd.get('period')} / {curve_eur.get('period')}",
            "value": value,
            "value_unit": "pts (USD 10y − EUR 10y)",
            "change": change_bp,
            "change_unit": f"bp over {spec.change_window} months",
            "direction": implied_direction(change_bp, -1),
            "source": "04_rates/01_yield_curve relative (USD long_change_bps − EUR long_change_bps)",
        }
    elif us and eur:
        value = round(diff[-1][1], 3)
        change_bp = round((changes(diff)[diff[-1][0]] if len(diff) > 1 else 0.0) * 100.0, 1)
        current = {
            "available": True,
            "period": diff[-1][0],
            "value": value,
            "value_unit": "pts (USD 10y − EUR 10y)",
            "change": change_bp,
            "change_unit": "bp over 1 month",
            "direction": implied_direction(change_bp, -1),
            "source": "computed from FRED us_10y + EUR 10y monthly closes",
        }
    else:
        current = _unavailable_current("EUR ya US long yield capture maujood nahi")

    theory = (
        "USD−EUR rate differential: agar US yields EUR se zyada tez barhein to dollar-denominated "
        "carry barhta hai aur EURUSD girta hai. Theory: wider USD differential → lower EURUSD. "
        "Caveat: US Treasuries aur AAA euro-area yields credit/liquidity mein mukhtalif hain."
    )
    return _channel(
        "rate_differential",
        True,
        theory,
        -1,
        "USD−EUR 10y yield differential (bps/month)",
        "monthly",
        current,
        tests,
        "USD−EUR 10y differential ka widening EURUSD ko agle mahine neeche le jata hai.",
        "24+ mahinon par differential change aur next-month EURUSD return ka correlation ≥ +0.20 (ulti taraf) ho.",
    )


def _real_yield_channel(pair, series, returns_map, as_of_month, spec):
    rows = upto(series.get("real_yield"), as_of_month)
    changes_bp = changes(rows, scale=100.0)
    test = correlation_test(
        "real_yield_change",
        changes_bp,
        returns_map,
        -1,
        spec,
        "direct",
        "monthly change in US 10y TIPS real yield (bp) vs next-month return %",
        note="US real yield only — EUR real yield capture nahi hua, is liye differential nahi",
    )
    if changes_bp:
        month = max(changes_bp)
        value = rows[-1][1]
        change_bp = round(changes_bp[month], 1)
        current = {
            "available": True,
            "period": month,
            "value": round(value, 3),
            "value_unit": "% (US 10y TIPS)",
            "change": change_bp,
            "change_unit": "bp over 1 month",
            "direction": implied_direction(change_bp, -1),
            "source": "FRED DFII10 monthly",
        }
    else:
        current = _unavailable_current("real yield series capture mein nahi")

    if pair == "XAUUSD":
        theory = (
            "Real yield channel: US 10y real yield ooper jaye to zero-yield gold rakhne ka opportunity "
            "cost barhta hai, aur gold neeche aata hai. Theory: higher real yield → lower gold."
        )
        claim = "US 10y real yield ka monthly rise gold ke agle mahine ke return ko neeche karta hai."
    else:
        theory = (
            "Real yield channel (sirf US leg): US 10y real yield ooper jaye to dollar ka real return barhta "
            "hai aur EURUSD neeche aata hai. EUR real yield capture nahi hua, is liye yeh differential nahi."
        )
        claim = "US 10y real yield ka monthly rise EURUSD ke agle mahine ke return ko neeche karta hai."
    return _channel(
        "real_yield",
        True,
        theory,
        -1,
        "US 10y TIPS real yield (DFII10), monthly change in bp",
        "monthly",
        current,
        [test],
        claim,
        "24+ mahinon par real-yield change aur return ka correlation ≥ +0.20 (theory ka ulta sign) ho.",
    )


def _risk_appetite_channel(pair, series, returns_map, context, upstream, as_of_month, spec):
    vix = upto(series.get("vix"), as_of_month)
    sp500 = upto(series.get("sp500"), as_of_month)
    vix_changes = changes(vix, scale=1.0)
    spx_returns = monthly_returns(sp500)
    if pair == "XAUUSD":
        expected = 1
        theory = (
            "Safe-haven theory: risk-off (VIX up / S&P 500 down) mein gold ki demand barhti hai. "
            "Yeh theory hai — capture mein gold risk asset jaisa behave kar sakta hai, aur tab channel contradicted hoga."
        )
        claim = "VIX ka rise / S&P 500 ka fall gold ke agle mahine ke return ko ooper karta hai."
        falsified_if = "VIX change aur gold return ka correlation ≤ −0.20, ya S&P 500 return aur gold return ka correlation ≥ +0.20 (24+ mahine)."
        spx_expected = -1
    else:
        expected = -1
        theory = (
            "Risk appetite channel: risk-off (VIX up / S&P 500 down) mein dollar haven demand barhti hai "
            "aur EURUSD girta hai. Theory: VIX up → lower EURUSD; S&P 500 up → higher EURUSD."
        )
        claim = "VIX ka rise / S&P 500 ka fall EURUSD ke agle mahine ke return ko neeche karta hai."
        falsified_if = "VIX change aur EURUSD return ka correlation ≥ +0.20, ya S&P 500 return aur EURUSD return ka correlation ≤ −0.20 (24+ mahine)."
        spx_expected = 1
    tests = [
        correlation_test(
            "vix_change",
            vix_changes,
            returns_map,
            expected,
            spec,
            "direct",
            "monthly change in VIX (points) vs next-month return %",
        ),
        correlation_test(
            "sp500_return",
            spx_returns,
            returns_map,
            spx_expected,
            spec,
            "direct",
            "monthly S&P 500 return % vs same-month return % (equity leg of risk appetite)",
        ),
    ]
    if vix_changes:
        month = max(vix_changes)
        change = round(vix_changes[month], 2)
        current = {
            "available": True,
            "period": month,
            "value": round(vix[-1][1], 2),
            "value_unit": "VIX",
            "change": change,
            "change_unit": "points over 1 month",
            "direction": implied_direction(change, expected),
            "source": "FRED VIXCLS monthly",
        }
    else:
        current = _unavailable_current("VIX series capture mein nahi")
    risk = context.get("risk") if upstream["risk"]["available"] else None
    if risk:
        appetite = risk.get("appetite") or {}
        current["upstream_label"] = appetite.get("label")
        current["upstream_agreement"] = appetite.get("agreement")
    return _channel(
        "risk_appetite",
        True,
        theory,
        expected,
        "VIX monthly change + S&P 500 monthly return",
        "monthly",
        current,
        tests,
        claim,
        falsified_if,
    )


def _dollar_funding_channel(pair, series, returns_map, context, upstream, as_of_month, spec):
    dxy = upto(series.get("dxy"), as_of_month)
    dxy_returns = monthly_returns(dxy)
    sofr = upto(series.get("sofr"), as_of_month)
    policy = upto(series.get("policy_rate"), as_of_month)
    policy_map = dict(policy)
    spread = [
        (month, round((value - policy_map[month]) * 100.0, 2))
        for month, value in sofr
        if month in policy_map
    ]
    tests = [
        correlation_test(
            "broad_dollar",
            dxy_returns,
            returns_map,
            -1,
            spec,
            "direct",
            "monthly broad dollar index (DTWEXBGS) return % vs next-month return %",
        ),
        correlation_test(
            "funding_spread_level",
            {month: value for month, value in spread},
            returns_map,
            -1,
            spec,
            "direct",
            "SOFR−EFFR funding spread level (bp) vs next-month return %",
            note="spread level vs return; cross-currency basis capture nahi hua",
            hit_rate_meaningful=False,
        ),
    ]
    direction_source = None
    if dxy_returns:
        month = max(dxy_returns)
        change = round(dxy_returns[month], 3)
        direction_source = "broad dollar monthly return"
    else:
        month = None
        change = None
    spread_now = spread[-1][1] if spread else None
    spread_sorted = sorted(value for _, value in spread)
    spread_percentile = None
    if spread and spread_sorted:
        spread_percentile = round(
            sum(1 for value in spread_sorted if value <= spread_now) / len(spread_sorted), 3
        )
    if month is not None:
        current = {
            "available": True,
            "period": month,
            "value": round(dxy[-1][1], 2),
            "value_unit": "broad dollar index",
            "change": change,
            "change_unit": "% over 1 month",
            "direction": implied_direction(change, -1),
            "funding_spread_bp": spread_now,
            "funding_spread_percentile": spread_percentile,
            "source": "FRED DTWEXBGS + SOFR/EFFR monthly",
        }
    else:
        current = _unavailable_current("dollar ya funding series capture mein nahi")
    funding = context.get("funding") if upstream["funding"]["available"] else None
    if funding:
        current["upstream_cycle"] = (funding.get("cycle") or {}).get("label")
        current["upstream_dollar_regime"] = (funding.get("dollar") or {}).get("regime")
        current["upstream_funding_regime"] = (funding.get("spread") or {}).get("regime")
        if current.get("available") and funding.get("dollar", {}).get("change_3m_pct") is not None:
            change_3m = funding["dollar"]["change_3m_pct"]
            current["direction_3m"] = implied_direction(change_3m, -1)

    target = "gold" if pair == "XAUUSD" else "EURUSD"
    theory = (
        "Dollar funding channel: broad dollar strong + funding tight (SOFR–EFFR spread top decile) = dollar "
        f"squeeze → {target} neeche (dollar ke liye selling pressure). Do leg hain: broad dollar aur funding spread."
    )
    return _channel(
        "dollar_funding",
        True,
        theory,
        -1,
        "broad dollar (DTWEXBGS) monthly return + SOFR−EFFR funding spread",
        "monthly",
        current,
        tests,
        f"Broad dollar ka rise aur funding spread ka tight hona {target} ke agle mahine ke return ko neeche karta hai.",
        "kisi bhi leg par 24+ mahinon mein correlation ≥ +0.20 (theory ka ulta sign) ho.",
    )


def _positioning_channel(pair, daily, cot_rows, as_of_text, spec):
    usable_cot = [(day, net) for day, net in cot_rows if day <= _release_cutoff(as_of_text, spec)]
    test = positioning_test(daily, usable_cot, -1, spec)
    target = "gold" if pair == "XAUUSD" else "EURUSD"
    theory = (
        "Positioning channel (contrarian): speculative COT net long crowded ho to agle 4 hafton mein "
        f"reversion neeche, crowded short ho to ooper. Crowding vulnerability hai, timing nahi; {target} futures "
        "positioning hai, spot FX nahi."
    )
    if usable_cot:
        nets = [net for _, net in usable_cot]
        report_date, net = usable_cot[-1]
        history = nets
        percentile = round(sum(1 for value in history if value <= net) / len(history), 3)
        high = spec.positioning_crowding_quantile
        if len(history) < spec.min_cot_history:
            direction = UNAVAILABLE
            reason = f"history {len(history)} hafte < {spec.min_cot_history}"
        elif percentile >= high:
            direction = DOWN
            reason = None
        elif percentile <= 1.0 - high:
            direction = UP
            reason = None
        else:
            direction = NEUTRAL
            reason = None
        current = {
            "available": direction != UNAVAILABLE,
            "period": report_date,
            "value": percentile,
            "value_unit": "percentile of speculative net (expanding history)",
            "change": None,
            "change_unit": None,
            "direction": direction,
            "net": net,
            "net_side": "long" if net > 0 else "short" if net < 0 else "flat",
            "history_weeks": len(history),
            "lag_days": spec.cot_lag_days,
            "source": "CFTC COT speculative net (TFF aggregate / legacy non-commercial)",
        }
        if reason:
            current["reason"] = reason
    else:
        current = _unavailable_current("COT reports capture mein nahi")
    return _channel(
        "positioning",
        True,
        theory,
        -1,
        "COT speculative net percentile (expanding) vs forward 4-week return",
        "weekly",
        current,
        [test],
        "COT speculative net percentile ≥ 0.90 ho to agle 4 hafte ka return negative, ≤ 0.10 ho to positive.",
        "COT percentile aur forward 4-week return ka correlation ≥ +0.20 (24+ hafte) ho — yani positioning continuation dikhaye, reversion nahi.",
    )


def _release_cutoff(as_of_text, spec):
    """COT report us waqt tak usable hai jab uska release (report + lag) as_of se pehle ho."""
    try:
        day = date.fromisoformat(as_of_text) - timedelta(days=spec.cot_lag_days)
    except ValueError:
        return as_of_text
    return day.isoformat()


def _summary(channels):
    levels = {level: 0 for level in LEVELS}
    for channel in channels.values():
        levels[channel["evidence_level"]] += 1
    tested = [name for name, ch in channels.items() if ch["evidence_level"] in (MEASURED, CONTRADICTED)]
    falsified = [name for name, ch in channels.items() if ch["evidence_level"] == CONTRADICTED]
    directional = {UP: [], DOWN: [], NEUTRAL: [], UNAVAILABLE: []}
    usable = {UP: [], DOWN: [], NEUTRAL: []}
    strongest = None
    for name, channel in channels.items():
        direction = channel["current"].get("direction", UNAVAILABLE)
        directional.setdefault(direction, []).append(name)
        if channel["current"].get("usable") and direction in usable:
            usable[direction].append(name)
        for test in channel["tests"]:
            if test.get("correlation") is None:
                continue
            row = {
                "channel": name,
                "test": test["name"],
                "correlation": test["correlation"],
                "n": test["n"],
                "verdict": test["verdict"],
            }
            if strongest is None or abs(row["correlation"]) > abs(strongest["correlation"]):
                strongest = row
    return {
        "levels": levels,
        "tested": tested,
        "falsified": falsified,
        "falsification": {
            "tested": len(tested),
            "falsified": len(falsified),
            "rate": round(len(falsified) / len(tested), 3) if tested else None,
        },
        "strongest_relationship": strongest,
        "directional_theory": directional,
        "directional_measured": usable,
        "note": "directional_theory har channel ka theoretical implication hai; directional_measured sirf measured channels ka. Yeh attribution nahi, checklist hai.",
    }


def mechanism_state(pair, bars, as_of, series=None, cot=None, context=None, spec=None):
    """Paanch channels ka mechanism map — ek pair, ek as_of, sirf us waqt tak ka data."""
    spec = spec or MechanismSpec()
    as_of_text = str(as_of)[:10]
    as_of_month = as_of_text[:7]
    series = series or {}
    context = context or {}

    monthly = monthly_closes(bars, as_of_text)
    if len(monthly) < spec.min_months:
        reason = f"only {len(monthly)} monthly closes; {spec.min_months} needed"
        return {
            "pair": pair,
            "as_of": as_of_text,
            "available": False,
            "reason": reason,
            "causal": False,
            "data_through": monthly[-1][0] if monthly else None,
            "observations": len(monthly),
            "channels": {},
            "summary": {},
            "upstream": {},
            "spec": spec.to_dict(),
            "limits": {"reason": reason},
        }

    returns_map = monthly_returns(monthly)
    daily = daily_closes(bars, as_of_text)
    cot_rows = parse_cot(cot)
    upstream = _upstream(context, as_of_text)

    channels = {
        "rate_differential": _rate_differential_channel(pair, series, returns_map, context, upstream, as_of_month, spec),
        "real_yield": _real_yield_channel(pair, series, returns_map, as_of_month, spec),
        "risk_appetite": _risk_appetite_channel(pair, series, returns_map, context, upstream, as_of_month, spec),
        "dollar_funding": _dollar_funding_channel(pair, series, returns_map, context, upstream, as_of_month, spec),
        "positioning": _positioning_channel(pair, daily, cot_rows, as_of_text, spec),
    }

    return {
        "pair": pair,
        "as_of": as_of_text,
        "available": True,
        "causal": False,
        "data_through": monthly[-1][0],
        "observations": len(monthly),
        "channels": channels,
        "summary": _summary(channels),
        "upstream": upstream,
        "spec": spec.to_dict(),
        "limits": {
            "causal": "observational data causality sabit nahi karta — causal hamesha false; evidence_level sirf yeh batata hai ke theory ka sign captured history mein mila ya nahi",
            "monthly": "tests monthly changes par hain (~56 observations) — correlation ke confidence bands chauray hain",
            "real_yield": "EUR real yield capture nahi hua — real_yield channel sirf US leg test karta hai",
            "rate_differential_history": "EUR 10y capture ~3 mahine ka hai — differential ka statistical test nahi ho saka; US leg alag partial test hai",
            "funding_spread": "SOFR−EFFR spread ke saath cross-currency basis capture nahi hua — funding leg kamzor evidence deta hai",
            "positioning_overlap": "weekly COT + 4-week forward return overlapping observations deta hai; non_overlapping subsample har 4th report par diya hai",
            "positioning_coverage": "COT futures positioning hai (EUR_FX / GOLD contracts), spot FX nahi; speculative net = TFF asset_mgr+lev_money+other_rept (EUR) ya legacy non-commercial (gold)",
            "in_sample": "har test usi captured window ka in-sample evidence hai, forward test nahi",
            "theory_direction": "current direction latest proxy change ka theoretical implication hai; usable sirf tab jab evidence_level == measured",
            "not_a_forecast": "evidence levels probabilities nahi hain; calibration 09_calibration ka kaam hai",
            "not_attribution": "kayi channels ek hi direction mein point kar sakte hain — ek channel ko poori wajah samajhna ghalat hai",
        },
    }
