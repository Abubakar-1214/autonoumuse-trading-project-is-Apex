"""08.02 Stress, margin and liquidation — pure Python, zero LLM.

Contract: apex/08_risk_execution/02_stress_margin/CONTEXT.md

Answers four questions before an order goes near a broker:
  * margin requirement per instrument — broker margin sheet if the config has
    one, otherwise 1 / leverage, clearly labelled `leverage_estimate`;
  * account margin level / utilization / free margin — from an account snapshot
    or `unavailable` (never invented);
  * liquidation distance — requires broker margin-call / stop-out levels and
    account state; either missing -> `unavailable`;
  * stress loss — VaR/CVaR (07.09), worst-case carry crash (06.05), weekend
    gap and news jump (daily bars), joint cluster tail (EURUSD <-> XAUUSD)
    plus reverse stress (max notional before the drawdown limit).

Every missing source becomes `null` with a reason — fail-closed. Stdlib only,
deterministic arithmetic; no fitted parameters, no look-ahead.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date as _date, datetime, timezone

UTC = timezone.utc

INSTRUMENTS = ("EURUSD", "XAUUSD")
STATUSES = ("evaluated", "account_unavailable", "config_invalid")
SCENARIO_NAMES = (
    "var_1d_95",
    "cvar_1d_95",
    "carry_crash_5d",
    "gap_weekend",
    "news_jump",
    "correlated_tail",
)
MISSING_BROKER_FIELDS = (
    "margin_rate",
    "margin_call_level",
    "stop_out_level",
    "commission_schedule",
)

LIMITS = {
    "no_invented_numbers": "account equity, margin level, stop-out level ya positions na hon to null + reason — zero ya default number nahi",
    "margin_rate_basis": "broker margin_rate agar config mein ho (`broker_sheet`); warna 1/leverage (`leverage_estimate`); dono na hon to `unavailable`",
    "leverage_estimate": "1/leverage ek estimate hai, broker margin sheet nahi; leverage badalne par rate badal jata hai",
    "liquidation_needs_schedule": "broker stop-out level config mein na ho to liquidation distance `unavailable`; conservative default invent nahi hota",
    "stress_is_historical": "VaR/CVaR, carry crash, gap, news jump aur cluster tail historical episodes hain — future crisis ki guarantee nahi; reverse stress sath padho",
    "carry_crash_symmetric": "06.05 episodes carry-side crash returns hain; stress absolute worst (symmetric) lagta hai",
    "weekend_gap": "daily bars se last Friday close -> next bar open; holiday calendar nahi hai to yeh approximation hai",
    "cluster_tail": "EURUSD<->XAUUSD cluster 07.09 linked pair se; joint tail overlap bars ka equal-weight 5d return hai; overlap na ho to unavailable",
    "reverse_stress": "max notional = equity * drawdown_limit_pct / scenario_loss_pct — equity na ho to sirf % equity ratio",
    "account_freshness": "account snapshot ko as_of se account_max_age_minutes (60) ke andar hona chahiye; future-dated snapshot refuse",
    "source_freshness": "07.09/06.05/04.06/07.06 records as_of din se max_source_age_days (7) ke andar; future source ignore",
    "fail_closed": "config invalid ya account unavailable -> available false; pretrade margin check `margin_unavailable` par reject karta hai",
    "currency_conversion": "account currency USD; non-USD quote leg ke liye conversion source nahi -> margin unavailable",
    "zero_llm": "pure Python service; koi LLM is record ko modify nahi kar sakta",
}


@dataclass(frozen=True)
class StressMarginSpec:
    account_max_age_minutes: float = 60.0
    max_source_age_days: int = 7
    margin_level_alert_pct: float = 150.0
    margin_utilization_alert_pct: float = 50.0
    liquidation_alert_distance_pct: float = 25.0
    drawdown_limit_pct: float = 8.0
    daily_loss_limit_pct: float = 2.0
    weekend_gap_min_days: int = 3
    cluster_horizon_days: int = 5
    instruments: tuple = INSTRUMENTS

    def to_dict(self):
        return {
            "account_max_age_minutes": self.account_max_age_minutes,
            "max_source_age_days": self.max_source_age_days,
            "margin_level_alert_pct": self.margin_level_alert_pct,
            "margin_utilization_alert_pct": self.margin_utilization_alert_pct,
            "liquidation_alert_distance_pct": self.liquidation_alert_distance_pct,
            "drawdown_limit_pct": self.drawdown_limit_pct,
            "daily_loss_limit_pct": self.daily_loss_limit_pct,
            "weekend_gap_min_days": self.weekend_gap_min_days,
            "cluster_horizon_days": self.cluster_horizon_days,
            "instruments": list(self.instruments),
        }


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
    elif isinstance(value, str):
        try:
            f = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(f):
        return None
    return f


def _r(value, digits=4):
    if value is None:
        return None
    return round(float(value), digits)


def _parse_date(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def _parse_ts(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _now(as_of, now=None):
    if now is not None:
        parsed = _parse_ts(now)
        if parsed is not None:
            return parsed
    if not isinstance(as_of, str):
        return None
    parsed = _parse_ts(as_of)
    if parsed is None:
        return None
    if "T" not in as_of and " " not in as_of:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return parsed


def _fresh(source_date, day, max_age_days):
    src = _parse_date(source_date)
    ref = _parse_date(day)
    if src is None or ref is None:
        return False, None
    age = (ref - src).days
    if age < 0 or age > max_age_days:
        return False, age
    return True, age


def normalize_instruments(instruments):
    if isinstance(instruments, str):
        return (instruments,)
    if isinstance(instruments, (list, tuple)):
        out = []
        for item in instruments:
            if isinstance(item, str) and item.strip() and item.strip() not in out:
                out.append(item.strip())
        if out:
            return tuple(out)
    return INSTRUMENTS


# ---------------------------------------------------------------------------
# Broker config, margin schedule
# ---------------------------------------------------------------------------

def _broker_rate(symbol, leverage):
    """(rate, basis) from a broker margin rate field or 1/leverage."""
    if isinstance(symbol, dict):
        pct = _num(symbol.get("margin_rate_pct"))
        if pct is not None and pct >= 0:
            return pct / 100.0, "broker_sheet"
        raw = _num(symbol.get("margin_rate"))
        if raw is not None and raw >= 0:
            return (raw if raw <= 1.0 else raw / 100.0), "broker_sheet"
    if leverage is not None and leverage > 0:
        return 1.0 / leverage, "leverage_estimate"
    return None, "unavailable"


def _level_from(symbol, config, keys):
    for key in keys:
        if isinstance(symbol, dict):
            value = _num(symbol.get(key))
            if value is not None:
                return value
        if isinstance(config, dict):
            value = _num(config.get(key))
            if value is not None:
                return value
    return None


def broker_validation(broker_config, instruments):
    cfg = broker_config if isinstance(broker_config, dict) else None
    out = {
        "available": cfg is not None,
        "valid": False,
        "broker": cfg.get("broker") if cfg else None,
        "server": cfg.get("server") if cfg else None,
        "account_currency": cfg.get("account_currency") if cfg else None,
        "leverage": or_none(_num(cfg.get("leverage")) if cfg else None),
        "missing_fields": list(MISSING_BROKER_FIELDS),
        "validation_issues": [],
        "symbols": [],
    }
    if cfg is None:
        out["validation_issues"].append("broker config missing")
        return out
    leverage = _num(cfg.get("leverage"))
    if leverage is None or leverage <= 0:
        out["validation_issues"].append("leverage missing or <= 0")
    currency = cfg.get("account_currency")
    if not isinstance(currency, str) or not currency.strip():
        out["validation_issues"].append("account_currency missing")
    symbols = cfg.get("symbols")
    if not isinstance(symbols, dict) or not symbols:
        out["validation_issues"].append("symbols map missing")
        return out
    present = set()
    if isinstance(symbols, dict):
        for symbol in symbols.values():
            if isinstance(symbol, dict):
                for key in ("margin_rate", "margin_rate_pct", "commission", "commission_schedule"):
                    if symbol.get(key) is not None:
                        present.add(key)
    for key in ("margin_rate", "margin_rate_pct", "commission", "commission_schedule"):
        if cfg.get(key) is not None:
            present.add(key)
    missing = []
    if not ({"margin_rate", "margin_rate_pct"} & present):
        missing.append("margin_rate")
    if _level_from(None, cfg, ("margin_call_level_pct", "margin_call_level")) is None and not any(
        isinstance(s, dict) and _level_from(s, None, ("margin_call_level_pct", "margin_call_level")) is not None
        for s in symbols.values()
    ):
        missing.append("margin_call_level")
    if _level_from(None, cfg, ("stop_out_level_pct", "stop_out_level")) is None and not any(
        isinstance(s, dict) and _level_from(s, None, ("stop_out_level_pct", "stop_out_level")) is not None
        for s in symbols.values()
    ):
        missing.append("stop_out_level")
    if not ({"commission", "commission_schedule"} & present):
        missing.append("commission_schedule")
    out["missing_fields"] = missing

    for instrument in instruments:
        symbol = symbols.get(instrument)
        if not isinstance(symbol, dict):
            out["validation_issues"].append(f"symbol {instrument} missing from broker config")
            continue
        contract_size = _num(symbol.get("contract_size"))
        vmin = _num(symbol.get("volume_min"))
        vstep = _num(symbol.get("volume_step"))
        vmax = _num(symbol.get("volume_max"))
        if contract_size is None or contract_size <= 0:
            out["validation_issues"].append(f"{instrument} contract_size missing or <= 0")
        if vmin is None or vmin <= 0:
            out["validation_issues"].append(f"{instrument} volume_min missing or <= 0")
        if vstep is None or vstep <= 0:
            out["validation_issues"].append(f"{instrument} volume_step missing or <= 0")
        if vmax is None or vmax <= 0:
            out["validation_issues"].append(f"{instrument} volume_max missing or <= 0")
        elif vmin is not None and vmax < vmin:
            out["validation_issues"].append(f"{instrument} volume_max < volume_min")
        out["symbols"].append(instrument)
    out["valid"] = not out["validation_issues"]
    return out


def or_none(value):
    return value


def build_margin_schedule(broker_config, instruments):
    cfg = broker_config if isinstance(broker_config, dict) else {}
    symbols = cfg.get("symbols") if isinstance(cfg.get("symbols"), dict) else {}
    leverage = _num(cfg.get("leverage"))
    account_currency = cfg.get("account_currency") if isinstance(cfg.get("account_currency"), str) else None
    schedule = {}
    for instrument in instruments:
        symbol = symbols.get(instrument)
        if not isinstance(symbol, dict):
            schedule[instrument] = {
                "broker_symbol": None,
                "base": None,
                "quote": None,
                "contract_size": None,
                "volume_min": None,
                "volume_step": None,
                "volume_max": None,
                "margin_rate": None,
                "margin_rate_pct": None,
                "margin_rate_basis": "unavailable",
                "margin_call_level_pct": None,
                "stop_out_level_pct": None,
                "swap_long_points": None,
                "swap_short_points": None,
                "conversion_required": None,
                "reason": "symbol not present in broker config",
            }
            continue
        rate, basis = _broker_rate(symbol, leverage)
        quote = symbol.get("quote")
        base = symbol.get("base")
        conversion_required = bool(
            account_currency
            and quote
            and quote != account_currency
            and base != account_currency
        )
        schedule[instrument] = {
            "broker_symbol": symbol.get("broker_symbol") or instrument,
            "base": base,
            "quote": quote,
            "contract_size": _num(symbol.get("contract_size")),
            "volume_min": _num(symbol.get("volume_min")),
            "volume_step": _num(symbol.get("volume_step")),
            "volume_max": _num(symbol.get("volume_max")),
            "margin_rate": _r(rate, 8),
            "margin_rate_pct": _r(rate * 100.0, 4) if rate is not None else None,
            "margin_rate_basis": basis,
            "margin_call_level_pct": _level_from(
                symbol, cfg, ("margin_call_level_pct", "margin_call_level")
            ),
            "stop_out_level_pct": _level_from(
                symbol, cfg, ("stop_out_level_pct", "stop_out_level")
            ),
            "swap_long_points": _num(symbol.get("swap_long_points")),
            "swap_short_points": _num(symbol.get("swap_short_points")),
            "conversion_required": conversion_required,
            "reason": None if rate is not None else "no broker margin rate and no leverage",
        }
    return schedule


# ---------------------------------------------------------------------------
# Account, margin, liquidation
# ---------------------------------------------------------------------------

def normalize_account(account, now, spec):
    base = {
        "available": False,
        "fresh": False,
        "equity": None,
        "balance": None,
        "margin_used": None,
        "free_margin": None,
        "margin_level_pct": None,
        "as_of": None,
        "age_minutes": None,
        "reason": "account snapshot unavailable — live MT5 account_info() required",
    }
    if not isinstance(account, dict):
        return base
    if account.get("available") is False:
        base["reason"] = account.get("reason") or "account snapshot marked unavailable"
        return base
    as_of_raw = account.get("as_of") or account.get("time")
    parsed = _parse_ts(as_of_raw)
    if parsed is None:
        base["reason"] = "account snapshot as_of missing or invalid"
        return base
    if now is None:
        base["reason"] = "evaluation instant invalid — account freshness unverified"
        return base
    if parsed > now:
        base["reason"] = f"account snapshot as_of {as_of_raw} is in the future"
        return base
    age_minutes = (now - parsed).total_seconds() / 60.0
    base["as_of"] = as_of_raw
    base["age_minutes"] = round(age_minutes, 2)
    if age_minutes > spec.account_max_age_minutes:
        base["reason"] = (
            f"account snapshot {age_minutes:.1f} min old > {spec.account_max_age_minutes} min limit"
        )
        return base
    equity = _num(account.get("equity"))
    balance = _num(account.get("balance"))
    margin_used = _num(account.get("margin_used"))
    free_margin = _num(account.get("free_margin"))
    margin_level = _num(account.get("margin_level_pct"))
    if margin_level is None:
        margin_level = _num(account.get("margin_level"))
    if equity is None or equity <= 0:
        base["reason"] = "account equity missing or <= 0"
        return base
    if free_margin is None and margin_used is not None:
        free_margin = equity - margin_used
    if margin_level is None and margin_used is not None and margin_used > 0:
        margin_level = equity / margin_used * 100.0
    base.update(
        {
            "available": True,
            "fresh": True,
            "equity": _r(equity),
            "balance": _r(balance),
            "margin_used": _r(margin_used),
            "free_margin": _r(free_margin),
            "margin_level_pct": _r(margin_level),
            "reason": None,
        }
    )
    return base


def margin_block(account, spec):
    if not account.get("available"):
        return {
            "available": False,
            "basis": "account_unavailable",
            "equity": None,
            "margin_used": None,
            "free_margin": None,
            "margin_level_pct": None,
            "utilization_pct": None,
            "reason": account.get("reason"),
        }
    equity = account["equity"]
    used = account.get("margin_used")
    level = account.get("margin_level_pct")
    utilization = (used / equity * 100.0) if used is not None and equity > 0 else None
    reason = None
    if used is None:
        reason = "margin_used missing in account snapshot"
    elif utilization is not None and level is None:
        level = equity / used * 100.0 if used > 0 else None
    return {
        "available": True,
        "basis": "account_snapshot",
        "equity": _r(equity),
        "margin_used": _r(used),
        "free_margin": _r(account.get("free_margin")),
        "margin_level_pct": _r(level),
        "utilization_pct": _r(utilization),
        "reason": reason,
    }


def _book_level(schedule, broker_config, keys):
    values = []
    cfg = broker_config if isinstance(broker_config, dict) else {}
    global_value = _level_from(None, cfg, keys)
    if global_value is not None:
        return global_value, "broker_config"
    for row in schedule.values():
        value = _level_from(row, None, keys)
        if value is not None:
            values.append(value)
    if values and len(set(values)) == 1:
        return values[0], "broker_config_symbols"
    if values:
        return None, "per_symbol_levels_differ"
    return None, "missing"


def liquidation_block(account, schedule, broker_config, spec):
    stop_out, stop_basis = _book_level(
        schedule, broker_config, ("stop_out_level_pct", "stop_out_level")
    )
    margin_call, call_basis = _book_level(
        schedule, broker_config, ("margin_call_level_pct", "margin_call_level")
    )
    base = {
        "available": False,
        "basis": None,
        "stop_out_level_pct": stop_out,
        "margin_call_level_pct": margin_call,
        "margin_level_pct": account.get("margin_level_pct"),
        "distance_pct": None,
        "distance_notional": None,
        "margin_call_distance_pct": None,
        "margin_call_distance_notional": None,
        "near_liquidation": None,
        "stop_out_breached": None,
        "margin_call_breached": None,
        "alert_distance_pct": spec.liquidation_alert_distance_pct,
        "stop_out_basis": stop_basis,
        "margin_call_basis": call_basis,
        "reason": None,
    }
    if stop_out is None:
        base["basis"] = "broker_stop_out_level_unavailable"
        base["reason"] = (
            "broker config has no stop-out level — liquidation distance cannot be computed "
            "(no conservative default is invented)"
        )
        return base
    if not account.get("available"):
        base["basis"] = "account_unavailable"
        base["reason"] = account.get("reason") or "account snapshot unavailable"
        return base
    equity = account.get("equity")
    used = account.get("margin_used")
    if used is None or used <= 0:
        base["basis"] = "no_margin_used"
        base["reason"] = "margin_used missing or zero — no liquidation distance applicable"
        return base
    level = account.get("margin_level_pct")
    if level is None:
        level = equity / used * 100.0
    stop_equity = used * stop_out / 100.0
    distance_notional = equity - stop_equity
    distance_pct = max(distance_notional, 0.0) / equity * 100.0
    base.update(
        {
            "available": True,
            "basis": "broker_schedule",
            "margin_level_pct": _r(level),
            "distance_pct": _r(distance_pct),
            "distance_notional": _r(distance_notional),
            "stop_out_breached": level <= stop_out,
            "near_liquidation": distance_pct <= spec.liquidation_alert_distance_pct,
        }
    )
    if margin_call is not None:
        call_equity = used * margin_call / 100.0
        call_distance = equity - call_equity
        base["margin_call_distance_notional"] = _r(call_distance)
        base["margin_call_distance_pct"] = _r(max(call_distance, 0.0) / equity * 100.0)
        base["margin_call_breached"] = level <= margin_call
    base["reason"] = None
    return base


# ---------------------------------------------------------------------------
# Stress inputs
# ---------------------------------------------------------------------------

def extract_market_risk(limits, instruments, day, spec):
    out = {}
    fresh, age = _fresh(limits.get("as_of") if isinstance(limits, dict) else None, day, spec.max_source_age_days)
    mr = limits.get("market_risk") if isinstance(limits, dict) else None
    for instrument in instruments:
        row = mr.get(instrument) if isinstance(mr, dict) else None
        standalone = row.get("standalone") if isinstance(row, dict) else None
        if not fresh or not isinstance(standalone, dict) or standalone.get("available") is False:
            out[instrument] = {
                "available": False,
                "var_1d_pct": None,
                "cvar_1d_pct": None,
                "worst_day_pct": None,
                "worst_5day_pct": None,
                "stress_5d_pct": None,
                "as_of": None,
                "source": "07.09 risk_limits",
                "reason": "risk limits record missing/stale or market_risk unavailable",
            }
            continue
        out[instrument] = {
            "available": True,
            "var_1d_pct": _num(standalone.get("var_1d_pct")),
            "cvar_1d_pct": _num(standalone.get("cvar_1d_pct")),
            "worst_day_pct": _num(standalone.get("worst_day_pct")),
            "worst_5day_pct": _num(standalone.get("worst_5day_pct")),
            "stress_5d_pct": _num(row.get("stress_5d_pct")),
            "n": standalone.get("n"),
            "as_of": standalone.get("as_of") or limits.get("as_of"),
            "limits_as_of": limits.get("as_of"),
            "age_days": age,
            "source": "07.09 risk_limits.market_risk.standalone",
            "reason": None,
        }
    return out


def extract_carry(carry_records, limits, instruments, day, spec):
    out = {}
    limits_tail = None
    if isinstance(limits, dict) and isinstance(limits.get("inputs"), dict):
        limits_tail = limits["inputs"].get("carry_crash_tail")
    for instrument in instruments:
        rec = carry_records.get(instrument) if isinstance(carry_records, dict) else None
        loss_pct = None
        source = None
        as_of = None
        end_date = None
        reason = None
        if isinstance(rec, dict):
            fresh, _ = _fresh(rec.get("as_of"), day, spec.max_source_age_days)
            perf = rec.get("performance") if isinstance(rec.get("performance"), dict) else {}
            worst_5d = perf.get("worst_5day") if isinstance(perf.get("worst_5day"), dict) else {}
            value = _num(worst_5d.get("return_pct"))
            if rec.get("available") is not False and fresh and value is not None:
                loss_pct = abs(value)
                source = "06.05 carry_premium.performance.worst_5day"
                as_of = rec.get("as_of")
                end_date = worst_5d.get("end_date")
            else:
                reason = "06.05 carry record missing/stale or worst_5day missing"
        else:
            reason = "06.05 carry record not provided"
        if loss_pct is None and isinstance(limits_tail, dict):
            row = limits_tail.get(instrument)
            if isinstance(row, dict):
                fresh, _ = _fresh(row.get("as_of"), day, spec.max_source_age_days)
                if row.get("available") is not False and fresh:
                    value = _num(row.get("worst_5day_abs_pct"))
                    if value is None:
                        raw = _num(row.get("worst_5day_return_pct"))
                        value = abs(raw) if raw is not None else None
                    if value is not None:
                        loss_pct = abs(value)
                        source = "07.09 risk_limits.inputs.carry_crash_tail"
                        as_of = row.get("as_of")
                        reason = None
        out[instrument] = {
            "available": loss_pct is not None,
            "loss_pct": _r(loss_pct),
            "as_of": as_of,
            "end_date": end_date,
            "source": source,
            "reason": None if loss_pct is not None else reason,
        }
    return out


def extract_context_records(records, instruments, day, spec, source_label):
    out = {}
    for instrument in instruments:
        rec = records.get(instrument) if isinstance(records, dict) else None
        if not isinstance(rec, dict):
            out[instrument] = {"available": False, "as_of": None, "source": source_label, "reason": "record not provided"}
            continue
        fresh, age = _fresh(rec.get("as_of"), day, spec.max_source_age_days)
        ok = rec.get("available") is not False and fresh
        out[instrument] = {
            "available": ok,
            "as_of": rec.get("as_of"),
            "age_days": age,
            "source": source_label,
            "regime": rec.get("regime"),
            "realized_short_pct": _num((rec.get("realized") or {}).get("short")) if isinstance(rec.get("realized"), dict) else None,
            "round_trip_ex_carry_bps": _num((rec.get("base") or {}).get("round_trip_ex_carry_bps")) if isinstance(rec.get("base"), dict) else None,
            "reason": None if ok else "record stale/unavailable or missing as_of",
        }
    return out


def _bars_for(bars, instrument):
    if not isinstance(bars, dict):
        return None, None
    entry = bars.get(instrument)
    if isinstance(entry, dict):
        rows = entry.get("bars")
        source = entry.get("source") or entry.get("path")
    elif isinstance(entry, list):
        rows = entry
        source = None
    else:
        return None, None
    if not isinstance(rows, list):
        return None, source
    return rows, source


def _clean_bars(rows, day):
    parsed = []
    cutoff = day if isinstance(day, _date) else _parse_date(day)
    if cutoff is None or not isinstance(rows, list):
        return parsed
    for row in rows:
        if not isinstance(row, dict):
            continue
        d = _parse_date(row.get("time") or row.get("date") or row.get("t"))
        if d is None or d > cutoff:
            continue
        o = _num(row.get("open"))
        c = _num(row.get("close"))
        if o is None or c is None or o <= 0 or c <= 0:
            continue
        parsed.append((d, o, c))
    parsed.sort(key=lambda item: item[0])
    return parsed


def _bars_meta(clean, day):
    if not clean:
        return {"available": False, "bars": 0, "first": None, "last": None}
    return {
        "available": True,
        "bars": len(clean),
        "first": clean[0][0].isoformat(),
        "last": clean[-1][0].isoformat(),
        "as_of": day,
    }


def gap_weekend_for(bars_rows, day, spec):
    clean = _clean_bars(bars_rows, day)
    if not clean:
        return {
            "available": False,
            "loss_pct": None,
            "from_date": None,
            "to_date": None,
            "calendar_days": None,
            "direction": None,
            "observations": 0,
            "basis": "bars_weekend_gap",
            "reason": "daily bars unavailable",
        }
    worst = None
    observations = 0
    for i in range(1, len(clean)):
        d0, _, c0 = clean[i - 1]
        d1, o1, _ = clean[i]
        days = (d1 - d0).days
        if d0.weekday() == 4 and days >= spec.weekend_gap_min_days:
            observations += 1
            gap = o1 / c0 - 1.0
            candidate = (abs(gap), gap, d0, d1, days)
            if worst is None or candidate[0] > worst[0]:
                worst = candidate
    if worst is None:
        return {
            "available": False,
            "loss_pct": None,
            "from_date": None,
            "to_date": None,
            "calendar_days": None,
            "direction": None,
            "observations": 0,
            "basis": "bars_weekend_gap",
            "reason": "no Friday close -> next open bars in sample",
        }
    return {
        "available": True,
        "loss_pct": _r(worst[0] * 100.0),
        "from_date": worst[2].isoformat(),
        "to_date": worst[3].isoformat(),
        "calendar_days": worst[4],
        "direction": "gap_down" if worst[1] < 0 else "gap_up",
        "observations": observations,
        "basis": "bars_friday_close_to_next_open",
        "reason": None,
    }


def news_jump_for(bars_rows, day):
    clean = _clean_bars(bars_rows, day)
    if len(clean) < 2:
        return {
            "available": False,
            "loss_pct": None,
            "date": None,
            "direction": None,
            "observations": 0,
            "basis": "bars_worst_1d_close_to_close",
            "reason": "daily bars unavailable",
        }
    worst = None
    for i in range(1, len(clean)):
        d, _, c = clean[i]
        prev_close = clean[i - 1][2]
        ret = c / prev_close - 1.0
        candidate = (abs(ret), ret, d)
        if worst is None or candidate[0] > worst[0]:
            worst = candidate
    return {
        "available": True,
        "loss_pct": _r(worst[0] * 100.0),
        "date": worst[2].isoformat(),
        "direction": "down" if worst[1] < 0 else "up",
        "observations": len(clean) - 1,
        "basis": "bars_worst_1d_close_to_close",
        "reason": None,
    }


def _cluster_info(limits, instruments, day, spec):
    if not isinstance(limits, dict):
        return None
    fresh, _ = _fresh(limits.get("as_of"), day, spec.max_source_age_days)
    if not fresh:
        return None
    clusters = limits.get("clusters")
    if not isinstance(clusters, dict):
        return None
    pairs = clusters.get("pairs")
    if isinstance(pairs, dict):
        for key, row in pairs.items():
            if not isinstance(row, dict):
                continue
            members = row.get("instruments")
            if not isinstance(members, list):
                members = key.split("|")
            if len(members) == 2 and all(m in instruments for m in members):
                return {
                    "pair": list(members),
                    "linked": bool(row.get("linked")),
                    "bases": row.get("bases") or [],
                    "evidence": row.get("evidence") or {},
                    "threshold": clusters.get("threshold"),
                }
    rows = clusters.get("clusters")
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            members = row.get("members")
            if isinstance(members, list) and len(members) == 2 and all(m in instruments for m in members):
                return {
                    "pair": list(members),
                    "linked": True,
                    "bases": row.get("basis") or [],
                    "evidence": {},
                    "threshold": clusters.get("threshold"),
                }
    return None


def correlated_tail(bars, cluster, day, spec):
    if not isinstance(cluster, dict) or not cluster.get("linked"):
        return {
            "available": False,
            "loss_pct": None,
            "pair": cluster.get("pair") if isinstance(cluster, dict) else None,
            "horizon_days": spec.cluster_horizon_days,
            "basis": "bars_equal_weight_cluster_5d",
            "reason": "no linked cluster in 07.09 record",
        }
    pair = cluster.get("pair") or []
    if len(pair) != 2:
        return {
            "available": False,
            "loss_pct": None,
            "pair": pair,
            "horizon_days": spec.cluster_horizon_days,
            "basis": "bars_equal_weight_cluster_5d",
            "reason": "cluster pair incomplete",
        }
    first_rows, _ = _bars_for(bars, pair[0])
    second_rows, _ = _bars_for(bars, pair[1])
    a = {d: c for d, _, c in _clean_bars(first_rows, day)}
    b = {d: c for d, _, c in _clean_bars(second_rows, day)}
    common = sorted(set(a) & set(b))
    h = spec.cluster_horizon_days
    if len(common) <= h:
        return {
            "available": False,
            "loss_pct": None,
            "pair": pair,
            "horizon_days": h,
            "basis": "bars_equal_weight_cluster_5d",
            "reason": "insufficient overlapping bars for cluster tail",
        }
    worst = None
    for i in range(h, len(common)):
        ra = a[common[i]] / a[common[i - h]] - 1.0
        rb = b[common[i]] / b[common[i - h]] - 1.0
        joint = 0.5 * ra + 0.5 * rb
        candidate = (abs(joint), joint, common[i - h], common[i])
        if worst is None or candidate[0] > worst[0]:
            worst = candidate
    rets_a = []
    rets_b = []
    for i in range(1, len(common)):
        rets_a.append(a[common[i]] / a[common[i - 1]] - 1.0)
        rets_b.append(b[common[i]] / b[common[i - 1]] - 1.0)
    corr = _correlation(rets_a, rets_b)
    return {
        "available": True,
        "loss_pct": _r(worst[0] * 100.0),
        "pair": pair,
        "horizon_days": h,
        "from_date": worst[2].isoformat(),
        "to_date": worst[3].isoformat(),
        "overlap_bars": len(common),
        "bar_correlation": _r(corr),
        "linked": True,
        "cluster_bases": cluster.get("bases") or [],
        "cluster_evidence": cluster.get("evidence") or {},
        "basis": "bars_equal_weight_cluster_5d",
        "reason": None,
    }


def _correlation(xs, ys):
    n = min(len(xs), len(ys))
    if n < 2:
        return None
    mx = sum(xs[:n]) / n
    my = sum(ys[:n]) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs[:n], ys[:n]))
    vx = sum((x - mx) ** 2 for x in xs[:n])
    vy = sum((y - my) ** 2 for y in ys[:n])
    if vx <= 0 or vy <= 0:
        return None
    return cov / math.sqrt(vx * vy)


# ---------------------------------------------------------------------------
# Stress assembly, book loss, reverse stress, alerts
# ---------------------------------------------------------------------------

def _scenario_row(name, horizon, values, basis, detail):
    per_instrument = {}
    missing = []
    for instrument in values:
        value = values[instrument]
        if value is None:
            missing.append(instrument)
        else:
            per_instrument[instrument] = _r(abs(float(value)))
    return {
        "name": name,
        "horizon_days": horizon,
        "per_instrument_pct": per_instrument,
        "available": bool(per_instrument),
        "basis": basis,
        "detail": detail,
        "missing": missing,
    }


def _positions_list(positions):
    if isinstance(positions, dict):
        rows = positions.get("positions")
        return rows if isinstance(rows, list) else None
    if isinstance(positions, list):
        return positions
    return None


def _position_notional(row, schedule):
    notional = _num(row.get("notional"))
    if notional is not None:
        return abs(notional)
    lots = _num(row.get("lots"))
    price = _num(row.get("price"))
    instrument = row.get("instrument") or row.get("symbol")
    contract_size = _num((schedule.get(instrument) or {}).get("contract_size"))
    if lots is not None and price is not None and contract_size is not None:
        return abs(lots) * contract_size * price
    return None


def _book_loss(positions, per_instrument_pct, schedule, equity):
    rows = _positions_list(positions)
    if rows is None:
        return {
            "available": False,
            "gross_notional": None,
            "loss_notional": None,
            "loss_pct_equity": None,
            "reason": "positions unavailable — live MT5 positions_get() required",
        }
    if not rows:
        return {
            "available": True,
            "gross_notional": 0.0,
            "loss_notional": 0.0,
            "loss_pct_equity": 0.0 if equity else None,
            "reason": None if equity else "equity unavailable — loss_pct_equity null",
        }
    gross = 0.0
    loss = 0.0
    missing = []
    for row in rows:
        if not isinstance(row, dict):
            missing.append("invalid_row")
            continue
        instrument = row.get("instrument") or row.get("symbol")
        notional = _position_notional(row, schedule)
        if instrument not in per_instrument_pct or notional is None:
            missing.append(instrument or "?")
            continue
        gross += notional
        loss += notional * per_instrument_pct[instrument] / 100.0
    if missing:
        return {
            "available": False,
            "gross_notional": None,
            "loss_notional": None,
            "loss_pct_equity": None,
            "reason": f"position notional or scenario missing for {missing}",
        }
    pct_eq = (loss / equity * 100.0) if equity and equity > 0 else None
    return {
        "available": True,
        "gross_notional": _r(gross),
        "loss_notional": _r(loss),
        "loss_pct_equity": _r(pct_eq),
        "reason": None if pct_eq is not None else "equity unavailable — loss_pct_equity null",
    }


def build_reverse_stress(scenarios, instruments, equity, drawdown_limit_pct, liquidation):
    by_instrument = {}
    for instrument in instruments:
        rows = {}
        for scenario in scenarios:
            value = scenario["per_instrument_pct"].get(instrument)
            if value is None or value <= 0:
                continue
            max_pct_eq = drawdown_limit_pct / value * 100.0
            max_notional = (equity * drawdown_limit_pct / value) if equity and equity > 0 else None
            rows[scenario["name"]] = {
                "loss_pct": value,
                "max_notional_pct_equity": _r(max_pct_eq),
                "max_notional": _r(max_notional),
            }
        by_instrument[instrument] = rows
    stop_available = liquidation.get("stop_out_level_pct") is not None
    return {
        "basis": "max compounding notional before implied loss reaches drawdown_limit_pct of equity: notional / equity = limit_pct / loss_pct",
        "drawdown_limit_pct": drawdown_limit_pct,
        "equity_available": equity is not None,
        "by_instrument": by_instrument,
        "stop_out": {
            "available": stop_available,
            "max_notional_pct_equity": None,
            "reason": None
            if stop_available
            else "stop-out level missing in broker config — reverse stop-out distance unavailable",
        },
        "limitation": "historical scenario hai — future crisis guarantee nahi; hypothetical aur reverse stress sath padho",
    }


def _alert_row(name, status, value, threshold, detail):
    return {
        "name": name,
        "status": status,
        "value": value,
        "threshold": threshold,
        "detail": detail,
    }


def build_alerts(account, margin, liquidation, scenarios, instruments, drawdown_limit_pct, spec):
    rows = []
    if not account.get("available"):
        rows.append(_alert_row("margin_level", "unavailable", None, spec.margin_level_alert_pct, account.get("reason")))
        rows.append(_alert_row("margin_utilization", "unavailable", None, spec.margin_utilization_alert_pct, account.get("reason")))
    else:
        level = margin.get("margin_level_pct")
        if level is None:
            rows.append(_alert_row("margin_level", "unavailable", None, spec.margin_level_alert_pct, "margin level not derivable (margin_used missing/zero)"))
        else:
            status = "alert" if level <= spec.margin_level_alert_pct else "ok"
            rows.append(_alert_row("margin_level", status, _r(level), spec.margin_level_alert_pct, f"margin level {level:.2f}% vs alert {spec.margin_level_alert_pct}%"))
        utilization = margin.get("utilization_pct")
        if utilization is None:
            rows.append(_alert_row("margin_utilization", "unavailable", None, spec.margin_utilization_alert_pct, "margin_used missing"))
        else:
            status = "alert" if utilization > spec.margin_utilization_alert_pct else "ok"
            rows.append(_alert_row("margin_utilization", status, _r(utilization), spec.margin_utilization_alert_pct, f"utilization {utilization:.2f}% vs cap {spec.margin_utilization_alert_pct}%"))

    if not liquidation.get("available"):
        rows.append(_alert_row("liquidation_distance", "unavailable", None, spec.liquidation_alert_distance_pct, liquidation.get("reason")))
        rows.append(_alert_row("stop_out", "unavailable", None, liquidation.get("stop_out_level_pct"), "stop-out level unavailable"))
        rows.append(_alert_row("margin_call", "unavailable", None, liquidation.get("margin_call_level_pct"), "margin-call level unavailable"))
    else:
        distance = liquidation.get("distance_pct")
        status = "alert" if distance is not None and distance <= spec.liquidation_alert_distance_pct else "ok"
        rows.append(_alert_row("liquidation_distance", status, distance, spec.liquidation_alert_distance_pct, f"distance to stop-out {distance:.2f}% of equity"))
        rows.append(_alert_row("stop_out", "alert" if liquidation.get("stop_out_breached") else "ok", liquidation.get("margin_level_pct"), liquidation.get("stop_out_level_pct"), "margin level vs stop-out threshold"))
        if liquidation.get("margin_call_level_pct") is None:
            rows.append(_alert_row("margin_call", "unavailable", None, None, "margin-call level missing in broker config"))
        else:
            rows.append(_alert_row("margin_call", "alert" if liquidation.get("margin_call_breached") else "ok", liquidation.get("margin_level_pct"), liquidation.get("margin_call_level_pct"), "margin level vs margin-call threshold"))

    worst = None
    for scenario in scenarios:
        for instrument, value in scenario["per_instrument_pct"].items():
            candidate = (value, scenario["name"], instrument)
            if worst is None or candidate[0] > worst[0]:
                worst = candidate
    if worst is None:
        rows.append(_alert_row("stress_over_drawdown_at_equity_exposure", "unavailable", None, drawdown_limit_pct, "no stress scenario available"))
    else:
        rows.append(
            _alert_row(
                "stress_over_drawdown_at_equity_exposure",
                "alert" if worst[0] > drawdown_limit_pct else "ok",
                _r(worst[0]),
                drawdown_limit_pct,
                f"worst {worst[2]} {worst[1]} {worst[0]:.2f}% at 1x equity notional vs drawdown limit {drawdown_limit_pct}%",
            )
        )
    return rows


# ---------------------------------------------------------------------------
# Margin forecast for a proposed order
# ---------------------------------------------------------------------------

def forecast_margin(record, instrument, notional, lots=None, price=None):
    """Initial margin forecast for a proposed order.

    Accepts either `notional` (account currency) or `lots` + `price`. Returns
    `available: false` with a reason whenever a required input is missing.
    """
    base = {
        "instrument": instrument,
        "available": False,
        "notional": None,
        "required_margin": None,
        "margin_rate": None,
        "margin_rate_pct": None,
        "margin_rate_basis": None,
        "equity": None,
        "margin_used": None,
        "margin_used_after": None,
        "free_margin_after": None,
        "utilization_pct_after": None,
        "basis": None,
        "reason": None,
    }
    schedule = (record.get("margin_schedule") or {}).get(instrument)
    if not isinstance(schedule, dict):
        base["reason"] = f"margin schedule missing for {instrument}"
        return base
    if schedule.get("conversion_required"):
        base["reason"] = "currency conversion unavailable for quote currency"
        return base
    value = _num(notional)
    if value is None and lots is not None and price is not None:
        contract_size = _num(schedule.get("contract_size"))
        lots_n = _num(lots)
        price_n = _num(price)
        if contract_size is not None and lots_n is not None and price_n is not None:
            value = abs(lots_n) * contract_size * price_n
    if value is None or value <= 0:
        base["reason"] = "notional missing or <= 0 (or lots/price/contract_size unavailable)"
        return base
    rate = _num(schedule.get("margin_rate"))
    if rate is None:
        base["reason"] = "margin_rate unavailable"
        return base
    required = value * rate
    base.update(
        {
            "available": True,
            "notional": _r(value),
            "required_margin": _r(required),
            "margin_rate": _r(rate, 8),
            "margin_rate_pct": _r(rate * 100.0),
            "margin_rate_basis": schedule.get("margin_rate_basis"),
            "basis": schedule.get("margin_rate_basis"),
            "reason": None,
        }
    )
    account = record.get("account") or {}
    if account.get("available") and account.get("equity") is not None:
        equity = account["equity"]
        used = account.get("margin_used")
        base["equity"] = _r(equity)
        base["margin_used"] = _r(used)
        if used is not None:
            after = used + required
            base["margin_used_after"] = _r(after)
            base["free_margin_after"] = _r(equity - after)
            base["utilization_pct_after"] = _r(after / equity * 100.0 if equity > 0 else None)
    else:
        base["reason"] = account.get("reason") or "account unavailable — utilization and free margin after order unavailable"
    return base


# ---------------------------------------------------------------------------
# Main record builder
# ---------------------------------------------------------------------------

def stress_margin_record(
    as_of,
    broker_config=None,
    limits=None,
    carry_records=None,
    vol_records=None,
    cost_records=None,
    bars=None,
    account=None,
    positions=None,
    instruments=None,
    spec=None,
    now=None,
    forecast=None,
):
    spec = spec or StressMarginSpec()
    instruments_tuple = normalize_instruments(instruments if instruments is not None else spec.instruments)
    day_date = _parse_date(as_of)
    day = day_date.isoformat() if day_date else str(as_of)
    now_dt = _now(day, now)

    policy = limits.get("policy") if isinstance(limits, dict) and isinstance(limits.get("policy"), dict) else {}
    effective_drawdown = _num(policy.get("max_drawdown_pct"))
    if effective_drawdown is None or effective_drawdown <= 0:
        effective_drawdown = spec.drawdown_limit_pct
    effective_daily = _num(policy.get("daily_loss_limit_pct"))
    if effective_daily is None or effective_daily <= 0:
        effective_daily = spec.daily_loss_limit_pct

    broker_cfg_out = broker_validation(broker_config, instruments_tuple)
    schedule = build_margin_schedule(broker_config, instruments_tuple)
    account_out = normalize_account(account, now_dt, spec)
    margin_out = margin_block(account_out, spec)
    liquidation_out = liquidation_block(account_out, schedule, broker_config, spec)

    market_risk = extract_market_risk(limits, instruments_tuple, day, spec)
    carry = extract_carry(carry_records, limits, instruments_tuple, day, spec)
    vol = extract_context_records(vol_records, instruments_tuple, day, spec, "04.06 volatility")
    cost = extract_context_records(cost_records, instruments_tuple, day, spec, "07.06 cost_model")

    bars_meta = {}
    gap = {}
    news = {}
    for instrument in instruments_tuple:
        rows, source = _bars_for(bars, instrument)
        clean = _clean_bars(rows, day)
        meta = _bars_meta(clean, day)
        meta["source"] = source
        bars_meta[instrument] = meta
        gap[instrument] = gap_weekend_for(rows, day, spec)
        news[instrument] = news_jump_for(rows, day)

    cluster = _cluster_info(limits, instruments_tuple, day, spec)
    corr_tail = correlated_tail(bars, cluster, day, spec)

    var_values = {inst: (market_risk[inst]["var_1d_pct"] if market_risk[inst]["available"] else None) for inst in instruments_tuple}
    cvar_values = {inst: (market_risk[inst]["cvar_1d_pct"] if market_risk[inst]["available"] else None) for inst in instruments_tuple}
    carry_values = {inst: (carry[inst]["loss_pct"] if carry[inst]["available"] else None) for inst in instruments_tuple}
    gap_values = {inst: (gap[inst]["loss_pct"] if gap[inst]["available"] else None) for inst in instruments_tuple}
    news_values = {inst: (news[inst]["loss_pct"] if news[inst]["available"] else None) for inst in instruments_tuple}
    corr_values = {inst: (corr_tail["loss_pct"] if corr_tail.get("available") else None) for inst in instruments_tuple}

    scenarios = [
        _scenario_row(
            "var_1d_95",
            1,
            var_values,
            "07.09 risk_limits.market_risk.standalone.var_1d_pct",
            "historical 95% VaR (1-day) per instrument; not a worst-case bound",
        ),
        _scenario_row(
            "cvar_1d_95",
            1,
            cvar_values,
            "07.09 risk_limits.market_risk.standalone.cvar_1d_pct",
            "historical 95% CVaR (expected shortfall, 1-day) per instrument",
        ),
        _scenario_row(
            "carry_crash_5d",
            5,
            carry_values,
            "06.05 carry_premium.performance.worst_5day (absolute)",
            "worst carry-crash episode 5-day move, symmetric absolute loss",
        ),
        _scenario_row(
            "gap_weekend",
            1,
            gap_values,
            "daily bars Friday close -> next open (>= 3 calendar days)",
            "worst observed weekend/holiday gap per instrument",
        ),
        _scenario_row(
            "news_jump",
            1,
            news_values,
            "daily bars worst 1-day close-to-close",
            "worst observed single-day move per instrument",
        ),
        _scenario_row(
            "correlated_tail",
            spec.cluster_horizon_days,
            corr_values,
            "07.09 cluster pair + daily bars equal-weight 5d overlap",
            "worst joint 5-day equal-weight cluster move applied to each cluster member",
        ),
    ]

    equity = account_out.get("equity") if account_out.get("available") else None
    for scenario in scenarios:
        loss = _book_loss(positions, scenario["per_instrument_pct"], schedule, equity)
        scenario["book"] = loss
        scenario["book_loss_notional"] = loss["loss_notional"]
        scenario["book_loss_pct_equity"] = loss["loss_pct_equity"]

    per_instrument = {}
    for instrument in instruments_tuple:
        rows = {}
        for scenario in scenarios:
            value = scenario["per_instrument_pct"].get(instrument)
            rows[scenario["name"]] = {
                "loss_pct": value,
                "available": value is not None,
                "basis": scenario["basis"],
            }
        available_rows = [(name, row["loss_pct"]) for name, row in rows.items() if row["loss_pct"] is not None]
        worst = max(available_rows, key=lambda item: item[1]) if available_rows else None
        per_instrument[instrument] = {
            "scenarios": rows,
            "worst_scenario": worst[0] if worst else None,
            "worst_loss_pct": _r(worst[1]) if worst else None,
            "var_1d_95_pct": rows["var_1d_95"]["loss_pct"],
            "cvar_1d_95_pct": rows["cvar_1d_95"]["loss_pct"],
            "carry_crash_5d_pct": rows["carry_crash_5d"]["loss_pct"],
            "gap_weekend_pct": rows["gap_weekend"]["loss_pct"],
            "news_jump_pct": rows["news_jump"]["loss_pct"],
            "correlated_tail_pct": rows["correlated_tail"]["loss_pct"],
        }

    reverse = build_reverse_stress(
        scenarios, instruments_tuple, equity, effective_drawdown, liquidation_out
    )

    worst_overall = None
    for scenario in scenarios:
        for instrument, value in scenario["per_instrument_pct"].items():
            candidate = (value, scenario["name"], instrument)
            if worst_overall is None or candidate[0] > worst_overall[0]:
                worst_overall = candidate

    stress_block = {
        "scenarios": scenarios,
        "per_instrument": per_instrument,
        "worst_case": {
            "scenario": worst_overall[1] if worst_overall else None,
            "instrument": worst_overall[2] if worst_overall else None,
            "loss_pct": _r(worst_overall[0]) if worst_overall else None,
            "basis": "max across available scenario rows",
        },
        "cluster": cluster
        if cluster is not None
        else {"pair": None, "linked": False, "reason": "no cluster evidence in 07.09 record"},
        "correlated_tail": corr_tail,
        "book": _book_loss(positions, {inst: (per_instrument[inst]["worst_loss_pct"] or 0.0) for inst in instruments_tuple}, schedule, equity),
        "reverse_stress": reverse,
        "alerts": build_alerts(
            account_out, margin_out, liquidation_out, scenarios, instruments_tuple, effective_drawdown, spec
        ),
    }

    if broker_cfg_out["valid"]:
        if account_out["available"]:
            status = "evaluated"
            available = True
            reason = "account snapshot fresh; margin schedule and stress evaluated"
        else:
            status = "account_unavailable"
            available = False
            reason = (
                "account snapshot unavailable — margin utilization, margin level and liquidation "
                "distance unavailable; leverage-based margin rate estimate present"
            )
    else:
        status = "config_invalid"
        available = False
        reason = "broker config invalid: " + "; ".join(broker_cfg_out["validation_issues"])

    inputs = {
        "broker_config": {
            "available": broker_cfg_out["available"],
            "valid": broker_cfg_out["valid"],
            "source": "01_integrity/07_instrument_intel/instruments/brokers/exness.json",
            "verified_at": broker_config.get("verified_at") if isinstance(broker_config, dict) else None,
        },
        "risk_limits": {
            "available": isinstance(limits, dict),
            "as_of": limits.get("as_of") if isinstance(limits, dict) else None,
            "policy_digest": policy.get("digest"),
            "source": "07_strategy/09_risk_limits/limits",
        },
        "carry_crash": carry,
        "volatility": vol,
        "cost_model": cost,
        "bars": bars_meta,
        "cluster": cluster
        if cluster is not None
        else {"available": False, "reason": "no cluster evidence in 07.09 record"},
        "account": {
            "available": account_out["available"],
            "as_of": account_out.get("as_of"),
            "reason": account_out.get("reason"),
            "source": "MT5 account_info() snapshot or unavailable",
        },
        "positions": {
            "available": _positions_list(positions) is not None,
            "count": len(_positions_list(positions) or []) if _positions_list(positions) is not None else None,
            "source": "MT5 positions_get() snapshot or unavailable",
        },
    }

    record = {
        "as_of": day,
        "available": available,
        "status": status,
        "reason": reason,
        "account": account_out,
        "margin_level_pct": margin_out.get("margin_level_pct"),
        "equity": margin_out.get("equity"),
        "margin_used": margin_out.get("margin_used"),
        "required_margin": None,
        "margin_rate": None,
        "broker_config": broker_cfg_out,
        "margin_schedule": schedule,
        "instruments": list(instruments_tuple),
        "margin": margin_out,
        "liquidation": liquidation_out,
        "stress": stress_block,
        "inputs": inputs,
        "spec": {
            "component": "08.02 stress_margin",
            "instruments": list(instruments_tuple),
            "margin_rate_formula": "broker margin_rate if present else 1 / leverage (labelled leverage_estimate)",
            "margin_level_formula": "equity / margin_used * 100",
            "utilization_formula": "margin_used / equity * 100",
            "liquidation_formula": "distance = equity - margin_used * stop_out_level / 100; distance_pct = distance / equity * 100",
            "reverse_stress_formula": "max_notional / equity = drawdown_limit_pct / scenario_loss_pct",
            "scenarios": {
                "var_1d_95": {"horizon_days": 1, "basis": "07.09 market_risk standalone historical VaR"},
                "cvar_1d_95": {"horizon_days": 1, "basis": "07.09 market_risk standalone historical CVaR"},
                "carry_crash_5d": {"horizon_days": 5, "basis": "06.05 carry_premium worst 5-day episode (absolute)"},
                "gap_weekend": {"horizon_days": 1, "basis": "daily bars Friday close -> next open gap"},
                "news_jump": {"horizon_days": 1, "basis": "daily bars worst 1-day close-to-close move"},
                "correlated_tail": {"horizon_days": spec.cluster_horizon_days, "basis": "cluster members equal-weight worst 5-day overlap"},
            },
            "account_max_age_minutes": spec.account_max_age_minutes,
            "max_source_age_days": spec.max_source_age_days,
            "drawdown_limit_pct": effective_drawdown,
            "daily_loss_limit_pct": effective_daily,
            "margin_level_alert_pct": spec.margin_level_alert_pct,
            "margin_utilization_alert_pct": spec.margin_utilization_alert_pct,
            "liquidation_alert_distance_pct": spec.liquidation_alert_distance_pct,
            "weekend_gap_min_days": spec.weekend_gap_min_days,
            "fail_closed": True,
            "zero_llm": True,
        },
        "limits": LIMITS,
    }

    if isinstance(forecast, dict):
        fcast = forecast_margin(
            record,
            forecast.get("instrument"),
            forecast.get("notional"),
            lots=forecast.get("lots"),
            price=forecast.get("price"),
        )
        record["forecast"] = fcast
        if fcast.get("available"):
            record["required_margin"] = fcast.get("required_margin")
            record["margin_rate"] = fcast.get("margin_rate")
    return record
