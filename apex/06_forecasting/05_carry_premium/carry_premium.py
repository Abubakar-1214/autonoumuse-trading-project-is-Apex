"""Carry premium aur crash risk — net carry, rate differential, aur tail ka hisaab.

Contract: apex/06_forecasting/05_carry_premium/CONTEXT.md

Do sawal alag hain aur inhein ek "carry score" mein nahi milaya jata:

    net carry      humare broker par carry side ko kya milta hai (swap pct/yr)
    rate carry     UIP ke hisaab se us side ko kya milna chahiye tha (base - quote)

Aur teesra, jo carry ke saath aata hai magar aksar chhup jata hai: **crash risk**.
Carry trade ka return distribution negative skew hota hai — chhota chhota steady
carry, aur kabhi ek bara loss jo mahinon ka carry kha jata hai (Brunnermeier, Nagel
& Pedersen 2008). Is liye record teen cheezein deta hai:

    performance    "aaj ki carry side" capture window par hold karne ka tail
    crash_risk     worst din/saptah, max drawdown, skew, aur carry ke khilaf jumps
    cost           round-trip spread, aur carry se woh kitne dinon mein cover hota hai

Aur ek honest limit: carry side aur swap *aaj* ka hai. Historical daily swap/rates
nahi hain, is liye performance "aaj ki carry side" ka window-parcha hai — historical
carry strategy ka backtest nahi.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

LONG = "long"
SHORT = "short"

POSITIVE_BROKER = "positive_broker_carry"
RATE_ONLY = "positive_on_rate_differential_only"
NO_POSITIVE = "no_positive_carry"
NO_BENCHMARK = "no_rate_benchmark"

# 01_integrity/07_instrument_intel/instruments/brokers/exness.json
POINT_SIZES = {"EURUSD": 0.00001, "XAUUSD": 0.001}


@dataclass(frozen=True)
class CarryPremiumSpec:
    min_bars: int = 120
    local_window: int = 21
    jump_z: float = 4.0
    tail_window: int = 5
    top_episodes: int = 5

    def to_dict(self):
        return {
            "min_bars": self.min_bars,
            "local_window": self.local_window,
            "jump_z": self.jump_z,
            "tail_window": self.tail_window,
            "top_episodes": self.top_episodes,
        }


def rows_from_bars(bars, as_of=None):
    """Daily bars -> sorted rows, sirf as_of tak (future bars chhod diye jate hain)."""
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
        spread = bar.get("spread")
        by_day[day] = {
            "date": day,
            "close": close,
            "spread_points": float(spread) if spread is not None else None,
        }
    return [by_day[day] for day in sorted(by_day)]


def round_trip_cost_pct(row, point_size):
    """Ek round trip ka spread cost, percent mein — bar ke apne spread se."""
    spread = row.get("spread_points")
    if spread is None or not point_size or row["close"] <= 0:
        return None
    one_way = spread * point_size / row["close"] * 100.0
    return one_way * 2.0


def carry_side(carry):
    """Carry side aur dono hisaab: broker swap aur rate differential."""
    swap = (carry or {}).get("swap") or {}
    rates = (carry or {}).get("rates") or {}
    long_swap = (swap.get("long") or {}).get("pct_per_year")
    short_swap = (swap.get("short") or {}).get("pct_per_year")
    expected_long = rates.get("expected_long_carry_pct")

    rate_side = None
    if expected_long is not None:
        if expected_long > 0:
            rate_side = LONG
        elif expected_long < 0:
            rate_side = SHORT

    broker_side = None
    if long_swap is not None and short_swap is not None:
        if long_swap > short_swap:
            broker_side = LONG
        elif short_swap > long_swap:
            broker_side = SHORT

    side = rate_side or broker_side
    if side is None:
        return None
    basis = "rate_differential" if rate_side else "broker_swap"
    broker_side_carry = long_swap if side == LONG else short_swap
    rate_carry = None
    if expected_long is not None:
        rate_carry = expected_long if side == LONG else -expected_long
    return {
        "side": side,
        "basis": basis,
        "sign": 1.0 if side == LONG else -1.0,
        "long_pct_per_year": long_swap,
        "short_pct_per_year": short_swap,
        "broker_pct_per_year": broker_side_carry,
        "rate_pct_per_year": rate_carry,
        "rate_available": expected_long is not None,
        "rate_side": rate_side,
        "broker_side": broker_side,
        "direction_agrees": (
            rate_side is None or broker_side is None or rate_side == broker_side
        ),
        "positive_broker": broker_side_carry is not None and broker_side_carry > 0,
        "positive_rate": rate_carry is not None and rate_carry > 0,
    }


def _daily_series(rows, side_info):
    """Har din carry side ka price return aur carry; broker aur rate dono ke saath."""
    swap = side_info["broker_pct_per_year"]
    broker_per_night = (swap / 365.0) if swap is not None else 0.0
    rate_per_night = (
        side_info["rate_pct_per_year"] / 365.0
        if side_info["rate_pct_per_year"] is not None
        else None
    )
    sign = side_info["sign"]
    out = []
    for index in range(1, len(rows)):
        previous = rows[index - 1]["close"]
        current = rows[index]["close"]
        if previous <= 0 or current <= 0:
            continue
        price = sign * (current / previous - 1.0) * 100.0
        out.append(
            {
                "date": rows[index]["date"],
                "price_pct": price,
                "broker_pct": price + broker_per_night,
                "rate_pct": None if rate_per_night is None else price + rate_per_night,
            }
        )
    return out


def _compound_pct(values):
    equity = 1.0
    for value in values:
        equity *= 1.0 + value / 100.0
    return (equity - 1.0) * 100.0


def _max_drawdown_pct(values):
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in values:
        equity *= 1.0 + value / 100.0
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return worst * 100.0


def _quantile(values, q):
    ordered = sorted(values)
    if not ordered:
        return None
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1.0 - weight) + ordered[high] * weight


def _skew(values):
    n = len(values)
    if n < 3:
        return None
    mean = statistics.fmean(values)
    stdev = statistics.stdev(values)
    if stdev <= 0:
        return None
    return (n / ((n - 1) * (n - 2))) * sum(((value - mean) / stdev) ** 3 for value in values)


def _worst_windows(dates, values, window, top=3):
    ranked = []
    for end in range(window, len(values) + 1):
        total = _compound_pct(values[end - window:end])
        ranked.append((dates[end - 1], total))
    ranked.sort(key=lambda entry: entry[1])
    return [{"end_date": date, "return_pct": round(total, 2)} for date, total in ranked[:top]]


def local_jump_map(rows, local_window, jump_z):
    """Local-sigma jump test — 04_rates/06_volatility wala hi rule, date keyed."""
    logs = []
    for index in range(1, len(rows)):
        previous = rows[index - 1]["close"]
        current = rows[index]["close"]
        if previous > 0 and current > 0:
            logs.append((rows[index]["date"], math.log(current / previous)))
    values = [value for _, value in logs]
    out = {}
    for index in range(local_window, len(values)):
        window = values[index - local_window:index]
        sigma = statistics.stdev(window) if len(window) > 2 else 0.0
        if sigma <= 0:
            continue
        z = values[index] / sigma
        out[logs[index][0]] = {
            "z": z,
            "log_return": values[index],
            "jump": abs(z) > jump_z,
        }
    return out


def _unavailable(pair, as_of_text, reason, spec):
    return {
        "pair": pair,
        "as_of": as_of_text,
        "available": False,
        "reason": reason,
        "carry": {},
        "net_carry": {},
        "cost": {},
        "performance": {},
        "crash_risk": {},
        "vol_context": {},
        "verdict": {"label": "unavailable", "why": reason},
        "spec": spec.to_dict(),
        "limits": {"reason": reason},
    }


def vol_context(vol_record, as_of_text, recomputed_jump_count):
    if not vol_record:
        return {"available": False, "reason": "vol record nahi diya gaya"}
    if not vol_record.get("available"):
        return {"available": False, "reason": vol_record.get("reason", "vol record unavailable")}
    if str(vol_record.get("as_of", ""))[:10] > as_of_text:
        return {"available": False, "reason": "vol record as_of ke baad ka hai"}
    realized = vol_record.get("realized") or {}
    jumps = vol_record.get("jumps") or {}
    return {
        "available": True,
        "as_of": vol_record.get("as_of"),
        "regime": vol_record.get("regime"),
        "expansion": (vol_record.get("expansion") or {}).get("label"),
        "realized_short_pct": realized.get("short"),
        "realized_long_pct": realized.get("long"),
        "jump_count": jumps.get("count"),
        "jump_share_of_variance": jumps.get("share_of_variance"),
        "matches_recomputed_jump_count": recomputed_jump_count == jumps.get("count"),
        "biggest_jumps": jumps.get("biggest"),
        "recent_jumps": jumps.get("recent"),
        "implied_available": (vol_record.get("implied") or {}).get("available"),
        "note": "04_rates/06_volatility ka record; FX implied vol / variance risk premium available nahi",
    }


def carry_premium_state(pair, bars, carry_record, vol_record, as_of, spec=None, point_size=None):
    spec = spec or CarryPremiumSpec()
    as_of_text = str(as_of)[:10]
    rows = rows_from_bars(bars, as_of_text)
    if len(rows) < spec.min_bars:
        return _unavailable(
            pair,
            as_of_text,
            f"only {len(rows)} daily bars; {spec.min_bars} needed",
            spec,
        )
    if not carry_record:
        return _unavailable(pair, as_of_text, "carry record nahi diya gaya", spec)
    if not carry_record.get("available"):
        return _unavailable(
            pair,
            as_of_text,
            carry_record.get("reason", "carry record unavailable"),
            spec,
        )
    if str(carry_record.get("as_of", ""))[:10] > as_of_text:
        return _unavailable(pair, as_of_text, "carry record as_of ke baad ka hai", spec)

    side_info = carry_side(carry_record)
    if side_info is None:
        return _unavailable(pair, as_of_text, "carry record mein swap terms nahi", spec)

    point_size = POINT_SIZES.get(pair) if point_size is None else point_size
    series = _daily_series(rows, side_info)
    if len(series) < 3:
        return _unavailable(pair, as_of_text, "series bahut chhoti hai", spec)

    jump_rule = dict((vol_record or {}).get("spec") or {})
    local_window = int(jump_rule.get("local_window", spec.local_window))
    jump_z = float(jump_rule.get("jump_z", spec.jump_z))
    jumps = local_jump_map(rows, local_window, jump_z)
    recomputed_jump_count = sum(1 for info in jumps.values() if info["jump"])

    dates = [row["date"] for row in series]
    price_values = [row["price_pct"] for row in series]
    broker_values = [row["broker_pct"] for row in series]
    rate_available = side_info["rate_pct_per_year"] is not None
    rate_values = [row["rate_pct"] for row in series] if rate_available else None

    worst_index = min(range(len(broker_values)), key=lambda index: broker_values[index])
    worst_day = {
        "date": dates[worst_index],
        "return_pct": round(broker_values[worst_index], 2),
        "price_pct": round(price_values[worst_index], 2),
        "carry_pct": round(broker_values[worst_index] - price_values[worst_index], 4),
        "rate_carry_return_pct": (
            round(rate_values[worst_index], 2) if rate_available else None
        ),
        "z_local": (
            round(jumps[dates[worst_index]]["z"], 2)
            if dates[worst_index] in jumps
            else None
        ),
        "is_jump": (
            bool(jumps[dates[worst_index]]["jump"])
            if dates[worst_index] in jumps
            else None
        ),
    }

    episodes = []
    for index in sorted(range(len(broker_values)), key=lambda i: broker_values[i])[: spec.top_episodes]:
        date = dates[index]
        info = jumps.get(date)
        episodes.append(
            {
                "date": date,
                "return_pct": round(broker_values[index], 2),
                "price_pct": round(price_values[index], 2),
                "carry_pct": round(broker_values[index] - price_values[index], 4),
                "rate_carry_return_pct": (
                    round(rate_values[index], 2) if rate_available else None
                ),
                "z_local": round(info["z"], 2) if info else None,
                "is_jump": bool(info["jump"]) if info else None,
            }
        )

    sign = side_info["sign"]
    adverse_jumps = []
    with_carry_jumps = 0
    for date in sorted(jumps):
        info = jumps[date]
        if not info["jump"]:
            continue
        if sign * info["log_return"] < 0:
            raw_pct = (math.exp(info["log_return"]) - 1.0) * 100.0
            adverse_jumps.append(
                {
                    "date": date,
                    "price_return_pct": round(raw_pct, 3),
                    "side_return_pct": round(sign * raw_pct, 3),
                    "z": round(info["z"], 2),
                }
            )
        else:
            with_carry_jumps += 1
    adverse_jumps.sort(key=lambda row: abs(row["z"]), reverse=True)

    costs = [
        value
        for value in (round_trip_cost_pct(row, point_size) for row in rows)
        if value is not None
    ]
    cost_pct = statistics.median(costs) if costs else None
    broker_daily = (side_info["broker_pct_per_year"] / 365.0) if side_info["broker_pct_per_year"] is not None else None
    rate_daily = (side_info["rate_pct_per_year"] / 365.0) if rate_available else None
    breakeven_broker = (
        round(cost_pct / broker_daily, 1)
        if cost_pct is not None and broker_daily and broker_daily > 0
        else None
    )
    breakeven_rate = (
        round(cost_pct / rate_daily, 1)
        if cost_pct is not None and rate_daily and rate_daily > 0
        else None
    )

    def _years_of_carry(loss_abs, annual_pct):
        if annual_pct is None or annual_pct <= 0:
            return None
        return round(loss_abs / annual_pct, 2)

    if not side_info["rate_available"]:
        verdict_label = NO_BENCHMARK
        verdict_why = (
            "metal carry storage aur lease ka function hai — rate differential benchmark nahi; "
            f"broker swap best side ({side_info['broker_pct_per_year']:+.2f}%/yr) ke saath crash tail dekhi jati hai"
        )
    elif side_info["positive_broker"]:
        verdict_label = POSITIVE_BROKER
        verdict_why = (
            "broker swap carry side par positive hai — magar positive carry free return nahi; "
            "crash_risk tail batati hai ek bara din kitne mahinon ka carry kha sakta hai"
        )
    elif side_info["positive_rate"]:
        verdict_label = RATE_ONLY
        verdict_why = (
            "rate differential carry side par positive hai magar broker swap usay nahi deta — "
            f"humare account par net carry {side_info['broker_pct_per_year']:+.2f}%/yr hai"
        )
    else:
        verdict_label = NO_POSITIVE
        verdict_why = "na rate differential na broker swap carry side par positive hai"

    broker_annual = side_info["broker_pct_per_year"]
    rate_annual = side_info["rate_pct_per_year"]
    loss_abs = abs(worst_day["return_pct"])
    skew = _skew(broker_values)
    checks = {
        "negative_skew": bool(skew is not None and skew < 0),
        "worst_day_exceeds_annual_broker_carry": bool(
            broker_annual is not None and loss_abs > broker_annual
        ),
        "worst_day_exceeds_annual_rate_carry": (
            bool(loss_abs > rate_annual) if rate_annual is not None else None
        ),
        "adverse_jumps_present": len(adverse_jumps) > 0,
    }
    worst_exceeds_carry = checks["worst_day_exceeds_annual_broker_carry"] or bool(
        checks["worst_day_exceeds_annual_rate_carry"]
    )
    crash_label = (
        "crash_tail_present"
        if worst_exceeds_carry and checks["adverse_jumps_present"]
        else "no_crash_tail_in_window"
    )
    context = vol_context(vol_record, as_of_text, recomputed_jump_count)

    cost_block = {
        "round_trip_bps_median": round(cost_pct * 100.0, 2) if cost_pct is not None else None,
        "point_size": point_size,
        "breakeven_nights_broker": breakeven_broker,
        "breakeven_nights_rate": breakeven_rate,
        "note": "round-trip spread (bar ke apne spread se) / daily carry — broker side 0 ya negative ho to breakeven kabhi nahi aata",
    }

    return {
        "pair": pair,
        "as_of": as_of_text,
        "available": True,
        "data_through": rows[-1]["date"],
        "observations": len(rows),
        "period": [rows[0]["date"], rows[-1]["date"]],
        "carry": {
            "side": side_info["side"],
            "basis": side_info["basis"],
            "kind": carry_record.get("kind"),
            "long_pct_per_year": side_info["long_pct_per_year"],
            "short_pct_per_year": side_info["short_pct_per_year"],
            "broker_side_pct_per_year": broker_annual,
            "rate_side_pct_per_year": rate_annual,
            "rate_available": side_info["rate_available"],
            "direction_agrees": side_info["direction_agrees"],
            "carry_as_of": carry_record.get("as_of"),
            "swap_verdict": carry_record.get("verdict"),
            "deviation": carry_record.get("deviation"),
            "uip_warning": (carry_record.get("uip") or {}).get("warning"),
        },
        "net_carry": {
            "broker_pct_per_year": broker_annual,
            "rate_differential_pct_per_year": rate_annual,
            "broker_minus_rate_bp": (
                round((broker_annual - rate_annual) * 100.0, 1)
                if broker_annual is not None and rate_annual is not None
                else None
            ),
            "positive_broker": side_info["positive_broker"],
            "positive_rate": side_info["positive_rate"],
            "note": "broker swap woh hai jo hamara account kamaata hai; rate differential economic carry hai — gap broker mark-up/asymmetry hai (04_rates/03_fx_forward)",
        },
        "cost": cost_block,
        "performance": {
            "assumption": "aaj ki carry side, aaj ka swap, daily rebalanced (close-to-close) capture window par — historical carry strategy ka backtest nahi",
            "window": [rows[0]["date"], rows[-1]["date"]],
            "observations": len(series),
            "price_total_pct": round(_compound_pct(price_values), 2),
            "broker_total_pct": round(_compound_pct(broker_values), 2),
            "rate_total_pct": round(_compound_pct(rate_values), 2) if rate_available else None,
            "broker_mean_daily_pct": round(statistics.fmean(broker_values), 4),
            "rate_mean_daily_pct": round(statistics.fmean(rate_values), 4) if rate_available else None,
            "hit_rate": round(sum(1 for value in broker_values if value > 0) / len(broker_values), 3),
            "skew": round(skew, 3) if skew is not None else None,
            "p05_pct": round(_quantile(broker_values, 0.05), 2),
            "p01_pct": round(_quantile(broker_values, 0.01), 2),
            "worst_day": worst_day,
            "worst_5day": _worst_windows(dates, broker_values, spec.tail_window, top=1)[0],
            "max_drawdown_pct": round(_max_drawdown_pct(broker_values), 2),
        },
        "crash_risk": {
            "label": crash_label,
            "episodes": episodes,
            "worst_5day_episodes": _worst_windows(dates, broker_values, spec.tail_window, top=3),
            "jumps": {
                "rule": {"local_window": local_window, "threshold_z": jump_z, "basis": "log returns, local sigma"},
                "total": recomputed_jump_count,
                "against_carry": len(adverse_jumps),
                "with_carry": with_carry_jumps,
                "adverse": adverse_jumps[: spec.top_episodes],
                "matches_vol_record_count": context.get("matches_recomputed_jump_count"),
            },
            "worst_day_as_years_of_carry": {
                "broker": _years_of_carry(loss_abs, broker_annual),
                "rate": _years_of_carry(loss_abs, rate_annual),
            },
            "checks": checks,
        },
        "vol_context": context,
        "verdict": {"label": verdict_label, "why": verdict_why},
        "spec": spec.to_dict(),
        "limits": {
            "broker_not_interbank": (carry_record.get("limits") or {}).get(
                "broker_not_interbank", "yeh retail broker ka swap hai; interbank forward points nahi"
            ),
            "current_swap_over_history": "carry side aur swap aaj ka hai; daily historical swap/rates nahi — performance 'aaj ki side ko window par hold kiya' hai, historical carry strategy backtest nahi",
            "uip": "positive carry appreciation ka signal nahi — UIP empirically fail karta hai; carry crashes negative skew se aate hain",
            "single_pair": "sirf ek pair, koi diversified carry portfolio nahi — yeh ek pair ka tail hai, cross-sectional carry factor nahi",
            "triple_swap": "broker swap Wednesday par triple lagta hai; yahan per-night average use hua hai",
            "jump_rule": "local-sigma jump rule 04_rates/06_volatility jaisa hi hai (window 21, |z| > 4)",
            "not_a_forecast": "yeh tail ka record hai, forecast nahi — calibrated probability 09_calibration mein",
            "no_implied": "FX implied vol / options ka source nahi — crash risk realized tail se hai, option-implied skew se nahi",
        },
    }
