"""Transaction cost: spread, slippage, carry — aur breakeven edge.

Contract: apex/07_strategy/06_cost_model/CONTEXT.md

Har verdict se pehle yeh sawal aata hai: "iska round-trip cost kitna hai, aur kitna edge
bachta hai?" Cost char tukron mein:

    round_trip_bps = spread_bps + slippage_bps + commission_bps + carry_bps

    spread      quoted spread, ek round trip ka crossing cost (buy ask, sell bid)
    slippage    own impact — gold par 02.08 ka square-root curve, warna spread ka multiple
    commission  koi record nahi — 0, magar estimated flag ke saath
    carry       broker swap / holding period — side ke hisaab se (long vs short alag)

Har component batata hai ke woh `estimated` hai ya observed, aur `thin_evidence` hai ya
nahi. Jo cheez record mein nahi hai woh zero nahi hoti chupke — estimated hoti hai,
wajah ke saath.

Sign convention: sab components **cost** hain, bps mein, positive = aap dete hain.
Carry credit (agar swap positive ho) negative cost hota hai. Isi liye
`round_trip_bps` seedha components ka sum hai.

`min_edge_bps = round_trip_bps + safety_margin` — is se neeche koi edge "edge" nahi.

Breakeven edge side aur horizon ke saath badalta hai: EURUSD long 1m carry ~15.7 bps
hai jabke short ka swap 0 hai — wahi signal, wahi entry, do alag breakeven.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

LONG = "long"
SHORT = "short"
SIDES = (LONG, SHORT)


@dataclass(frozen=True)
class CostSpec:
    base_participation: float = 0.01
    horizons: dict = field(default_factory=lambda: {"1w": 5, "1m": 21, "3m": 63})
    safety_margin_fraction: float = 0.25
    default_spread_bps: dict = field(default_factory=lambda: {"EURUSD": 1.0, "XAUUSD": 1.5})
    slippage_spread_multiple: float = 1.0
    nights_per_bar: float = 1.4
    max_source_age_days: int = 7
    min_spread_bars: int = 500
    min_spread_sessions: int = 2
    capacity_edges_bps: tuple = (5.0, 10.0, 20.0)
    legs: int = 2

    def to_dict(self):
        return {
            "base_participation": self.base_participation,
            "horizons": dict(self.horizons),
            "safety_margin_fraction": self.safety_margin_fraction,
            "default_spread_bps": dict(self.default_spread_bps),
            "slippage_spread_multiple": self.slippage_spread_multiple,
            "nights_per_bar": self.nights_per_bar,
            "nights_per_bar_rule": "5 trading bars = 7 charged swap nights (weekend + Wednesday triple swap)",
            "max_source_age_days": self.max_source_age_days,
            "min_spread_bars": self.min_spread_bars,
            "min_spread_sessions": self.min_spread_sessions,
            "capacity_edges_bps": list(self.capacity_edges_bps),
            "legs": self.legs,
            "sign_convention": "all components are cost in bps; positive = paid, negative = earned",
        }


LIMITS = {
    "no_commission_record": "broker spec (exness.json) mein commission field nahi — 0 assume kiya, estimated",
    "eurusd_spread_default": "EURUSD ka spread record nahi — 1.0 bp conservative default, estimated",
    "gold_spread_thin": "gold spread 0.549 bps 200 M1 bars se, ek London session — thin_evidence",
    "impact_prior": "impact curve bar tick volume par calibrated hai, fills par nahi; curve record mein capture date nahi",
    "lots_to_participation": "lots ko participation mein badalna identifiable nahi — capacity participation space mein hai",
    "carry_current_swap": "broker swap aaj ka snapshot hai, historical swap nahi; triple swap nights_per_bar se average",
    "carry_gold_no_rate_benchmark": "gold par rate differential benchmark nahi — broker swap use hua (long pays, short 0)",
    "uip": "positive carry appreciation ka signal nahi — UIP empirically fail karta hai",
    "slippage_legs": "round-trip slippage = 2 x one-side impact (entry + exit)",
    "not_a_forecast": "yeh cost structure hai, price forecast nahi",
    "stale_sources": "as_of se aage ya max_source_age_days se purana source use nahi hota",
}


def _day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _age_days(source_date, as_of):
    left, right = _day(source_date), _day(as_of)
    if left is None or right is None:
        return None
    return (right - left).days


def _fresh(source_date, as_of, spec):
    age = _age_days(source_date, as_of)
    if age is None:
        return None
    if age < 0 or age > spec.max_source_age_days:
        return None
    return age


def _record_of(item):
    if isinstance(item, dict) and "record" in item:
        return item.get("record") or {}, item.get("date")
    return item or {}, None


def _spread_date(record, envelope_date):
    if envelope_date:
        return str(envelope_date)[:10]
    rows = record.get("rows") or []
    if rows and rows[-1].get("time"):
        return str(rows[-1]["time"])[:10]
    return None


def spread_component(instrument, spread, as_of, spec):
    """Quoted spread ek round trip — observed record agar taaza hai, warna default."""
    record, envelope_date = _record_of(spread)
    source_date = _spread_date(record, envelope_date) if record else None
    age = _fresh(source_date, as_of, spec) if source_date else None
    observed = record.get("spread_bps_median") if record else None

    if age is not None and observed is not None:
        sessions = sorted((record.get("baselines") or {}).keys())
        bars = int(record.get("bars") or 0)
        thin = bars < spec.min_spread_bars or len(sessions) < spec.min_spread_sessions
        return {
            "bps": round(float(observed), 4),
            "bps_p95": record.get("spread_bps_p95"),
            "estimated": False,
            "thin_evidence": thin,
            "source": "02_microstructure/05_spread_state",
            "record_date": source_date,
            "age_days": age,
            "bars": bars,
            "sessions": sessions,
            "reason": (
                f"observed spread: {bars} bars, {len(sessions)} session(s)"
                + (" — thin_evidence" if thin else "")
            ),
        }

    if record and source_date:
        if age is None:
            reason = f"spread record dated {source_date} is not usable as of {as_of} (stale or future)"
        else:
            reason = "spread record has no median spread"
    else:
        reason = f"no spread record for {instrument}"

    default = spec.default_spread_bps.get(instrument)
    return {
        "bps": round(float(default), 4) if default is not None else None,
        "bps_p95": None,
        "estimated": True,
        "thin_evidence": True,
        "source": "conservative_default",
        "record_date": None,
        "age_days": None,
        "bars": 0,
        "sessions": [],
        "reason": reason + (
            f"; conservative default {default} bps"
            if default is not None
            else "; no conservative default for this instrument"
        ),
    }


def _curve_of(impact):
    if not isinstance(impact, dict):
        return None
    curve = impact.get("curve") if "curve" in impact else impact
    if not isinstance(curve, dict) or not curve.get("calibrated"):
        return None
    if curve.get("Y") is None or curve.get("sigma_bps") is None:
        return None
    return curve


def slippage_component(instrument, spread_bps, spread_estimated, impact, spec):
    """Own impact — 02.08 ka sqrt curve jahan ho, warna spread ka multiple."""
    curve = _curve_of(impact)
    if curve is not None:
        y = float(curve["Y"])
        sigma = float(curve["sigma_bps"])
        band = curve.get("Y_band") or [y, y]
        root = math.sqrt(spec.base_participation)
        per_side = y * sigma * root
        return {
            "model": "sqrt_law",
            "slippage_bps": round(spec.legs * per_side, 4),
            "per_side_bps": round(per_side, 4),
            "band_low_bps": round(spec.legs * float(band[0]) * sigma * root, 4),
            "band_high_bps": round(spec.legs * float(band[1]) * sigma * root, 4),
            "base_participation": spec.base_participation,
            "legs": spec.legs,
            "Y": y,
            "sigma_bps": sigma,
            "Y_band": [float(band[0]), float(band[1])],
            "calibration_source": impact.get("calibration_source"),
            "calibration_bars": curve.get("calibration_bars"),
            "estimated": False,
            "thin_evidence": True,
            "source": "02_microstructure/08_market_impact",
            "reason": "sqrt-law curve on bar tick volume (a prior, not fills)",
        }

    multiple = spec.slippage_spread_multiple
    return {
        "model": "spread_multiple",
        "slippage_bps": round(multiple * float(spread_bps), 4),
        "multiple": multiple,
        "base_participation": spec.base_participation,
        "legs": spec.legs,
        "estimated": True,
        "thin_evidence": True,
        "source": "no_impact_curve",
        "reason": f"no market-impact curve for {instrument}; slippage = {multiple} x spread (conservative default)"
        + (" (spread itself estimated)" if spread_estimated else ""),
    }


def commission_component():
    return {
        "bps": 0.0,
        "estimated": True,
        "thin_evidence": True,
        "available": False,
        "source": "no_commission_record",
        "reason": "exness.json has no commission field; zero assumed (spread account) — verify on an account statement",
    }


def carry_component(instrument, forward, as_of, spec):
    """Broker swap per night, side ke hisaab se, cost bps mein (negative = credit)."""
    record = forward.get("record") if isinstance(forward, dict) and "record" in forward else forward
    empty = {"long": 0.0, "short": 0.0}
    if not isinstance(record, dict) or not record.get("available"):
        return {
            "available": False,
            "estimated": True,
            "thin_evidence": True,
            "source": "04_rates/03_fx_forward",
            "carry_as_of": None,
            "age_days": None,
            "kind": None,
            "verdict": None,
            "per_night_bps": empty,
            "pct_per_year": {"long": None, "short": None},
            "rate_benchmark": {"available": False, "expected_long_carry_pct": None},
            "reason": f"no usable forward/swap record for {instrument}; carry set to 0 (estimated)",
        }

    source_date = record.get("as_of")
    age = _fresh(source_date, as_of, spec) if source_date else None
    swap = record.get("swap") or {}
    if age is None or not swap.get("available"):
        why = (
            f"forward record dated {source_date} is stale or future as of {as_of}"
            if age is None and source_date
            else "swap leg unavailable"
        )
        return {
            "available": False,
            "estimated": True,
            "thin_evidence": True,
            "source": "04_rates/03_fx_forward",
            "carry_as_of": source_date,
            "age_days": age,
            "kind": record.get("kind"),
            "verdict": (record.get("verdict") or {}).get("label"),
            "per_night_bps": empty,
            "pct_per_year": {"long": None, "short": None},
            "rate_benchmark": {"available": False, "expected_long_carry_pct": None},
            "reason": why + "; carry set to 0 (estimated)",
        }

    per_night_bps = {}
    pct_per_year = {}
    for side in SIDES:
        leg = swap.get(side) or {}
        per_night = leg.get("pct_per_night")
        per_night_bps[side] = round(-float(per_night) * 100.0, 6) + 0.0 if per_night is not None else 0.0
        pct_per_year[side] = leg.get("pct_per_year")

    rates = record.get("rates") or {}
    expected = rates.get("expected_long_carry_pct")
    verdict = (record.get("verdict") or {}).get("label")
    note = (
        "broker swap snapshot (what the account pays); per-night cost, negative pct = cost"
    )
    if verdict == "no_rate_benchmark":
        note = (
            "no rate-differential benchmark (metal); broker swap used — long pays per night, short is zero"
        )
    return {
        "available": True,
        "estimated": False,
        "thin_evidence": True,
        "source": "04_rates/03_fx_forward",
        "carry_as_of": str(source_date)[:10],
        "age_days": age,
        "kind": record.get("kind"),
        "verdict": verdict,
        "per_night_bps": per_night_bps,
        "pct_per_year": pct_per_year,
        "rate_benchmark": {
            "available": expected is not None,
            "expected_long_carry_pct": expected,
        },
        "note": note,
        "reason": "broker swap snapshot; history nahi (single current swap)",
    }


def horizon_costs(days, spread_bps, slippage_bps, commission_bps, carry_per_night, spec):
    nights = round(days * spec.nights_per_bar, 2)
    sides = {}
    for side in SIDES:
        spread = round(float(spread_bps), 4)
        slippage = round(float(slippage_bps), 4)
        commission = round(float(commission_bps), 4)
        carry = round(float(carry_per_night.get(side, 0.0)) * nights, 4)
        round_trip = round(spread + slippage + commission + carry, 4)
        margin = round(round_trip * spec.safety_margin_fraction, 4)
        sides[side] = {
            "spread_bps": spread,
            "slippage_bps": slippage,
            "commission_bps": commission,
            "carry_bps": carry,
            "round_trip_bps": round_trip,
            "safety_margin_bps": margin,
            "min_edge_bps": round(round_trip + margin, 4),
        }
    return {"days": days, "nights": nights, "sides": sides}


def capacity_for(instrument, impact, spread_bps, spec):
    """Kitni size tak own impact edge ko na kha jaye — participation space mein."""
    curve = _curve_of(impact)
    if curve is None:
        return {
            "available": False,
            "thin_evidence": True,
            "reason": f"no market-impact curve for {instrument}; capacity in participation space unavailable",
        }
    per_unit_round_trip = spec.legs * float(curve["Y"]) * float(curve["sigma_bps"])
    if per_unit_round_trip <= 0:
        return {
            "available": False,
            "thin_evidence": True,
            "reason": "impact curve has non-positive slope",
        }
    by_edge = {}
    for edge in spec.capacity_edges_bps:
        key = str(int(edge)) if float(edge).is_integer() else str(edge)
        by_edge[key] = round((float(edge) / per_unit_round_trip) ** 2, 4)
    dominance = round((float(spread_bps) / per_unit_round_trip) ** 2, 4)
    return {
        "available": True,
        "thin_evidence": True,
        "basis": "participation_of_median_bar_tick_volume",
        "round_trip_impact_per_sqrt_participation_bps": round(per_unit_round_trip, 4),
        "spread_dominance_participation": dominance,
        "max_participation_by_edge_bps": by_edge,
        "notional": {
            "available": False,
            "reason": "lots to participation not identifiable; median bar volume is broker tick count, not trade size",
        },
        "reason": (
            "max participation where round-trip own impact equals the stated edge; "
            f"below participation {dominance} the spread exceeds own impact"
        ),
    }


def cost_state(instrument, as_of, spread=None, impact=None, forward=None, spec=None):
    """Ek instrument ka poora cost record — components + per-horizon breakeven."""
    spec = spec or CostSpec()
    name = str(instrument).upper()
    day = str(as_of)[:10]

    spread_c = spread_component(name, spread, day, spec)
    if spread_c.get("bps") is None:
        return {
            "instrument": name,
            "as_of": day,
            "available": False,
            "reason": spread_c.get("reason") or f"no cost basis for {name}",
            "data_through": day,
            "estimated": True,
            "thin_evidence": True,
            "components": {},
            "base": {"participation": spec.base_participation, "legs": spec.legs},
            "horizons": {},
            "capacity": {"available": False, "thin_evidence": True, "reason": "cost model unavailable"},
            "spec": spec.to_dict(),
            "limits": LIMITS,
        }

    slippage_c = slippage_component(name, spread_c["bps"], spread_c["estimated"], impact, spec)
    commission_c = commission_component()
    carry_c = carry_component(name, forward, day, spec)

    components = {
        "spread": spread_c,
        "slippage": slippage_c,
        "commission": commission_c,
        "carry": carry_c,
    }

    horizons = {
        horizon: horizon_costs(
            days,
            spread_c["bps"],
            slippage_c["slippage_bps"],
            commission_c["bps"],
            carry_c["per_night_bps"],
            spec,
        )
        for horizon, days in spec.horizons.items()
    }

    ex_carry = round(spread_c["bps"] + slippage_c["slippage_bps"] + commission_c["bps"], 4)
    base = {
        "participation": spec.base_participation,
        "legs": spec.legs,
        "order_size_basis": "share of a median bar's tick volume",
        "spread_bps": spread_c["bps"],
        "slippage_bps": slippage_c["slippage_bps"],
        "commission_bps": commission_c["bps"],
        "round_trip_ex_carry_bps": ex_carry,
        "min_edge_ex_carry_bps": round(ex_carry * (1.0 + spec.safety_margin_fraction), 4),
    }

    dates = [value for value in (spread_c.get("record_date"), carry_c.get("carry_as_of")) if value]
    data_through = max(dates) if dates else day

    estimated = any(
        component.get("estimated") for component in components.values()
    )
    thin = any(component.get("thin_evidence") for component in components.values())

    return {
        "instrument": name,
        "as_of": day,
        "available": True,
        "data_through": data_through,
        "estimated": bool(estimated),
        "thin_evidence": bool(thin),
        "components": components,
        "base": base,
        "horizons": horizons,
        "capacity": capacity_for(name, impact, spread_c["bps"], spec),
        "spec": spec.to_dict(),
        "limits": LIMITS,
    }
