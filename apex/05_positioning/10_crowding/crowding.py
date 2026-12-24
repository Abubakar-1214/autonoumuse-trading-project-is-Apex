"""Crowding: position kitni bhari hui hai, aur kya uska matlab reversal hai.

Contract: apex/05_positioning/10_crowding/CONTEXT.md

Research control ek line mein: **crowded trade ka matlab immediate reversal nahi hota.**
Crowding ek *vulnerability* hai — jab trigger aata hai to move bara hota hai — magar woh
trigger nahi hai. Is liye record do cheezein alag rakhta hai:

    vulnerability   position + vol + trap kitna bhara hua hai (naapa hua)
    timing          null, aur wajah: crowding se timing nahi nikalti

Score teen hisson se banta hai, aur teeno record mein alag dikhte hain:

    positioning    percentile ka 0.5 se faasla (kitna extreme)
    volatility     realized vol ka apni history mein percentile (kitna chidchida)
    trap           position kis side hai aur price us side ke khilaf gaya (kitne phanse)

Squeeze direction scenario ke tor par aata hai, signal ke tor par nahi.
"""

from __future__ import annotations

from dataclasses import dataclass

from volatility import VolSpec, vol_state

LIGHT = "light"
BUILDING = "building"
CROWDED = "crowded"
EXTREME = "extreme"

LONG = "long"
SHORT = "short"


@dataclass(frozen=True)
class CrowdingSpec:
    momentum_weeks: int = 13
    weight_positioning: float = 0.5
    weight_volatility: float = 0.3
    weight_trap: float = 0.2
    building_at: float = 0.4
    crowded_at: float = 0.65
    extreme_at: float = 0.85

    def to_dict(self):
        return {
            "momentum_weeks": self.momentum_weeks,
            "weights": {
                "positioning": self.weight_positioning,
                "volatility": self.weight_volatility,
                "trap": self.weight_trap,
            },
            "thresholds": {
                "building": self.building_at,
                "crowded": self.crowded_at,
                "extreme": self.extreme_at,
            },
        }


def weekly_closes(bars):
    """Daily bars se ISO-week ke aakhri close."""
    from datetime import date

    weekly = {}
    for bar in bars:
        day = str(bar.get("time", ""))[:10]
        close = bar.get("close")
        if not day or not close:
            continue
        try:
            year, week, _ = date.fromisoformat(day).isocalendar()
        except ValueError:
            continue
        weekly[(year, week)] = float(close)
    return [value for _, value in sorted(weekly.items())]


def price_change_pct(bars, weeks):
    closes = weekly_closes(bars)
    if len(closes) <= weeks:
        return None
    return round((closes[-1] / closes[-1 - weeks] - 1.0) * 100.0, 2)


def extremity(percentile_value):
    """0 par bisector, 1 par extreme — 0.5 se faasla do guna."""
    if percentile_value is None:
        return None
    return round(min(1.0, abs(percentile_value - 0.5) * 2.0), 3)


def lead_driver(positioning):
    """Sab se extreme reliable category — crowding usi se aati hai."""
    candidates = [
        row
        for row in positioning.get("categories", [])
        if row.get("reliable") and row.get("percentile") is not None
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda row: abs(row["percentile"] - 0.5))


def trap_score(driver, price_change):
    """Position jis side hai, price usi side gaya ya khilaf — 1 = bilkul phansa."""
    if driver is None or price_change is None:
        return None
    positioned_long = driver["net_side"] == LONG
    if price_change == 0:
        return 0.5
    price_up = price_change > 0
    return 1.0 if positioned_long != price_up else 0.0


def label_for(score, spec=None):
    spec = spec or CrowdingSpec()
    if score is None:
        return None
    if score >= spec.extreme_at:
        return EXTREME
    if score >= spec.crowded_at:
        return CROWDED
    if score >= spec.building_at:
        return BUILDING
    return LIGHT


def crowding_state(pair, positioning, bars, as_of, spec=None, vol_spec=None):
    spec = spec or CrowdingSpec()
    vol_spec = vol_spec or VolSpec()
    driver = lead_driver(positioning)
    if driver is None:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "positioning record mein koi reliable category nahi",
        }

    price_change = price_change_pct(bars, spec.momentum_weeks)
    volatility = vol_state(pair, bars, as_of, spec=vol_spec)
    vol_percentile = (
        volatility["realized"]["history_percentile"] if volatility.get("available") else None
    )

    parts = {
        "positioning": extremity(driver["percentile"]),
        "volatility": vol_percentile,
        "trap": trap_score(driver, price_change),
    }
    weights = {
        "positioning": spec.weight_positioning,
        "volatility": spec.weight_volatility,
        "trap": spec.weight_trap,
    }

    available_parts = {name: value for name, value in parts.items() if value is not None}
    if not available_parts:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "na positioning na volatility kaafi hai",
        }

    total_weight = sum(weights[name] for name in available_parts)
    score = round(
        sum(value * weights[name] for name, value in available_parts.items()) / total_weight, 3
    )

    crowded_side = driver["net_side"]
    squeeze_side = SHORT if crowded_side == LONG else LONG

    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "available": True,
        "score": score,
        "label": label_for(score, spec),
        "positioning": {
            "contract": positioning.get("contract"),
            "driver_category": driver["category"],
            "percentile": driver["percentile"],
            "net": driver["net"],
            "net_side": crowded_side,
            "change_4w": driver["change_weeks"],
            "crowded_categories": positioning.get("crowded_categories", []),
            "report_date": positioning.get("report_date"),
            "lag_days": positioning.get("lag_days"),
        },
        "price": {
            "change_pct": price_change,
            "window_weeks": spec.momentum_weeks,
            "trapped": parts["trap"] == 1.0,
        },
        "volatility": {
            "history_percentile": vol_percentile,
            "regime": volatility.get("regime"),
            "short": volatility.get("realized", {}).get("short"),
            "jump_share": (volatility.get("jumps") or {}).get("share_of_variance"),
        },
        "vulnerability": {
            "score": score,
            "label": label_for(score, spec),
            "parts": parts,
            "detail": "position + vol + trap; crowding ka matlab yahan vulnerability hai, signal nahi",
        },
        "timing": {
            "value": None,
            "reason": "crowding se timing nahi nikalti — woh trigger ki taraf se aati hai",
        },
        "scenarios": {
            "squeeze_side": squeeze_side,
            "squeeze": f"position {crowded_side} hai; {squeeze_side} taraf squeeze ka rukh hoga",
            "continuation": f"{crowded_side} taraf trend jari — magar exit ki bheer mein spread phailta hai",
            "note": "scenario hai, prediction nahi; dono ke darmiyan choice trigger decide karega",
        },
        "spec": spec.to_dict(),
        "limits": {
            "lag": f"COT report {positioning.get('lag_days')} din purani hai",
            "coverage": "futures positioning; spot FX crowding isme nahi",
            "no_options": "options skew capture nahi hua, is liye score skew ke bagair bana hai",
            "durable": "score 0-1 hai; 0.7 ka matlab reversal nahi, sirf bhara hua",
        },
    }
