"""Roll cost, swap carry aur UIP — jo humare account par asar dalta hai.

Contract: apex/04_rates/03_fx_forward/CONTEXT.md

Contract forward points maangta hai. Interbank forward points ka source nahi hai, is liye
record do hisson mein banta hai:

    swap leg     broker ka asli rollover charge (MT5 symbol_info) — yeh maujood hai
    forward leg  interbank forward points — `available: false`, wajah ke saath

Swap leg itni ahem is liye hai ke yeh **hamare** account ka asli number hai. Broker
swap points mein charge karta hai, aur us charge mein rate differential ke ilawa markup
aur asymmetry hoti hai. Yahan woh teeno alag alag dikhaye jate hain:

    expected   base rate - quote rate  (UIP: long base par yeh milna chahiye)
    actual     broker swap, annualised
    deviation  actual - expected  (broker ka markup; CIP deviation ka proxy)

Aur ek cheez jo forward premium ke saath aam ghalti hai: forward premium **expected
depreciation nahi** hota (UIP failure). Is liye `uip` section yeh likhta hai ke carry
positive hone ka matlab currency appreciation nahi.
"""

from __future__ import annotations

from dataclasses import dataclass

MATCHES = "carry_matches"
MARKUP = "broker_markup"
ASYMMETRIC = "carry_asymmetric"
UNAVAILABLE = "unavailable"
NO_BENCHMARK = "no_rate_benchmark"

KIND_FX = "fx_rate_carry"
KIND_METAL = "metal_storage_carry"


@dataclass(frozen=True)
class CarrySpec:
    nights_per_year: int = 365
    markup_floor_bp: float = 25.0
    asymmetry_floor: float = 0.5

    def to_dict(self):
        return {
            "nights_per_year": self.nights_per_year,
            "markup_floor_bp": self.markup_floor_bp,
            "asymmetry_floor": self.asymmetry_floor,
        }


def parse_estr(text):
    """ECB csvdata for the euro short-term rate into [(date, value)], oldest first."""
    rows = []
    for line in str(text).strip().splitlines()[1:]:
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            rows.append((parts[-2], float(parts[-1])))
        except ValueError:
            continue
    return sorted(rows)


def swap_terms(info, spec=None):
    """Broker swap points into per-night and annualised percentages of notional."""
    spec = spec or CarrySpec()
    point = float(info["point"])
    price = float(info.get("bid") or info.get("ask") or 0.0)
    if price <= 0:
        return {"available": False, "reason": "no price to express swap against"}

    per_point = point / price * 100.0
    long_points = float(info["swap_long"])
    short_points = float(info["swap_short"])
    return {
        "available": True,
        "point": point,
        "price": price,
        "swap_mode": info.get("swap_mode"),
        "rollover_3days": info.get("swap_rollover3days"),
        "long": {
            "points": long_points,
            "pct_per_night": round(long_points * per_point, 6),
            "pct_per_year": round(long_points * per_point * spec.nights_per_year, 3),
        },
        "short": {
            "points": short_points,
            "pct_per_night": round(short_points * per_point, 6),
            "pct_per_year": round(short_points * per_point * spec.nights_per_year, 3),
        },
        "point_is_not_a_pip": point != 1e-4,
    }


def expected_long_carry(base_rate, quote_rate):
    """UIP: long the base currency earns base minus quote."""
    if base_rate is None or quote_rate is None:
        return None
    return round(base_rate - quote_rate, 3)


def deviation(actual_pct, expected_pct):
    if actual_pct is None or expected_pct is None:
        return None
    return round((actual_pct - expected_pct) * 100.0, 1)


def verdict(swap, expected, spec=None):
    """Match / markup / asymmetry — the three ways a broker's swap can differ."""
    spec = spec or CarrySpec()
    if not swap.get("available") or expected is None:
        return {
            "label": UNAVAILABLE,
            "reason": "swap ya rate differential maujood nahi",
        }

    long_dev = deviation(swap["long"]["pct_per_year"], expected)
    short_dev = deviation(swap["short"]["pct_per_year"], -expected)
    magnitude = max(abs(swap["long"]["pct_per_year"]), abs(swap["short"]["pct_per_year"]), 1e-9)
    asymmetry = abs(abs(swap["long"]["pct_per_year"]) - abs(swap["short"]["pct_per_year"])) / magnitude

    if abs(long_dev) <= spec.markup_floor_bp and abs(short_dev) <= spec.markup_floor_bp:
        label = MATCHES
        why = "dono taraf ka swap rate differential ke qareeb hai"
    elif asymmetry >= spec.asymmetry_floor:
        label = ASYMMETRIC
        why = "swap do taraf barabar nahi — ek side par carry poora nahi milta"
    else:
        label = MARKUP
        why = "swap rate differential se mehnga hai — broker markup"

    return {
        "label": label,
        "why": why,
        "long_deviation_bp": long_dev,
        "short_deviation_bp": short_dev,
        "asymmetry": round(asymmetry, 3),
    }


def carry_state(pair, info, base_rate, quote_rate, as_of, kind=KIND_FX, spec=None):
    spec = spec or CarrySpec()
    swap = swap_terms(info, spec)
    if not swap.get("available"):
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": swap["reason"],
        }

    expected = expected_long_carry(base_rate, quote_rate) if kind == KIND_FX else None
    if kind == KIND_FX:
        result = verdict(swap, expected, spec)
    else:
        result = {
            "label": NO_BENCHMARK,
            "why": "metal carry storage aur lease ka function hai — sirf rate differential nahi",
        }

    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "available": True,
        "kind": kind,
        "swap": swap,
        "rates": {
            "base": base_rate,
            "quote": quote_rate,
            "expected_long_carry_pct": expected,
            "note": "policy/money-market rates, interbank forward points nahi",
        },
        "deviation": {
            key: result[key] for key in result if key.endswith("_bp") or key == "asymmetry"
        },
        "verdict": {key: result[key] for key in result if key in ("label", "why", "reason")},
        "forward_points": {
            "available": False,
            "reason": "interbank forward points ka koi approved source nahi",
            "implied_differential": "broker swap rate differential ka proxy hai, forward implied nahi",
        },
        "uip": {
            "warning": "positive carry ka matlab appreciation nahi — UIP empirically fail karta hai",
            "measured": False,
            "why_not": "UIP test ke liye forward points aur realised depreciation ka long panel chahiye",
        },
        "spec": spec.to_dict(),
        "limits": {
            "broker_not_interbank": "yeh ek retail broker ka swap hai; interbank forward points nahi",
            "triple_swap": "Wednesday par triple swap lagta hai (rollover 3 days)",
            "point_size": "point point hai, pip nahi — EURUSDm 5-digit (0.00001), gold 3-digit (0.001)",
            "markup": "deviation mein broker markup aur CIP deviation alag nahi kiye ja sakte",
        },
    }
