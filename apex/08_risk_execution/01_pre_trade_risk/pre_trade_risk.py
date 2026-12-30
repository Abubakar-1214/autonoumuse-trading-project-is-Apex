"""Pre-trade risk governor — independent, deterministic, pure Python (zero LLM).

Contract: apex/08_risk_execution/01_pre_trade_risk/CONTEXT.md

Layer 07's 07.09 limit verdict runs at intent stage. This is the order-stage
check: every proposed order is re-checked against the 07.09 risk policy and the
account state before it can be routed. Verdict is one of `approved`, `resized`
or `rejected`, with reason codes in a deterministic priority order.

Two rules that never bend:

  * Every check runs — the first failure does not short-circuit the rest, so the
    record shows the whole picture.
  * Fail-closed — a check that cannot be verified is `unavailable`, and
    `unavailable` never passes. "We don't know" is not "safe".

No language model runs here, and no agent can change a limit: the policy is a
versioned Python object pinned by digest.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

UTC = timezone.utc

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)

HORIZON_DAYS = {"1w": 5, "1m": 21, "3m": 63}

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

MODES = ("paper", "micro_live", "live")

CHECK_ORDER = (
    "policy",
    "kill_switch",
    "mode",
    "intent_state",
    "intent_freshness",
    "market_open",
    "account_state",
    "daily_loss",
    "drawdown",
    "exposure",
    "risk_per_trade",
    "margin",
    "spread",
    "news_freeze",
    "duplicate_order",
    "price_stop",
    "lot_size",
)

REASON_PRIORITY = (
    "policy_unavailable",
    "kill_switch_unavailable",
    "kill_switch_armed",
    "mode_unavailable",
    "mode_not_live",
    "intent_unavailable",
    "no_intent",
    "intent_not_propose",
    "intent_stale",
    "intent_expired",
    "market_closed",
    "calendar_unavailable",
    "account_unavailable",
    "daily_loss_breach",
    "drawdown_breach",
    "positions_unavailable",
    "exposure_unavailable",
    "exposure_breach",
    "risk_per_trade_breach",
    "margin_unavailable",
    "margin_breach",
    "spread_unavailable",
    "spread_too_wide",
    "news_unavailable",
    "news_freeze",
    "duplicate_unavailable",
    "duplicate_order",
    "price_stop_missing",
    "price_stop_wrong_side",
    "broker_unavailable",
    "lot_size_invalid",
    "lot_size_adjusted",
)

LIMIT_KEYS = (
    "max_daily_loss_pct",
    "max_drawdown_pct",
    "max_gross_exposure_pct",
    "max_per_instrument_pct",
    "max_per_currency_pct",
    "max_risk_per_trade_pct",
    "max_margin_utilization_pct",
    "max_lots_per_order",
    "max_spread_bps",
    "duplicate_window_minutes",
    "news_blackout_minutes",
    "require_confirmation_for_live",
    "intent_max_age_minutes",
    "account_max_age_minutes",
    "max_source_age_days",
)

CAVEATS = {
    "pure_python_zero_llm": "risk governor is a plain Python service; no LLM tool can change a limit or skip a check",
    "fail_closed": "a check that cannot be verified is `unavailable`, and `unavailable` never passes; reject is the default",
    "all_checks_run": "every check runs on every candidate; the first failure does not short-circuit the rest",
    "account_unavailable": "equity / balance / day P&L come from the live MT5 account_info() — not captured on disk; numbers are not invented",
    "positions_unavailable": "open positions / open orders come from MT5 positions_get()/orders_get() — not captured; exposure and duplicate checks fail closed",
    "not_an_order": "approved / resized is a precondition for 04_order_routing; this record sends nothing",
    "policy_binding": "effective limits are the 07.09 policy (pinned by digest) tightened/defaulted by the governor policy; no caller can raise them",
    "point_in_time": "only sources dated on or before as_of; stale or future-dated sources are refused",
}


@dataclass(frozen=True)
class RiskGovernorPolicy:
    """Governor policy v1. 07.09 policy overrides the overlapping caps when present."""

    version: str = "v1"
    max_daily_loss_pct: float = 2.0
    max_drawdown_pct: float = 8.0
    max_gross_exposure_pct: float = 20.0
    max_per_instrument_pct: float = 10.0
    max_per_currency_pct: float = 15.0
    max_risk_per_trade_pct: float = 1.0
    max_margin_utilization_pct: float = 50.0
    max_lots_per_order: float = 200.0
    max_spread_bps: float = 2.5
    duplicate_window_minutes: int = 60
    news_blackout_minutes: int = 30
    require_confirmation_for_live: bool = True
    intent_max_age_minutes: int = 60
    account_max_age_minutes: int = 15
    max_source_age_days: int = 7
    high_impact_event_types: tuple = HIGH_IMPACT_EVENT_TYPES

    def to_dict(self):
        return {
            "version": self.version,
            "max_daily_loss_pct": self.max_daily_loss_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "max_gross_exposure_pct": self.max_gross_exposure_pct,
            "max_per_instrument_pct": self.max_per_instrument_pct,
            "max_per_currency_pct": self.max_per_currency_pct,
            "max_risk_per_trade_pct": self.max_risk_per_trade_pct,
            "max_margin_utilization_pct": self.max_margin_utilization_pct,
            "max_lots_per_order": self.max_lots_per_order,
            "max_spread_bps": self.max_spread_bps,
            "duplicate_window_minutes": self.duplicate_window_minutes,
            "news_blackout_minutes": self.news_blackout_minutes,
            "require_confirmation_for_live": self.require_confirmation_for_live,
            "intent_max_age_minutes": self.intent_max_age_minutes,
            "account_max_age_minutes": self.account_max_age_minutes,
            "max_source_age_days": self.max_source_age_days,
            "high_impact_event_types": list(self.high_impact_event_types),
        }

    def digest(self):
        blob = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class RiskGovernorSpec:
    check_order: tuple = CHECK_ORDER
    reason_priority: tuple = REASON_PRIORITY
    horizons: dict = None
    allowed_modes: tuple = MODES
    status_values: tuple = ("evaluated", "no_intents", "unavailable")
    verdict_values: tuple = ("approved", "resized", "rejected")
    direction_sign: dict = None
    entry_types: tuple = ("market", "limit")

    def __post_init__(self):
        if self.horizons is None:
            object.__setattr__(self, "horizons", dict(HORIZON_DAYS))
        if self.direction_sign is None:
            object.__setattr__(self, "direction_sign", {"long": 1, "short": -1})

    def to_dict(self):
        return {
            "check_order": list(self.check_order),
            "reason_priority": list(self.reason_priority),
            "horizons": dict(self.horizons),
            "allowed_modes": list(self.allowed_modes),
            "status_values": list(self.status_values),
            "verdict_values": list(self.verdict_values),
            "direction_sign": dict(self.direction_sign),
            "entry_types": list(self.entry_types),
        }


# --------------------------------------------------------------------- helpers


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _round(value, digits=6):
    return None if value is None else round(float(value), digits)


def _date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return date(int(text[:4]), int(text[5:7]), int(text[8:10]))
    except (TypeError, ValueError):
        return None


def _parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        text = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                dt = datetime.fromisoformat(text[:10])
            except ValueError:
                return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _end_of_day(day):
    d = _date(day)
    if d is None:
        return None
    return datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=UTC)


def _moment(day, at):
    """Evaluation instant: explicit `at`, else 12:00 UTC on the as-of day."""
    parsed = _parse_dt(at)
    if parsed is not None:
        return parsed
    d = _date(day)
    if d is None:
        raise ValueError(f"invalid as_of date {day!r}")
    return datetime(d.year, d.month, d.day, 12, 0, tzinfo=UTC)


def _fresh_date(value, day, max_days):
    if value is None:
        return False, "source date missing"
    src = _date(value)
    ref = _date(day)
    if src is None or ref is None:
        return False, "source date unparseable"
    if src > ref:
        return False, f"source dated {src} is after {ref} (future)"
    age = (ref - src).days
    if age > max_days:
        return False, f"source dated {src} is {age} days old (max {max_days})"
    return True, None


def _digest(payload):
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _price(value):
    if isinstance(value, dict):
        for key in ("price", "level", "value"):
            n = _num(value.get(key))
            if n is not None:
                return n
        return None
    return _num(value)


def _intent_ref(instrument, intent, day=None):
    horizon = None
    strategy_id = None
    direction = None
    if isinstance(intent, dict):
        horizon = intent.get("horizon")
        strategy_id = intent.get("strategy_id")
        direction = intent.get("direction")
        if intent.get("intent_ref"):
            return str(intent["intent_ref"])
    return f"{instrument}|{horizon or '?'}|{strategy_id or '?'}|{direction or '?'}|{day or '?'}"


def _order_id_for(intent_ref):
    return "ord-" + hashlib.sha256(str(intent_ref).encode("utf-8")).hexdigest()[:16]


def _intent_time(decision):
    if not isinstance(decision, dict):
        return None
    for key in ("generated_at", "issued_at", "as_of_ts"):
        dt = _parse_dt(decision.get(key))
        if dt is not None and "T" in str(decision.get(key)):
            return dt
    as_of = decision.get("as_of")
    dt = _parse_dt(as_of)
    if dt is None:
        return None
    if "T" in str(as_of):
        return dt
    return _end_of_day(as_of)


# ---------------------------------------------------------------- policy block


def effective_limits(policy, limits, day):
    """Merge the 07.09 policy caps over the governor policy (fail-closed if missing)."""
    base = {key: getattr(policy, key) for key in LIMIT_KEYS}
    info = {"available": False, "as_of": None, "digest": None, "reason": None}
    if not isinstance(limits, dict):
        info["reason"] = "07.09 risk limits record missing — policy cannot be pinned"
        return base, info
    ok, reason = _fresh_date(limits.get("as_of"), day, policy.max_source_age_days)
    if not ok:
        info["reason"] = f"07.09 limits record unusable: {reason}"
        return base, info
    block = limits.get("policy")
    if not isinstance(block, dict):
        info["reason"] = "07.09 limits record has no policy block"
        return base, info
    pct = (block.get("unit_basis") or {}).get("pct_equity") or {}
    overrides = {
        "max_daily_loss_pct": _num(block.get("daily_loss_limit_pct")),
        "max_drawdown_pct": _num(block.get("max_drawdown_pct")),
        "news_blackout_minutes": _num(block.get("event_blackout_minutes")),
        "max_source_age_days": _num(block.get("max_source_age_days")),
        "max_risk_per_trade_pct": _num(pct.get("max_risk_per_trade_pct")),
        "max_gross_exposure_pct": _num(pct.get("max_gross_exposure")),
        "max_per_instrument_pct": _num(pct.get("max_per_instrument_pct")),
        "max_per_currency_pct": _num(pct.get("max_per_currency_pct")),
    }
    for key, value in overrides.items():
        if value is not None:
            base[key] = value
    info.update({"available": True, "as_of": str(limits.get("as_of"))[:10], "digest": block.get("digest"), "reason": None})
    return base, info


def state_snapshot(day, limits, policy=None, spec=None):
    """Light header shared by evaluated / no_intents / unavailable records."""
    policy = policy or RiskGovernorPolicy()
    spec = spec or RiskGovernorSpec()
    limits_dict, limits_info = effective_limits(policy, limits, day)
    return {
        "policy": {
            "version": policy.version,
            "digest": _digest({key: limits_dict[key] for key in LIMIT_KEYS}),
            "defaults_digest": policy.digest(),
            "source": "07.09 limits policy" if limits_info["available"] else "governor defaults (07.09 unavailable)",
            "limits_source": limits_info,
            "limits": {key: limits_dict[key] for key in LIMIT_KEYS},
        },
        "effective": limits_dict,
        "spec": spec.to_dict(),
        "limits": dict(CAVEATS),
    }


# ------------------------------------------------------------------ sub-checks


def _account_block(account, moment, policy):
    if not isinstance(account, dict):
        return {
            "available": False,
            "fresh": False,
            "equity": None,
            "balance": None,
            "day_pnl_pct": None,
            "drawdown_pct": None,
            "as_of": None,
            "reason": "account snapshot unavailable — MT5 account_info() not captured; number not invented",
        }
    equity = _num(account.get("equity"))
    balance = _num(account.get("balance"))
    peak = _num(account.get("peak_equity"))
    day_pnl_pct = _num(account.get("day_pnl_pct"))
    drawdown_pct = _num(account.get("drawdown_pct"))
    if drawdown_pct is None and equity is not None and peak is not None and peak > 0:
        drawdown_pct = (peak - equity) / peak * 100.0
    as_of_raw = account.get("as_of")
    as_of = _parse_dt(as_of_raw)
    fresh = False
    fresh_reason = None
    if as_of is None:
        fresh_reason = "account as_of missing or unparseable"
    else:
        age_min = (moment - as_of).total_seconds() / 60.0
        if age_min < -1.0:
            fresh_reason = f"account snapshot dated {age_min:.1f} min in the future"
        elif age_min > policy.account_max_age_minutes:
            fresh_reason = f"account snapshot is {age_min:.1f} min old (max {policy.account_max_age_minutes})"
        else:
            fresh = True
    missing = []
    if equity is None or equity <= 0:
        missing.append("equity")
    if day_pnl_pct is None:
        missing.append("day_pnl_pct")
    if drawdown_pct is None:
        missing.append("drawdown_pct")
    if balance is None:
        missing.append("balance")
    available = fresh and not missing
    reason = None
    if missing:
        reason = "missing account fields: " + ", ".join(missing)
    if not fresh:
        reason = fresh_reason if reason is None else f"{reason}; {fresh_reason}"
    return {
        "available": available,
        "fresh": fresh,
        "equity": _round(equity, 4),
        "balance": _round(balance, 4),
        "day_pnl_pct": _round(day_pnl_pct, 4),
        "drawdown_pct": _round(drawdown_pct, 4),
        "as_of": as_of.isoformat() if as_of else None,
        "reason": reason,
    }


def _currency_legs(instrument, broker_config):
    if not isinstance(broker_config, dict):
        return None
    sym = (broker_config.get("symbols") or {}).get(instrument)
    if not isinstance(sym, dict):
        return None
    base = sym.get("base")
    quote = sym.get("quote")
    if not base and not quote:
        return None
    return [ccy for ccy in (base, quote) if ccy]


def _contract_size(instrument, broker_config):
    if not isinstance(broker_config, dict):
        return None
    sym = (broker_config.get("symbols") or {}).get(instrument)
    if not isinstance(sym, dict):
        return None
    return _num(sym.get("contract_size"))


def _volume_spec(instrument, broker_config):
    if not isinstance(broker_config, dict):
        return None
    sym = (broker_config.get("symbols") or {}).get(instrument)
    if not isinstance(sym, dict):
        return None
    spec = {
        "volume_min": _num(sym.get("volume_min")),
        "volume_step": _num(sym.get("volume_step")),
        "volume_max": _num(sym.get("volume_max")),
        "contract_size": _num(sym.get("contract_size")),
    }
    if spec["volume_min"] is None or spec["volume_step"] is None or spec["volume_max"] is None:
        return None
    if spec["volume_min"] <= 0 or spec["volume_step"] <= 0 or spec["volume_max"] <= 0:
        return None
    return spec


def _order_notional(instrument, intent, order_plan, broker_config, equity):
    """Order notional in account currency (USD for this account)."""
    plan = order_plan if isinstance(order_plan, dict) else {}
    notional = _num(plan.get("notional"))
    if notional is not None and notional > 0:
        return notional, "order_plan.notional"
    lots = _num(plan.get("lots"))
    if lots is None and isinstance(intent, dict):
        lots = _num((intent.get("size") or {}).get("lots"))
    contract = _contract_size(instrument, broker_config)
    entry = _price(plan.get("entry"))
    if lots is not None and lots > 0 and contract and entry:
        return round(lots * contract * entry, 6), "lots x contract_size x entry"
    size = intent.get("size") if isinstance(intent, dict) else None
    if isinstance(size, dict):
        unit = size.get("unit")
        amount = _num(size.get("notional"))
        if unit == "pct_equity" and amount is not None and amount > 0 and equity is not None and equity > 0:
            return round(amount / 100.0 * equity, 6), "intent.size.notional pct_equity x equity"
        if unit == "quote_currency" and amount is not None and amount > 0:
            return amount, "intent.size.notional quote_currency"
    return None, None


def _exposure_check(instrument, direction, order_notional, positions, broker_config, equity, policy, limits):
    if equity is None or equity <= 0:
        return {
            "status": "unavailable",
            "reason": "account_unavailable",
            "value": None,
            "threshold": None,
            "detail": "equity unavailable — exposure cannot be expressed as % of equity",
            "block": None,
        }
    if positions is None:
        return {
            "status": "unavailable",
            "reason": "positions_unavailable",
            "value": None,
            "threshold": None,
            "detail": "open positions not provided — exposure after the order cannot be verified",
            "block": None,
        }
    if order_notional is None or order_notional <= 0:
        return {
            "status": "unavailable",
            "reason": "exposure_unavailable",
            "value": None,
            "threshold": None,
            "detail": "order notional unavailable — exposure after the order cannot be computed",
            "block": None,
        }
    legs = _currency_legs(instrument, broker_config)
    if not legs:
        return {
            "status": "unavailable",
            "reason": "broker_unavailable",
            "value": None,
            "threshold": None,
            "detail": "broker config has no base/quote legs for this instrument",
            "block": None,
        }
    gross = 0.0
    by_instrument = {}
    by_currency = {}
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        amount = _num(pos.get("notional_signed"))
        if amount is None:
            amount = _num(pos.get("notional"))
            side = pos.get("direction") or pos.get("side")
            sign = 1.0 if side in (LONG, None) else -1.0
            amount = (amount or 0.0) * sign
        inst = pos.get("instrument") or "?"
        gross += abs(amount)
        by_instrument[inst] = by_instrument.get(inst, 0.0) + abs(amount)
        pos_legs = _currency_legs(inst, broker_config) or []
        for ccy in pos_legs:
            by_currency[ccy] = by_currency.get(ccy, 0.0) + abs(amount)
    gross += order_notional
    by_instrument[instrument] = by_instrument.get(instrument, 0.0) + order_notional
    for ccy in legs:
        by_currency[ccy] = by_currency.get(ccy, 0.0) + order_notional

    gross_pct = gross / equity * 100.0
    instrument_pct = by_instrument.get(instrument, 0.0) / equity * 100.0
    currency_pct = {ccy: round(value / equity * 100.0, 4) for ccy, value in sorted(by_currency.items())}
    max_currency_pct = max([instrument_pct] + list(currency_pct.values())) if currency_pct else instrument_pct

    values = {
        "gross_pct": round(gross_pct, 4),
        "instrument_pct": round(instrument_pct, 4),
        "by_currency_pct": currency_pct,
        "order_notional": round(order_notional, 4),
    }
    thresholds = {
        "max_gross_exposure_pct": limits["max_gross_exposure_pct"],
        "max_per_instrument_pct": limits["max_per_instrument_pct"],
        "max_per_currency_pct": limits["max_per_currency_pct"],
    }
    breaches = []
    if gross_pct > limits["max_gross_exposure_pct"]:
        breaches.append(f"gross {gross_pct:.2f}% > {limits['max_gross_exposure_pct']}%")
    if instrument_pct > limits["max_per_instrument_pct"]:
        breaches.append(f"{instrument} {instrument_pct:.2f}% > {limits['max_per_instrument_pct']}%")
    if max_currency_pct > limits["max_per_currency_pct"]:
        breaches.append(f"currency {max_currency_pct:.2f}% > {limits['max_per_currency_pct']}%")
    if breaches:
        return {
            "status": "fail",
            "reason": "exposure_breach",
            "value": values,
            "threshold": thresholds,
            "detail": "; ".join(breaches),
            "block": None,
        }
    return {
        "status": "pass",
        "reason": None,
        "value": values,
        "threshold": thresholds,
        "detail": "gross / per-instrument / per-currency exposure inside caps",
        "block": None,
    }


def _margin_check(margin, order_notional, broker_config, equity, limits):
    if not isinstance(margin, dict) or margin.get("available") is False:
        return {
            "status": "unavailable",
            "reason": "margin_unavailable",
            "value": None,
            "threshold": limits["max_margin_utilization_pct"],
            "detail": "08.02 margin forecast not available — margin requirement and headroom unverified",
        }
    required = _num(margin.get("required_margin"))
    basis = margin.get("basis")
    if required is None:
        rate = _num(margin.get("margin_rate"))
        if rate is None and isinstance(broker_config, dict):
            leverage = _num(broker_config.get("leverage"))
            if leverage and order_notional is not None and leverage > 0:
                rate = 1.0 / leverage
                basis = "leverage_estimate"
        if rate is not None and order_notional is not None and rate >= 0:
            required = order_notional * rate
        elif rate is None:
            return {
                "status": "unavailable",
                "reason": "margin_unavailable",
                "value": None,
                "threshold": limits["max_margin_utilization_pct"],
                "detail": "margin record has no required_margin / margin_rate",
            }
    eq = _num(margin.get("equity"))
    if eq is None:
        eq = equity
    used = _num(margin.get("margin_used"))
    if required is None or eq is None or eq <= 0 or used is None:
        return {
            "status": "unavailable",
            "reason": "margin_unavailable",
            "value": None,
            "threshold": limits["max_margin_utilization_pct"],
            "detail": "margin requirement, equity or margin_used missing",
        }
    after = used + required
    utilization = after / eq * 100.0
    free_after = eq - after
    value = {
        "required_margin": round(required, 4),
        "margin_used": round(used, 4),
        "margin_used_after": round(after, 4),
        "utilization_pct_after": round(utilization, 4),
        "free_margin_after": round(free_after, 4),
        "basis": basis or "margin_record",
    }
    threshold = limits["max_margin_utilization_pct"]
    if utilization > threshold:
        return {
            "status": "fail",
            "reason": "margin_breach",
            "value": value,
            "threshold": threshold,
            "detail": f"margin utilization after order {utilization:.2f}% > {threshold}%",
        }
    return {
        "status": "pass",
        "reason": None,
        "value": value,
        "threshold": threshold,
        "detail": f"margin utilization after order {utilization:.2f}% <= {threshold}%",
    }


def _spread_check(quote, cost, day, moment, limits, policy):
    """Live quote spread if present, else the 07.06 cost-model spread (labelled)."""
    if isinstance(quote, dict):
        bid = _num(quote.get("bid"))
        ask = _num(quote.get("ask"))
        mid = _num(quote.get("mid"))
        if bid is not None and ask is not None and ask > 0 and bid > 0 and ask >= bid:
            if mid is None:
                mid = (ask + bid) / 2.0
            if mid > 0:
                spread_bps = (ask - bid) / mid * 10000.0
                return {
                    "status": "fail" if spread_bps > limits["max_spread_bps"] else "pass",
                    "reason": "spread_too_wide" if spread_bps > limits["max_spread_bps"] else None,
                    "value": {"spread_bps": round(spread_bps, 4), "basis": "live_quote"},
                    "threshold": limits["max_spread_bps"],
                    "detail": (
                        f"live spread {spread_bps:.4f} bps"
                        + (f" > {limits['max_spread_bps']} bps" if spread_bps > limits["max_spread_bps"] else "")
                    ),
                }
    spread_score = None
    basis = None
    estimated = None
    if isinstance(cost, dict):
        fresh, _ = _fresh_date(cost.get("as_of"), day, policy.max_source_age_days)
        if fresh:
            component = (cost.get("components") or {}).get("spread")
            if isinstance(component, dict):
                spread_score = _num(component.get("bps"))
                if spread_score is not None:
                    basis = f"07.06 cost model spread ({component.get('source') or 'cost_model'})"
                    estimated = component.get("estimated")
    if spread_score is None:
        return {
            "status": "unavailable",
            "reason": "spread_unavailable",
            "value": None,
            "threshold": limits["max_spread_bps"],
            "detail": "no live quote and no fresh 07.06 cost-model spread — spread unverified",
        }
    over = spread_score > limits["max_spread_bps"]
    return {
        "status": "fail" if over else "pass",
        "reason": "spread_too_wide" if over else None,
        "value": {"spread_bps": round(spread_score, 4), "basis": basis, "estimated": estimated},
        "threshold": limits["max_spread_bps"],
        "detail": f"spread {spread_score:.4f} bps ({basis})"
        + (f" > {limits['max_spread_bps']} bps" if over else f" <= {limits['max_spread_bps']} bps"),
    }


def _news_check(events, day, moment, at, currencies, limits, policy):
    if events is None:
        return {
            "status": "unavailable",
            "reason": "news_unavailable",
            "value": None,
            "threshold": limits["news_blackout_minutes"],
            "detail": "events feed not loaded — event blackout unverified",
        }
    high_types = {str(item).lower() for item in policy.high_impact_event_types}
    window = limits["news_blackout_minutes"]
    relevant = []
    considered = 0
    day_date = _date(day)
    for event in events:
        if not isinstance(event, dict):
            continue
        considered += 1
        event_type = str(event.get("event_type") or "").lower()
        if event_type not in high_types:
            continue
        event_ccy = event.get("currency")
        if currencies and event_ccy and str(event_ccy).upper() not in currencies:
            continue
        scheduled = _parse_dt(event.get("scheduled_at") or event.get("time") or event.get("published_at"))
        if scheduled is None:
            continue
        if at is not None:
            delta = abs((scheduled - moment).total_seconds()) / 60.0
            if delta <= window:
                relevant.append(
                    {
                        "event_type": event_type,
                        "currency": event_ccy,
                        "scheduled_at": scheduled.isoformat(),
                        "minutes_from_evaluation": _round(delta, 2),
                    }
                )
        else:
            if day_date is not None and scheduled.date() == day_date:
                relevant.append(
                    {
                        "event_type": event_type,
                        "currency": event_ccy,
                        "scheduled_at": scheduled.isoformat(),
                        "minutes_from_evaluation": None,
                    }
                )
    if relevant:
        return {
            "status": "fail",
            "reason": "news_freeze",
            "value": {"high_impact_events": relevant, "events_considered": considered},
            "threshold": window,
            "detail": f"high-impact event inside {window} min blackout window",
        }
    return {
        "status": "pass",
        "reason": None,
        "value": {"high_impact_events": [], "events_considered": considered},
        "threshold": window,
        "detail": "no high-impact event in blackout window",
    }


def _duplicate_check(order_id, intent_ref, instrument, intent, open_orders, prior_orders, moment, policy, at):
    if open_orders is None:
        return {
            "status": "unavailable",
            "reason": "positions_unavailable",
            "value": None,
            "threshold": policy.duplicate_window_minutes,
            "detail": "open orders not provided — duplicate check cannot be verified",
        }
    window = policy.duplicate_window_minutes
    horizon = intent.get("horizon") if isinstance(intent, dict) else None
    direction = intent.get("direction") if isinstance(intent, dict) else None
    matched = []
    for source, items in (("open_order", open_orders), ("prior", prior_orders if isinstance(prior_orders, list) else [])):
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("order_id") == order_id:
                matched.append({"source": source, "match": "order_id", "order_id": order_id})
                continue
            if item.get("intent_ref") and item.get("intent_ref") == intent_ref:
                matched.append({"source": source, "match": "intent_ref", "intent_ref": intent_ref})
                continue
            if (
                source == "open_order"
                and item.get("instrument") == instrument
                and item.get("direction") == direction
                and item.get("horizon") == horizon
            ):
                matched.append({"source": source, "match": "same_instrument_side_horizon"})
                continue
            if source == "prior" and item.get("instrument") == instrument:
                when = _parse_dt(item.get("evaluated_at") or item.get("as_of"))
                if when is not None and abs((moment - when).total_seconds()) / 60.0 <= window:
                    matched.append(
                        {
                            "source": source,
                            "match": "same_instrument_within_window",
                            "minutes": _round(abs((moment - when).total_seconds()) / 60.0, 2),
                        }
                    )
    if matched:
        return {
            "status": "fail",
            "reason": "duplicate_order",
            "value": {"matches": matched, "open_orders_checked": len([o for o in open_orders if isinstance(o, dict)])},
            "threshold": window,
            "detail": f"duplicate of an existing/prior order: {matched[0]['match']}",
        }
    return {
        "status": "pass",
        "reason": None,
        "value": {"matches": [], "open_orders_checked": len([o for o in open_orders if isinstance(o, dict)])},
        "threshold": window,
        "detail": "no duplicate open order or prior approved order for this intent",
    }


def _price_stop_check(order_plan, intent):
    if not isinstance(order_plan, dict):
        return {
            "status": "unavailable",
            "reason": "price_stop_missing",
            "value": None,
            "threshold": "stop on the protective side of entry",
            "detail": "order plan (08.03) missing — stop / TP price not verifiable",
        }
    side = order_plan.get("side") or order_plan.get("direction") or (intent.get("direction") if isinstance(intent, dict) else None)
    entry = _price(order_plan.get("entry"))
    stop = _price(order_plan.get("stop") if order_plan.get("stop") is not None else order_plan.get("stop_loss"))
    take_profit = _price(order_plan.get("take_profit"))
    if side not in SIDES or entry is None or entry <= 0 or stop is None or stop <= 0:
        return {
            "status": "unavailable",
            "reason": "price_stop_missing",
            "value": {"side": side, "entry": entry, "stop": stop},
            "threshold": "entry, stop and side required",
            "detail": "order plan has no valid side / entry / stop price",
        }
    wrong = []
    if side == LONG and not stop < entry:
        wrong.append("long stop must be below entry")
    if side == SHORT and not stop > entry:
        wrong.append("short stop must be above entry")
    if take_profit is not None and take_profit > 0:
        if side == LONG and not take_profit > entry:
            wrong.append("long take-profit must be above entry")
        if side == SHORT and not take_profit < entry:
            wrong.append("short take-profit must be below entry")
    value = {"side": side, "entry": entry, "stop": stop, "take_profit": take_profit}
    if wrong:
        return {
            "status": "fail",
            "reason": "price_stop_wrong_side",
            "value": value,
            "threshold": "stop on the protective side of entry",
            "detail": "; ".join(wrong),
        }
    stop_bps = abs(entry - stop) / entry * 10000.0
    return {
        "status": "pass",
        "reason": None,
        "value": {**value, "stop_bps": round(stop_bps, 4)},
        "threshold": "stop on the protective side of entry",
        "detail": f"{side} stop {stop} on the protective side of entry {entry} ({stop_bps:.2f} bps)",
    }


def _floor_to_step(value, step):
    steps = math.floor(round(float(value) / float(step), 9))
    return round(steps * float(step), 10)


def _lot_size(order_plan, intent, instrument, broker_config, limits, policy):
    volume = _volume_spec(instrument, broker_config)
    if volume is None:
        return {
            "status": "unavailable",
            "reason": "broker_unavailable",
            "value": None,
            "threshold": "broker volume_min / volume_step / volume_max",
            "detail": "broker config or its volume limits missing for this instrument",
        }, None, None
    plan = order_plan if isinstance(order_plan, dict) else {}
    raw = _num(plan.get("lots"))
    if raw is None and isinstance(intent, dict):
        raw = _num((intent.get("size") or {}).get("lots"))
    if raw is None:
        return {
            "status": "unavailable",
            "reason": "lot_size_invalid",
            "value": None,
            "threshold": {"volume_min": volume["volume_min"], "volume_step": volume["volume_step"], "volume_max": volume["volume_max"]},
            "detail": "no lots on the order plan or intent — lot size not verifiable",
        }, None, None
    vmin, step, vmax = volume["volume_min"], volume["volume_step"], volume["volume_max"]
    cap = min(vmax, limits["max_lots_per_order"])
    threshold = {"volume_min": vmin, "volume_step": step, "volume_max": vmax, "max_lots_per_order": limits["max_lots_per_order"]}
    if raw <= 0:
        return {
            "status": "fail",
            "reason": "lot_size_invalid",
            "value": {"lots": raw, "approved_lots": None},
            "threshold": threshold,
            "detail": "lot size must be positive",
        }, None, None
    lots = _floor_to_step(raw, step)
    resized = False
    if lots > cap:
        lots = _floor_to_step(cap, step)
        resized = True
    if lots < vmin - 1e-9:
        return {
            "status": "fail",
            "reason": "lot_size_invalid",
            "value": {"lots": raw, "approved_lots": None},
            "threshold": threshold,
            "detail": f"lot size {raw} rounds below volume_min {vmin} on step {step}",
        }, None, None
    if abs(lots - raw) > 1e-9:
        resized = True
    value = {"lots": raw, "approved_lots": round(lots, 10), "step_rounded": resized}
    if resized:
        detail = f"lots {raw} -> {round(lots, 10)} (volume step {step}, cap {cap})"
    else:
        detail = f"lots {raw} within broker limits (min {vmin}, step {step}, max {vmax})"
    return {
        "status": "pass",
        "reason": None,
        "value": value,
        "threshold": threshold,
        "detail": detail,
        "_resized": resized,
    }, lots, resized


# ------------------------------------------------------------------- main path


def _check(name, status, value=None, threshold=None, detail=None, reason=None, **extra):
    row = {
        "name": name,
        "passed": status == "pass",
        "status": status,
        "value": value,
        "threshold": threshold,
        "detail": detail,
        "reason": reason,
    }
    row.update(extra)
    return row


def evaluate_intent(
    instrument,
    day,
    intent,
    decision=None,
    limits=None,
    account=None,
    positions=None,
    open_orders=None,
    prior_orders=None,
    broker_config=None,
    cost=None,
    events=None,
    quote=None,
    kill_switch=None,
    mode=None,
    margin=None,
    order_plan=None,
    at=None,
    request_mode=None,
    policy=None,
    spec=None,
):
    """Evaluate one proposed order intent. Returns a complete pretrade record."""
    policy = policy or RiskGovernorPolicy()
    spec = spec or RiskGovernorSpec()
    day_str = str(day)[:10]
    moment = _moment(day_str, at)
    snapshot = state_snapshot(day_str, limits, policy, spec)
    eff = snapshot["effective"]

    plan = order_plan if isinstance(order_plan, dict) else None
    intent = intent if isinstance(intent, dict) else {}
    intent_ref = _intent_ref(instrument, intent, day_str)
    order_id = (plan or {}).get("order_id") or _order_id_for(intent_ref + "|" + snapshot["policy"]["digest"])
    req_mode = request_mode or (plan or {}).get("mode") or intent.get("mode") or "paper"
    if req_mode == "live" and (plan or {}).get("live") is False:
        req_mode = "paper"

    checks = []

    # 1. policy -------------------------------------------------------------
    if snapshot["policy"]["limits_source"]["available"]:
        checks.append(
            _check(
                "policy",
                "pass",
                value={"digest": snapshot["policy"]["limits_source"]["digest"], "as_of": snapshot["policy"]["limits_source"]["as_of"]},
                threshold=policy.version,
                detail="07.09 risk limits policy loaded",
            )
        )
    else:
        checks.append(
            _check(
                "policy",
                "unavailable",
                value=None,
                threshold=policy.version,
                detail=snapshot["policy"]["limits_source"]["reason"],
                reason="policy_unavailable",
            )
        )

    # 2. kill switch --------------------------------------------------------
    if not isinstance(kill_switch, dict) or not isinstance(kill_switch.get("armed"), bool):
        checks.append(
            _check(
                "kill_switch",
                "unavailable",
                value=None,
                threshold=False,
                detail="08.08 kill switch state missing/unreadable — fail closed",
                reason="kill_switch_unavailable",
            )
        )
    elif kill_switch["armed"]:
        checks.append(
            _check(
                "kill_switch",
                "fail",
                value=True,
                threshold=False,
                detail=f"kill switch armed ({kill_switch.get('trigger') or 'unknown'})",
                reason="kill_switch_armed",
            )
        )
    else:
        checks.append(_check("kill_switch", "pass", value=False, threshold=False, detail="kill switch clear"))

    # 3. mode ---------------------------------------------------------------
    mode_value = mode.get("mode") if isinstance(mode, dict) else None
    if mode_value not in spec.allowed_modes:
        checks.append(
            _check(
                "mode",
                "unavailable",
                value=mode_value,
                threshold=list(spec.allowed_modes),
                detail="08.09 mode state missing/unreadable — fail closed",
                reason="mode_unavailable",
            )
        )
    elif req_mode == "live" and mode_value == "paper":
        checks.append(
            _check(
                "mode",
                "fail",
                value={"mode": mode_value, "request_mode": req_mode},
                threshold="micro_live or live",
                detail="live send requested while mode is paper",
                reason="mode_not_live",
            )
        )
    else:
        checks.append(
            _check(
                "mode",
                "pass",
                value={"mode": mode_value, "request_mode": req_mode},
                threshold=list(spec.allowed_modes),
                detail=f"mode {mode_value}; request routed as {req_mode}",
            )
        )

    # 4. intent state -------------------------------------------------------
    if not intent:
        checks.append(
            _check(
                "intent_state",
                "fail",
                value=None,
                threshold="propose intent",
                detail="no trade intent supplied",
                reason="no_intent",
            )
        )
    elif isinstance(decision, dict) and decision.get("decision") != "propose":
        checks.append(
            _check(
                "intent_state",
                "fail",
                value=decision.get("decision"),
                threshold="propose",
                detail=f"07.10 decision is {decision.get('decision')} — intent is not a trade proposal",
                reason="intent_not_propose",
            )
        )
    elif isinstance(decision, dict) and isinstance(decision.get("intents"), list) and intent not in decision.get("intents"):
        checks.append(
            _check(
                "intent_state",
                "fail",
                value=intent_ref,
                threshold="propose intent",
                detail="intent is not in the 07.10 decision's proposed intents[]",
                reason="no_intent",
            )
        )
    else:
        checks.append(
            _check(
                "intent_state",
                "pass",
                value="propose",
                threshold="propose",
                detail=f"intent {intent.get('horizon')} {intent.get('direction')} {intent.get('strategy_id')}",
            )
        )

    # 5. intent freshness ---------------------------------------------------
    intent_dt = _intent_time(decision) if isinstance(decision, dict) else None
    if intent_dt is None:
        intent_dt = _end_of_day(decision.get("as_of") if isinstance(decision, dict) else day_str) or _end_of_day(day_str)
    age_minutes = max(0.0, (moment - intent_dt).total_seconds() / 60.0)
    expiry = intent.get("expiry") if isinstance(intent.get("expiry"), dict) else {}
    expiry_days = _num(expiry.get("days"))
    if expiry_days is None:
        expiry_days = _num(spec.horizons.get(intent.get("horizon")))
    intent_day = _date(decision.get("as_of")) if isinstance(decision, dict) else None
    intent_day = intent_day or _date(intent_dt)
    eval_day = moment.date()
    expired = expiry_days is None or (intent_day is not None and eval_day > intent_day + timedelta(days=int(expiry_days)))
    stale = age_minutes > policy.intent_max_age_minutes
    if stale or expired:
        issues = []
        if stale:
            issues.append(f"intent is {age_minutes:.1f} min old (max {policy.intent_max_age_minutes})")
        if expired:
            issues.append("intent is past its expiry window")
        extra_reasons = ["intent_expired"] if stale and expired else []
        checks.append(
            _check(
                "intent_freshness",
                "fail",
                value={
                    "age_minutes": round(age_minutes, 2),
                    "intent_time": intent_dt.isoformat(),
                    "expiry_days": expiry_days,
                },
                threshold=policy.intent_max_age_minutes,
                detail="; ".join(issues),
                reason="intent_stale" if stale else "intent_expired",
                extra_reasons=extra_reasons,
            )
        )
    else:
        checks.append(
            _check(
                "intent_freshness",
                "pass",
                value={"age_minutes": round(age_minutes, 2), "expiry_days": expiry_days},
                threshold=policy.intent_max_age_minutes,
                detail=f"intent {age_minutes:.1f} min old (max {policy.intent_max_age_minutes}), expiry {expiry_days} d",
            )
        )

    # 6. market open --------------------------------------------------------
    try:
        import trading_calendar  # noqa: PLC0415

        is_open = bool(trading_calendar.fx_market_open(moment))
        if is_open:
            checks.append(
                _check(
                    "market_open",
                    "pass",
                    value=True,
                    threshold=True,
                    detail=f"FX week session open at {moment.isoformat()}",
                )
            )
        else:
            checks.append(
                _check(
                    "market_open",
                    "fail",
                    value=False,
                    threshold=True,
                    detail=f"FX week session closed at {moment.isoformat()}",
                    reason="market_closed",
                )
            )
    except Exception as exc:  # noqa: BLE001
        checks.append(
            _check(
                "market_open",
                "unavailable",
                value=None,
                threshold=True,
                detail=f"trading calendar unavailable: {exc}",
                reason="calendar_unavailable",
            )
        )

    # 7. account state ------------------------------------------------------
    acct = _account_block(account, moment, policy)
    if acct["available"]:
        checks.append(
            _check(
                "account_state",
                "pass",
                value={"equity": acct["equity"], "balance": acct["balance"], "as_of": acct["as_of"]},
                threshold=f"fresh <= {policy.account_max_age_minutes} min",
                detail="account equity / balance present and fresh",
            )
        )
    else:
        checks.append(
            _check(
                "account_state",
                "unavailable",
                value={"available": acct["available"], "as_of": acct["as_of"]},
                threshold=f"fresh <= {policy.account_max_age_minutes} min",
                detail=acct["reason"],
                reason="account_unavailable",
            )
        )
    equity = acct["equity"] if acct["fresh"] else None

    # 8. daily loss ---------------------------------------------------------
    if acct["fresh"] and acct["day_pnl_pct"] is not None:
        limit_val = eff["max_daily_loss_pct"]
        breached = acct["day_pnl_pct"] <= -limit_val
        checks.append(
            _check(
                "daily_loss",
                "fail" if breached else "pass",
                value=acct["day_pnl_pct"],
                threshold=-limit_val,
                detail=(
                    f"day P&L {acct['day_pnl_pct']}% <= -{limit_val}% — daily loss limit breached"
                    if breached
                    else f"day P&L {acct['day_pnl_pct']}% above -{limit_val}%"
                ),
                reason="daily_loss_breach" if breached else None,
            )
        )
    else:
        checks.append(
            _check(
                "daily_loss",
                "unavailable",
                value=None,
                threshold=-eff["max_daily_loss_pct"],
                detail="account day P&L unavailable — daily loss limit cannot be verified",
                reason="account_unavailable",
            )
        )

    # 9. drawdown -----------------------------------------------------------
    if acct["fresh"] and acct["drawdown_pct"] is not None:
        limit_val = eff["max_drawdown_pct"]
        breached = acct["drawdown_pct"] >= limit_val
        checks.append(
            _check(
                "drawdown",
                "fail" if breached else "pass",
                value=acct["drawdown_pct"],
                threshold=limit_val,
                detail=(
                    f"drawdown {acct['drawdown_pct']}% >= {limit_val}% — drawdown limit breached"
                    if breached
                    else f"drawdown {acct['drawdown_pct']}% below {limit_val}%"
                ),
                reason="drawdown_breach" if breached else None,
            )
        )
    else:
        checks.append(
            _check(
                "drawdown",
                "unavailable",
                value=None,
                threshold=eff["max_drawdown_pct"],
                detail="account drawdown unavailable — drawdown limit cannot be verified",
                reason="account_unavailable",
            )
        )

    # 10. exposure ----------------------------------------------------------
    order_notional, notional_basis = _order_notional(instrument, intent, plan, broker_config, equity)
    exposure = _exposure_check(
        instrument,
        intent.get("direction"),
        order_notional,
        positions,
        broker_config,
        equity,
        policy,
        eff,
    )
    checks.append(
        _check(
            "exposure",
            exposure["status"],
            value=exposure["value"],
            threshold=exposure["threshold"],
            detail=exposure["detail"],
            reason=exposure["reason"],
        )
    )

    # 11. risk per trade ----------------------------------------------------
    stop_distance = None
    stop_basis = None
    if isinstance(plan, dict):
        plan_entry = _price(plan.get("entry"))
        plan_stop = _price(plan.get("stop") if plan.get("stop") is not None else plan.get("stop_loss"))
        if plan_entry and plan_stop and plan_entry > 0:
            stop_distance = abs(plan_entry - plan_stop) / plan_entry
            stop_basis = "order_plan entry/stop"
    if stop_distance is None and isinstance(intent.get("invalidation"), dict):
        stop_bps = _num(intent["invalidation"].get("stop_bps"))
        if stop_bps is not None and stop_bps > 0:
            stop_distance = stop_bps / 10000.0
            stop_basis = "intent.invalidation.stop_bps"
    if equity is None or equity <= 0:
        checks.append(
            _check(
                "risk_per_trade",
                "unavailable",
                value=None,
                threshold=eff["max_risk_per_trade_pct"],
                detail="account equity unavailable — per-trade risk cannot be expressed as % of equity",
                reason="account_unavailable",
            )
        )
    elif order_notional is None or order_notional <= 0:
        checks.append(
            _check(
                "risk_per_trade",
                "unavailable",
                value=None,
                threshold=eff["max_risk_per_trade_pct"],
                detail="order notional unavailable — per-trade risk cannot be computed",
                reason="exposure_unavailable",
            )
        )
    elif stop_distance is None:
        checks.append(
            _check(
                "risk_per_trade",
                "unavailable",
                value=None,
                threshold=eff["max_risk_per_trade_pct"],
                detail="no stop distance on the order plan or intent — per-trade risk cannot be computed",
                reason="price_stop_missing",
            )
        )
    else:
        risk_amount = order_notional * stop_distance
        risk_pct = risk_amount / equity * 100.0
        over = risk_pct > eff["max_risk_per_trade_pct"]
        checks.append(
            _check(
                "risk_per_trade",
                "fail" if over else "pass",
                value={
                    "risk_pct": round(risk_pct, 4),
                    "risk_amount": round(risk_amount, 4),
                    "stop_distance_pct": round(stop_distance * 100.0, 4),
                    "basis": stop_basis,
                },
                threshold=eff["max_risk_per_trade_pct"],
                detail=(
                    f"per-trade risk {risk_pct:.4f}% {'>' if over else '<='} {eff['max_risk_per_trade_pct']}%"
                ),
                reason="risk_per_trade_breach" if over else None,
            )
        )

    # 12. margin ------------------------------------------------------------
    margin_res = _margin_check(margin, order_notional, broker_config, equity, eff)
    checks.append(
        _check(
            "margin",
            margin_res["status"],
            value=margin_res["value"],
            threshold=margin_res["threshold"],
            detail=margin_res["detail"],
            reason=margin_res["reason"],
        )
    )

    # 13. spread ------------------------------------------------------------
    spread_res = _spread_check(quote, cost, day_str, moment, eff, policy)
    checks.append(
        _check(
            "spread",
            spread_res["status"],
            value=spread_res["value"],
            threshold=spread_res["threshold"],
            detail=spread_res["detail"],
            reason=spread_res["reason"],
        )
    )

    # 14. news freeze -------------------------------------------------------
    currencies = _currency_legs(instrument, broker_config)
    news_res = _news_check(events, day_str, moment, at, currencies, eff, policy)
    checks.append(
        _check(
            "news_freeze",
            news_res["status"],
            value=news_res["value"],
            threshold=news_res["threshold"],
            detail=news_res["detail"],
            reason=news_res["reason"],
        )
    )

    # 15. duplicate order ---------------------------------------------------
    dup_res = _duplicate_check(order_id, intent_ref, instrument, intent, open_orders, prior_orders, moment, policy, at)
    checks.append(
        _check(
            "duplicate_order",
            dup_res["status"],
            value=dup_res["value"],
            threshold=dup_res["threshold"],
            detail=dup_res["detail"],
            reason=dup_res["reason"],
        )
    )

    # 16. price stop --------------------------------------------------------
    stop_res = _price_stop_check(plan, intent)
    checks.append(
        _check(
            "price_stop",
            stop_res["status"],
            value=stop_res["value"],
            threshold=stop_res["threshold"],
            detail=stop_res["detail"],
            reason=stop_res["reason"],
        )
    )

    # 17. lot size ----------------------------------------------------------
    lots_row, approved_lots, resized = _lot_size(plan, intent, instrument, broker_config, eff, policy)
    checks.append(
        _check(
            "lot_size",
            lots_row["status"],
            value=lots_row["value"],
            threshold=lots_row["threshold"],
            detail=lots_row["detail"],
            reason=lots_row["reason"],
        )
    )

    failing = [row for row in checks if row["status"] != "pass"]
    reasons = []
    for row in failing:
        if row.get("reason"):
            reasons.append(row["reason"])
        for extra in row.get("extra_reasons") or []:
            reasons.append(extra)
    if failing:
        verdict = "rejected"
        approved_lots = None
    elif resized:
        verdict = "resized"
        reasons = ["lot_size_adjusted"]
    else:
        verdict = "approved"
        reasons = []

    order_of = {code: index for index, code in enumerate(spec.reason_priority)}
    unique = []
    for code in reasons:
        if code not in unique:
            unique.append(code)
    unique.sort(key=lambda item: (order_of.get(item, len(order_of)), item))

    record = _skeleton(
        order_id=order_id,
        intent_ref=intent_ref,
        instrument=instrument,
        day=day_str,
        available=True,
        status="evaluated",
        verdict=verdict,
        reason_codes=unique,
        snapshot=snapshot,
        account=acct,
        checks=checks,
        approved_lots=approved_lots,
    )
    record["evaluated_at"] = moment.isoformat()
    record["intent"] = {
        "horizon": intent.get("horizon"),
        "days": intent.get("days"),
        "direction": intent.get("direction"),
        "strategy_id": intent.get("strategy_id"),
        "size": intent.get("size") if isinstance(intent.get("size"), dict) else None,
        "invalidation": intent.get("invalidation") if isinstance(intent.get("invalidation"), dict) else None,
        "expiry": intent.get("expiry") if isinstance(intent.get("expiry"), dict) else None,
    }
    record["order"] = _order_summary(plan)
    record["exposure"] = {
        "order_notional": _round(order_notional, 4),
        "notional_basis": notional_basis,
        "after": exposure["value"],
    }
    record["mode"] = {
        "mode": mode_value,
        "request_mode": req_mode,
        "available": mode_value in spec.allowed_modes,
    }
    record["kill_switch"] = {
        "available": isinstance(kill_switch, dict) and isinstance(kill_switch.get("armed"), bool),
        "armed": kill_switch.get("armed") if isinstance(kill_switch, dict) else None,
        "trigger": kill_switch.get("trigger") if isinstance(kill_switch, dict) else None,
    }
    record["inputs"] = _inputs_summary(
        decision=decision,
        limits=limits,
        account=account,
        positions=positions,
        open_orders=open_orders,
        broker_config=broker_config,
        cost=cost,
        events=events,
        quote=quote,
        kill_switch=kill_switch,
        mode=mode,
        margin=margin,
        order_plan=plan,
    )
    return record


def _order_summary(plan):
    if not isinstance(plan, dict):
        return None
    return {
        "order_id": plan.get("order_id"),
        "status": plan.get("status"),
        "side": plan.get("side") or plan.get("direction"),
        "lots": plan.get("lots"),
        "notional": plan.get("notional"),
        "entry": _price(plan.get("entry")),
        "stop": _price(plan.get("stop") if plan.get("stop") is not None else plan.get("stop_loss")),
        "take_profit": _price(plan.get("take_profit")),
        "mode": plan.get("mode"),
    }


def _inputs_summary(**items):
    summary = {}
    for key, value in items.items():
        if key in ("decision", "limits", "cost", "order_plan"):
            summary[key] = {
                "available": isinstance(value, dict),
                "as_of": value.get("as_of") if isinstance(value, dict) else None,
            }
        else:
            summary[key] = {
                "available": value is not None,
                "as_of": (value.get("as_of") if isinstance(value, dict) else None),
            }
    return summary


def _skeleton(order_id, intent_ref, instrument, day, available, status, verdict, reason_codes, snapshot, account, checks, approved_lots):
    return {
        "order_id": order_id,
        "intent_ref": intent_ref,
        "instrument": instrument,
        "as_of": day,
        "evaluated_at": _moment(day, None).isoformat(),
        "available": available,
        "status": status,
        "verdict": verdict,
        "reason_codes": list(reason_codes),
        "policy": snapshot["policy"],
        "account": account,
        "checks": checks,
        "approved_lots": approved_lots,
        "intent": None,
        "order": None,
        "exposure": None,
        "mode": None,
        "kill_switch": None,
        "inputs": {},
        "spec": snapshot["spec"],
        "limits": snapshot["limits"],
    }


def _match_order_plan(plans, instrument, intent, day):
    if not plans:
        return None
    ref = _intent_ref(instrument, intent, day)
    horizon = intent.get("horizon")
    direction = intent.get("direction")
    strategy_id = intent.get("strategy_id")
    for plan in plans:
        if not isinstance(plan, dict):
            continue
        if plan.get("intent_ref") == ref:
            return plan
        if (
            plan.get("instrument") in (instrument, None)
            and plan.get("horizon") == horizon
            and (plan.get("direction") or plan.get("side")) == direction
            and plan.get("strategy_id") == strategy_id
        ):
            return plan
    return None


def pretrade_records(
    instrument,
    day,
    decision=None,
    limits=None,
    account=None,
    positions=None,
    open_orders=None,
    prior_orders=None,
    broker_config=None,
    cost=None,
    events=None,
    quote=None,
    kill_switch=None,
    mode=None,
    margin=None,
    order_plans=None,
    at=None,
    request_mode=None,
    policy=None,
    spec=None,
):
    """All pretrade records for one instrument on one day.

    One record per proposed intent; a single `no_intents` record when 07.10
    proposed nothing; a single `unavailable` record when the 07.10 record is
    missing/stale. Nothing is approved without a recorded check.
    """
    policy = policy or RiskGovernorPolicy()
    spec = spec or RiskGovernorSpec()
    day_str = str(day)[:10]
    moment = _moment(day_str, at)
    snapshot = state_snapshot(day_str, limits, policy, spec)
    acct = _account_block(account, moment, policy)

    if not isinstance(decision, dict):
        record = _skeleton(
            f"unavailable-{instrument}-{day_str}",
            None,
            instrument,
            day_str,
            False,
            "unavailable",
            None,
            ["intent_unavailable"],
            snapshot,
            acct,
            [],
            None,
        )
        record["evaluated_at"] = moment.isoformat()
        record["inputs"] = {"decision": {"available": False, "as_of": None}}
        return [record]

    fresh, reason = _fresh_date(decision.get("as_of"), day_str, policy.max_source_age_days)
    if not fresh:
        record = _skeleton(
            f"unavailable-{instrument}-{day_str}",
            None,
            instrument,
            day_str,
            False,
            "unavailable",
            None,
            ["intent_unavailable"],
            snapshot,
            acct,
            [],
            None,
        )
        record["evaluated_at"] = moment.isoformat()
        record["inputs"] = {"decision": {"available": False, "as_of": decision.get("as_of"), "reason": reason}}
        return [record]

    instrument = decision.get("instrument") or instrument
    intents = decision.get("intents") if isinstance(decision.get("intents"), list) else []
    if decision.get("decision") != "propose" or not intents:
        record = _skeleton(
            f"no_intents-{instrument}-{day_str}",
            None,
            instrument,
            day_str,
            True,
            "no_intents",
            None,
            ["no_intent"],
            snapshot,
            acct,
            [],
            None,
        )
        record["evaluated_at"] = moment.isoformat()
        record["inputs"] = {
            "decision": {
                "available": True,
                "as_of": decision.get("as_of"),
                "decision": decision.get("decision"),
                "intents": 0,
            }
        }
        return [record]

    plans = order_plans if isinstance(order_plans, list) else ([order_plans] if isinstance(order_plans, dict) else [])
    records = []
    for intent in intents:
        if not isinstance(intent, dict):
            continue
        plan = _match_order_plan(plans, instrument, intent, day_str)
        records.append(
            evaluate_intent(
                instrument,
                day_str,
                intent,
                decision=decision,
                limits=limits,
                account=account,
                positions=positions,
                open_orders=open_orders,
                prior_orders=prior_orders,
                broker_config=broker_config,
                cost=cost,
                events=events,
                quote=quote,
                kill_switch=kill_switch,
                mode=mode,
                margin=margin,
                order_plan=plan,
                at=at,
                request_mode=request_mode,
                policy=policy,
                spec=spec,
            )
        )
    return records
