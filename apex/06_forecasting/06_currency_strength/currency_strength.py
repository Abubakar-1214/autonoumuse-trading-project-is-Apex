"""Relative currency strength: cross-section se strength vector, double-counting guard ke saath.

Contract: apex/06_forecasting/06_currency_strength/CONTEXT.md

Har pair ek equation deta hai, jismein dono sides alag hote hain:

    r(base vs quote) = s_base - s_quote

Jahan `s` us window ki currency strength hai (pair ke log return ke pct units mein). Kyunki
har equation sirf farq batati hai, level ka koi matlab nahi — gauge yeh hai ke har connected
component mein strengths ka sum zero ho (center).

Do ghaltiyan jo yeh module jaan bujh kar rokta hai:

    double counting   ek hi exposure do dafa (EURUSD + USDEUR; ya ek cycle jo doosre pairs se
                      banta ho) — guard duplicate aur cycle-closing pairs ko naam se nikalta
                      hai, aur per-currency exposure weights publish karta hai taake koi
                      currency doosri se zyada weight par gini na jaye
    coverage           jitne pairs maujood nahi, unki list saaf likhi jati hai; do currencies
                      ko "cross-section" nahi kehte — `coverage.cross_section` false rehta hai
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

# Market convention order: EUR > GBP > AUD > NZD > USD > CAD > CHF > SEK/NOK > JPY
MARKET_ORDER = ("EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "SEK", "NOK", "JPY")
CURRENCIES = tuple(sorted(MARKET_ORDER))

DEFAULT_HORIZONS = {"1w": 5, "1m": 21, "3m": 63}


def _universe_pairs():
    out = []
    for index, base in enumerate(MARKET_ORDER):
        for quote in MARKET_ORDER[index + 1:]:
            out.append(base + quote)
    return tuple(out)


UNIVERSE_PAIRS = _universe_pairs()


@dataclass(frozen=True)
class StrengthSpec:
    horizons: dict = field(default_factory=lambda: dict(DEFAULT_HORIZONS))
    stability_lookback: int = 252
    vol_window: int = 21
    min_bars: int = 64
    min_rankable_currencies: int = 3

    def to_dict(self):
        return {
            "horizons": dict(self.horizons),
            "stability_lookback": self.stability_lookback,
            "vol_window": self.vol_window,
            "min_bars": self.min_bars,
            "min_rankable_currencies": self.min_rankable_currencies,
        }


def parse_pair(name):
    """'EURUSD' -> ('EUR', 'USD'); malformed ya unknown currency par ValueError."""
    text = str(name).strip().upper()
    if len(text) != 6:
        raise ValueError(f"pair name {name!r} 6 letters ka nahi hai")
    base, quote = text[:3], text[3:]
    if base not in CURRENCIES or quote not in CURRENCIES:
        raise ValueError(f"pair {name!r} mein unknown currency")
    if base == quote:
        raise ValueError(f"pair {name!r} mein base aur quote ek hi hai")
    return base, quote


def canonical_pair(left, right):
    """Market convention order — do naam ek hi exposure ko detect karne ke liye."""
    if MARKET_ORDER.index(left) < MARKET_ORDER.index(right):
        return left + right
    return right + left


def pair_series(bars, as_of=None):
    """Bars -> [(date, close)] sorted, sirf as_of tak (future bars chhod diye jate hain)."""
    cutoff = str(as_of)[:10] if as_of else None
    by_day = {}
    for bar in bars:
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
        if close > 0:
            by_day[day] = close
    return [(day, by_day[day]) for day in sorted(by_day)]


def aligned_closes(series):
    """{pair: [(date, close)]} -> (common dates, {pair: [close per date]})."""
    maps = {name: {day: close for day, close in rows} for name, rows in series.items()}
    if not maps:
        return [], {}
    common = None
    for values in maps.values():
        days = set(values)
        common = days if common is None else common & days
    dates = sorted(common or [])
    return dates, {name: [values[day] for day in dates] for name, values in maps.items()}


def exposure_weights(pairs):
    """Per-currency exposure decomposition: har currency ka total weight theek 1 hota hai."""
    counts = {}
    for name in pairs:
        base, quote = parse_pair(name)
        counts.setdefault(base, []).append(name)
        counts.setdefault(quote, []).append(name)
    out = {}
    for currency, names in sorted(counts.items()):
        share = 1.0 / len(names)
        out[currency] = {
            "degree": len(names),
            "pairs": sorted(names),
            "share_per_pair": round(share, 4),
            "total_weight": round(share * len(names), 6),
        }
    return out


def guard(pairs):
    """Exposure guard: duplicate pairs, cycle-closing pairs, components, per-currency weights."""
    seen = {}
    duplicates = []
    kept = []
    for name in sorted({str(p).strip().upper() for p in pairs}):
        base, quote = parse_pair(name)
        key = canonical_pair(base, quote)
        if key in seen:
            duplicates.append(
                {
                    "kept": seen[key],
                    "dropped": name,
                    "reason": "same exposure (reversed ya repeated pair) — ek hi equation do dafa",
                }
            )
            continue
        seen[key] = name
        kept.append(name)

    parent = {}

    def find(node):
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    independent, redundant = [], []
    for name in kept:
        base, quote = parse_pair(name)
        root_base, root_quote = find(base), find(quote)
        if root_base == root_quote:
            redundant.append(name)
        else:
            parent[root_base] = root_quote
            independent.append(name)

    groups = {}
    for currency in parent:
        groups.setdefault(find(currency), []).append(currency)
    components = sorted(sorted(values) for values in groups.values())

    return {
        "pairs": kept,
        "duplicates": duplicates,
        "independent_pairs": independent,
        "redundant_pairs": redundant,
        "independent_rank": len(independent),
        "components": components,
        "exposure": exposure_weights(kept),
        "note": (
            "har currency ka total exposure weight 1 hai (degree se divide); cycle-closing pair "
            "redundant hai aur uski disagreement `residual_pct` mein dikhti hai"
        ),
    }


def _solve_linear(matrix, vector):
    """Small dense system, partial pivoting — None agar singular."""
    size = len(vector)
    rows = [list(row) + [vector[index]] for index, row in enumerate(matrix)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(rows[row][col]))
        if abs(rows[pivot][col]) < 1e-12:
            return None
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for row in range(size):
            if row == col:
                continue
            factor = rows[row][col] / rows[col][col]
            if factor:
                for k in range(col, size + 1):
                    rows[row][k] -= factor * rows[col][k]
    return [rows[index][size] / rows[index][index] for index in range(size)]


def _solve_component(currencies, pairs, returns):
    """s = argmin ||B s - r||^2 with sum(s) = 0. Returns ({currency: pct}, residual pct)."""
    size = len(currencies)
    position = {currency: index for index, currency in enumerate(currencies)}
    rows = []
    values = []
    for name in pairs:
        base, quote = parse_pair(name)
        row = [0.0] * size
        row[position[base]] = 1.0
        row[position[quote]] = -1.0
        rows.append(row)
        values.append(float(returns[name]))

    normal = [[0.0] * size for _ in range(size)]
    rhs = [0.0] * size
    for row, value in zip(rows, values):
        for i in range(size):
            if row[i]:
                rhs[i] += row[i] * value
                for j in range(size):
                    if row[j]:
                        normal[i][j] += row[i] * row[j]
    for i in range(size):
        for j in range(size):
            normal[i][j] += 1.0

    solution = _solve_linear(normal, rhs)
    if solution is None:
        return None, None
    strength = {currency: solution[index] for currency, index in position.items()}
    residual = 0.0
    for name, value in zip(pairs, values):
        base, quote = parse_pair(name)
        residual = max(residual, abs(strength[base] - strength[quote] - value))
    return strength, residual


def solve_strength(pairs, returns):
    """{pair: return_pct} -> strengths (sum-zero gauge per component), residual, components."""
    info = guard(pairs)
    strength = {}
    residual = 0.0
    for currencies in info["components"]:
        members = set(currencies)
        component_pairs = [
            name for name in info["pairs"] if parse_pair(name)[0] in members
        ]
        solved, res = _solve_component(sorted(members), component_pairs, returns)
        if solved is None:
            continue
        strength.update(solved)
        residual = max(residual, res)
    return {
        "strength": strength,
        "residual_pct": residual,
        "components": info["components"],
    }


def ranking_from(strength):
    """Strongest pehle; tie alphabetical — deterministic."""
    return [
        currency
        for currency, _ in sorted(strength.items(), key=lambda item: (-round(item[1], 6), item[0]))
    ]


def pair_returns(closes, index, days):
    """{pair: log return %} over `days` bars — sirf index tak ke data se."""
    out = {}
    for name, series in closes.items():
        if index < days or len(series) <= index:
            return None
        start = series[index - days]
        end = series[index]
        if start <= 0 or end <= 0:
            return None
        out[name] = math.log(end / start) * 100.0
    return out


def realized_vol(series, index, window=21):
    """Annualised realized vol (%), us window par — index ke baad ka data nahi."""
    if index < window:
        return None
    values = [
        math.log(series[position] / series[position - 1])
        for position in range(index - window + 1, index + 1)
        if series[position] > 0 and series[position - 1] > 0
    ]
    if len(values) < 3:
        return None
    return statistics.stdev(values) * math.sqrt(252) * 100.0


def ranking_stability(closes, days, lookback, current_ranking):
    """Last `lookback` bars par ranking kitni der ek jaisi rahi (online, index tak)."""
    pairs = sorted(closes)
    end = len(closes[pairs[0]]) - 1
    start = max(days, end - lookback + 1)
    orderings = []
    for index in range(start, end + 1):
        returns = pair_returns(closes, index, days)
        if returns is None:
            continue
        solved = solve_strength(pairs, returns)
        if solved["strength"]:
            orderings.append(ranking_from(solved["strength"]))
    if len(orderings) < 2:
        return {
            "available": False,
            "reason": f"stability ke liye 2 bars chahiye; {len(orderings)} hain",
        }
    same = sum(1 for ordering in orderings if ordering == current_ranking) / len(orderings)
    flips = sum(1 for index in range(1, len(orderings)) if orderings[index] != orderings[index - 1])
    return {
        "available": True,
        "window": len(orderings),
        "same_order_share": round(same, 3),
        "flips": flips,
        "note": "ranking kitni der ek jaisi rahi — jo flip karta rehta hai woh stability nahi",
    }


def risk_context(record, as_of):
    if not record:
        return {"available": False, "reason": "risk state nahi diya gaya"}
    if not record.get("available"):
        return {"available": False, "reason": record.get("reason", "risk state unavailable")}
    if str(record.get("as_of", ""))[:10] > as_of:
        return {"available": False, "reason": "risk state as_of ke baad ka hai"}
    return {
        "available": True,
        "as_of": record.get("as_of"),
        "appetite": (record.get("appetite") or {}).get("label"),
        "agreement": (record.get("appetite") or {}).get("agreement"),
        "haven": (record.get("haven") or {}).get("label"),
        "note": "risk context hai, strength signal nahi — strength vector ka hissa nahi",
    }


def _coverage(pairs, currencies):
    missing = [name for name in UNIVERSE_PAIRS if name not in pairs]
    present = sorted(set(currencies))
    return {
        "pairs_available": list(pairs),
        "pairs_missing": missing,
        "pairs_missing_count": len(missing),
        "currencies_present": present,
        "currencies_missing": sorted(set(MARKET_ORDER) - set(present)),
        "universe_pairs": len(UNIVERSE_PAIRS),
        "rankable_currencies": len(present),
    }


def _unavailable(as_of_text, reason):
    return {
        "as_of": as_of_text,
        "available": False,
        "reason": reason,
        "currencies": [],
        "horizons": {},
        "coverage": {
            "pairs_available": [],
            "pairs_missing": list(UNIVERSE_PAIRS),
            "pairs_missing_count": len(UNIVERSE_PAIRS),
            "currencies_present": [],
            "currencies_missing": sorted(MARKET_ORDER),
            "universe_pairs": len(UNIVERSE_PAIRS),
            "rankable_currencies": 0,
            "cross_section": False,
            "ranking_informative": False,
            "note": f"strength vector nahi bana: {reason}",
        },
        "guard": {
            "exposure": {},
            "duplicates": [],
            "independent_pairs": [],
            "redundant_pairs": [],
            "independent_rank": 0,
            "components": [],
            "note": "koi pair nahi — guard lagane ki zaroorat nahi",
        },
        "limits": {"reason": reason},
    }


def currency_strength_state(pair_bars, as_of, spec=None, excluded=None, risk=None):
    """Report for ek file: as_of tak ke pairs ki relative strength vector."""
    spec = spec or StrengthSpec()
    as_of_text = str(as_of)[:10]

    raw = {}
    for name in sorted(pair_bars):
        rows = pair_series(pair_bars[name], as_of_text)
        if rows:
            raw[str(name).strip().upper()] = rows
    if not raw:
        return _unavailable(as_of_text, "koi pair capture nahi mila")

    info = guard(raw.keys())
    series = {name: raw[name] for name in info["pairs"]}
    dates, closes = aligned_closes(series)
    needed = max(spec.min_bars, max(spec.horizons.values()) + 1)
    if len(dates) < needed:
        return _unavailable(
            as_of_text, f"only {len(dates)} common daily bars; {needed} needed"
        )

    currencies = sorted({currency for name in info["pairs"] for currency in parse_pair(name)})
    informative = len(currencies) >= spec.min_rankable_currencies
    last = len(dates) - 1

    horizons = {}
    for name, days in spec.horizons.items():
        returns = pair_returns(closes, last, days)
        solved = solve_strength(info["pairs"], returns)
        strength = solved["strength"]
        ranking = ranking_from(strength)
        vector = {
            currency: {
                "strength_pct": round(strength[currency], 3),
                "rank": ranking.index(currency) + 1,
            }
            for currency in currencies
        }
        detail = {}
        for pair in info["pairs"]:
            vol = realized_vol(closes[pair], last, spec.vol_window)
            z = (
                returns[pair] / (vol * math.sqrt(days / 252.0))
                if vol and vol > 0
                else None
            )
            detail[pair] = {
                "return_pct": round(returns[pair], 3),
                "vol_ann_pct": round(vol, 2) if vol is not None else None,
                "z": round(z, 2) if z is not None else None,
            }
        horizons[name] = {
            "days": days,
            "vector": vector,
            "ranking": ranking,
            "dispersion_pct": round(max(strength.values()) - min(strength.values()), 3),
            "residual_pct": round(solved["residual_pct"], 4),
            "pairs": detail,
            "stability": ranking_stability(closes, days, spec.stability_lookback, ranking),
        }

    coverage = _coverage(info["pairs"], currencies)
    coverage["cross_section"] = informative
    coverage["ranking_informative"] = informative
    if informative:
        coverage["note"] = (
            f"{len(currencies)} currencies, independent rank {info['independent_rank']} — "
            "ranking relative hai (sum-zero gauge), level ka matlab nahi"
        )
    else:
        coverage["note"] = (
            f"sirf {len(currencies)} currencies — vector ek hi pair ka sign hai (anti-symmetric), "
            "cross-section nahi; ranking ke liye >= "
            f"{spec.min_rankable_currencies} currencies chahiye"
        )

    limits = {
        "relative_only": "har component mein strengths sum-zero hain — absolute level nahi, sirf pairs ke andar farq",
        "no_double_count": "guard per-currency exposure weight 1 rakhta hai aur duplicate/cycle pairs naam se batata hai",
        "rank_kind": (
            "ranking informative hai" if informative
            else "ranking sirf us ek pair ka sign hai; isay cross-section na samjhein"
        ),
        "not_a_forecast": "yeh window ke returns ka decomposition hai, future ka forecast nahi — calibration 09_calibration mein",
        "online": "har horizon aur stability sirf as_of tak ke bars se; future bars drop hote hain",
        "components": "agar pairs alag components banayein to unke strengths ek doosre se compare nahi hote",
        "portfolio_usefulness": (
            {"available": False, "reason": "portfolio usefulness ke liye >= 3 independent currencies chahiye"}
            if not informative
            else {"available": True, "note": "ek currency ka relative strong/weak hona hi cross-sectional input hai"}
        ),
    }

    return {
        "as_of": as_of_text,
        "available": True,
        "data_through": dates[-1],
        "observations": len(dates),
        "period": [dates[0], dates[-1]],
        "currencies": currencies,
        "horizons": horizons,
        "coverage": coverage,
        "guard": {
            "exposure": info["exposure"],
            "duplicates": info["duplicates"],
            "independent_pairs": info["independent_pairs"],
            "redundant_pairs": info["redundant_pairs"],
            "independent_rank": info["independent_rank"],
            "components": info["components"],
            "note": info["note"],
        },
        "excluded": list(excluded or []),
        "context": risk_context(risk, as_of_text),
        "spec": spec.to_dict(),
        "limits": limits,
    }
