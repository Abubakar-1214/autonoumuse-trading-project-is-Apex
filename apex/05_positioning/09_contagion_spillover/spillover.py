"""Contagion aur spillover: ek asset ka shock doosre tak kitna pohanchta hai.

Contract: apex/05_positioning/09_contagion_spillover/CONTEXT.md

Simple correlation yeh sawal jawab nahi karta, kyunke woh **shocks** ka naap nahi hai —
woh saare mahino ka average hai, jismein aaram ke mahine bhi shamil hain. Is liye har link
par teen numbers hote hain:

    normal_beta   saare mahino par transmission
    shock_beta    sirf un mahino par jab source apni history ke top decile par tha
    amplification shock_beta / normal_beta — kya stress mein link mazboot hota hai

Aur do guards, jo is component ke research control hain:

    half-sample   dono halves mein shock beta ka same sign (warna woh ek crisis ka nateeja)
    overlap       kuch links mechanical hain (DXY aur EURUSD ek hi cheez ke do rukh),
                  unhein `definitional_overlap` mark kiya jata hai, discovery nahi

Spillover forecast ka dawa nahi hota: yeh ek naapa hua transmission table hai, ek network
graph jise kisi bhi crisis par blindly lagana galat hoga.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

TRANSMITS = "transmits"
AMPLIFIES = "amplifies"
DAMPENS = "dampens"
NO_LINK = "no_link"
UNSTABLE_SAMPLE = "unstable_sample"

DEFINITIONAL_OVERLAP = {
    ("DXY", "EURUSD"),
    ("EURUSD", "DXY"),
}

# Dollar index aur USD-denominated assets: dollar move inke USD price ko banawat se
# hilata hai, is liye yeh link discovery nahi, numeraire ka asar hai.
NUMERAIRE_SHARED = {"GOLD", "SPX", "UST10Y", "VIX"}


@dataclass(frozen=True)
class SpilloverSpec:
    shock_quantile: float = 0.85
    min_shock_months: int = 6
    min_months: int = 36
    amplify_floor: float = 1.25

    def to_dict(self):
        return {
            "shock_quantile": self.shock_quantile,
            "min_shock_months": self.min_shock_months,
            "min_months": self.min_months,
            "amplify_floor": self.amplify_floor,
        }


def quantile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def pct_returns(rows):
    out = {}
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous:
            out[rows[index][0]] = (rows[index][1] / previous - 1.0) * 100.0
    return out


def align(series):
    """Sirf woh mahine jahan sab series maujood hain."""
    maps = {name: pct_returns(rows) for name, rows in series.items() if len(rows) > 2}
    common = None
    for mapping in maps.values():
        months = set(mapping)
        common = months if common is None else (common & months)
    months = sorted(common or set())
    return months, {name: [mapping[month] for month in months] for name, mapping in maps.items()}


def beta(target, source):
    if len(target) < 3 or len(target) != len(source):
        return None
    mean_t, mean_s = statistics.fmean(target), statistics.fmean(source)
    ds = [value - mean_s for value in source]
    variance = sum(value * value for value in ds)
    if variance == 0:
        return None
    return sum((t - mean_t) * (s - mean_s) for t, s in zip(target, source)) / variance


def shock_months(source_values, months, spec):
    magnitudes = [abs(value) for value in source_values]
    threshold = quantile(magnitudes, spec.shock_quantile)
    return [month for month, value in zip(months, source_values) if abs(value) >= threshold]


def link(source_name, target_name, months, source_values, target_values, spec):
    """Ek directed link: normal beta, shock beta, amplification aur stability."""
    shocks = set(shock_months(source_values, months, spec))
    shock_pairs = [(s, t) for month, s, t in zip(months, source_values, target_values) if month in shocks]
    if len(shock_pairs) < spec.min_shock_months:
        return {
            "source": source_name,
            "target": target_name,
            "available": False,
            "reason": f"only {len(shock_pairs)} shock months",
        }

    calm_pairs = [
        (s, t) for month, s, t in zip(months, source_values, target_values) if month not in shocks
    ]
    all_months = beta(target_values, source_values)
    calm = beta([t for _, t in calm_pairs], [s for s, _ in calm_pairs]) if calm_pairs else None
    shock = beta([t for _, t in shock_pairs], [s for s, _ in shock_pairs])
    amplification = round(shock / calm, 2) if calm not in (None, 0) and shock is not None else None

    midpoint = len(months) // 2
    first = {month: (s, t) for month, s, t in zip(months, source_values, target_values) if month in shocks and months.index(month) < midpoint}
    second = {month: (s, t) for month, s, t in zip(months, source_values, target_values) if month in shocks and months.index(month) >= midpoint}
    halves = []
    for half in (first, second):
        halves.append(beta([t for _, t in half.values()], [s for s, _ in half.values()]) if len(half) >= 3 else None)
    same_sign = all(value is not None for value in halves) and (halves[0] > 0) == (halves[1] > 0)

    if shock is None:
        label = NO_LINK
    elif any(value is None for value in halves) or not same_sign:
        label = UNSTABLE_SAMPLE
    elif amplification is not None and amplification >= spec.amplify_floor:
        label = AMPLIFIES
    elif amplification is not None and amplification <= 1 / spec.amplify_floor:
        label = DAMPENS
    elif abs(shock) >= 0.3:
        label = TRANSMITS
    else:
        label = NO_LINK

    return {
        "source": source_name,
        "target": target_name,
        "available": True,
        "calm_beta": round(calm, 3) if calm is not None else None,
        "all_months_beta": round(all_months, 3) if all_months is not None else None,
        "shock_beta": round(shock, 3) if shock is not None else None,
        "amplification": amplification,
        "shock_months": len(shock_pairs),
        "first_half_beta": round(halves[0], 3) if halves[0] is not None else None,
        "second_half_beta": round(halves[1], 3) if halves[1] is not None else None,
        "same_sign": same_sign,
        "definitional_overlap": (source_name, target_name) in DEFINITIONAL_OVERLAP,
        "numeraire_shared": source_name == "DXY" and target_name in NUMERAIRE_SHARED,
        "label": label,
    }


def spillover_state(as_of, series, spec=None):
    spec = spec or SpilloverSpec()
    months, aligned = align(series)
    if len(months) < spec.min_months:
        return {
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(months)} common months; {spec.min_months} needed",
        }

    names = sorted(aligned)
    links = []
    for source in names:
        for target in names:
            if source == target:
                continue
            links.append(link(source, target, months, aligned[source], aligned[target], spec))

    usable = [row for row in links if row.get("available")]
    transmitters = {}
    for row in usable:
        if row["label"] in (TRANSMITS, AMPLIFIES):
            transmitters[row["source"]] = round(
                transmitters.get(row["source"], 0.0) + abs(row["shock_beta"]), 2
            )

    return {
        "as_of": str(as_of)[:10],
        "available": True,
        "observations": len(months),
        "period": [months[0], months[-1]],
        "nodes": names,
        "links": usable,
        "strong_links": [
            {
                "source": row["source"],
                "target": row["target"],
                "shock_beta": row["shock_beta"],
                "amplification": row["amplification"],
                "label": row["label"],
            }
            for row in usable
            if row["label"] in (TRANSMITS, AMPLIFIES)
        ],
        "transmitters": sorted(transmitters.items(), key=lambda item: item[1], reverse=True),
        "spec": spec.to_dict(),
        "limits": {
            "monthly": f"{len(months)} monthly observations — daily contagion path nahi dikhta",
            "shock_definition": f"shock = source ka top {(1 - spec.shock_quantile) * 100:.0f}% mahina, dollar terms mein",
            "overlap": "DXY/EURUSD jaisa link mechanical hai — `definitional_overlap` flag ke saath",
            "not_a_forecast": "yeh naapa hua transmission table hai; static network ko naye crisis par lagana galat hoga",
            "numeraire": "DXY se USD-denominated assets tak ka link numeraire ka asar hai (numeraire_shared), discovery nahi",
            "no_equity_daily": "equity/credit series monthly hain, is liye path-level spillover nahi",
        },
    }
