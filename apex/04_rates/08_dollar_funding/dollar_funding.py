"""Dollar cycle aur funding spread — har pair ke background ka number.

Contract: apex/04_rates/08_dollar_funding/CONTEXT.md

Do cheezein yahan naap kar alag rakhi jati hain, kyunke dono ko mila dena aam ghalti hai:

    dollar cycle   broad dollar ka level aur momentum
    funding        market rate (SOFR) ka policy rate (EFFR) se faasla

Spread positive hona khud mein "stress" nahi hai — jab repo market mein collateral ki
kami hoti hai tab market rate policy rate se ooper jata hai. Isliye verdict spread ke
**apne** history ke quantiles par hai, absolute bps par nahi.

Aur ek cheez jo yeh component jaan bujh kar nahi karta: cross-currency basis ke bagair
"global dollar shortage" ka dawa nahi karta. Basis hi woh number hai jo non-US bank ki
dollar funding cost dikhata hai, aur woh capture nahi hua.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

CALM = "calm"
TIGHT = "tight"
STRESSED = "stressed"

WEAK = "weak"
NEUTRAL = "neutral"
STRONG = "strong"

BENIGN = "benign"
DOLLAR_SQUEEZE = "dollar_squeeze"
FUNDING_ONLY = "funding_only"
DOLLAR_ONLY = "dollar_only"
MIXED = "mixed"


@dataclass(frozen=True)
class FundingSpec:
    change_window: int = 3
    episode_quantile: float = 0.90
    tight_quantile: float = 0.66
    strong_quantile: float = 0.66

    def to_dict(self):
        return {
            "change_window": self.change_window,
            "episode_quantile": self.episode_quantile,
            "tight_quantile": self.tight_quantile,
            "strong_quantile": self.strong_quantile,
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


def spread_series(market_rows, policy_rows):
    """SOFR - EFFR in basis points, on months both series share."""
    policy = dict(policy_rows)
    out = []
    for month, value in market_rows:
        if month in policy:
            out.append((month, round((value - policy[month]) * 100.0, 2)))
    return out


def change(values, window):
    if len(values) <= window:
        return None
    return round(values[-1] - values[-1 - window], 2)


def funding_regime(spread, history, spec=None):
    spec = spec or FundingSpec()
    if spread is None or not history:
        return None
    if spread >= quantile(history, spec.episode_quantile):
        return STRESSED
    if spread >= quantile(history, spec.tight_quantile):
        return TIGHT
    return CALM


def episodes(spread, history, spec=None):
    """Mahine jahan spread apni history ke top quantile par tha, runs mein gine."""
    spec = spec or FundingSpec()
    threshold = quantile(history, spec.episode_quantile)
    if threshold is None:
        return []
    runs = []
    for month, value in spread:
        if value < threshold:
            continue
        if runs and _next_month(runs[-1][-1]) == month:
            runs[-1].append(month)
        else:
            runs.append([month])
    return runs


def _next_month(month):
    year, number = month.split("-")
    year, number = int(year), int(number) + 1
    if number > 12:
        year, number = year + 1, 1
    return f"{year:04d}-{number:02d}"


def dollar_regime(level, history, spec=None):
    spec = spec or FundingSpec()
    if level is None or not history:
        return None
    if level >= quantile(history, spec.strong_quantile):
        return STRONG
    if level <= quantile(history, 1 - spec.strong_quantile):
        return WEAK
    return NEUTRAL


def cycle(dollar_label, funding_label):
    """Do dimensions ko ek verdict mein jorna — bina ek doosre ki jagah liye."""
    if dollar_label is None or funding_label is None:
        return {"label": None, "reason": "dono dimensions chahiye"}
    tight = funding_label in (TIGHT, STRESSED)
    strong = dollar_label == STRONG
    if strong and tight:
        label = DOLLAR_SQUEEZE
        why = "broad dollar strong aur funding tight — squeeze setup"
    elif tight:
        label = FUNDING_ONLY
        why = "funding tight hai magar dollar strong nahi"
    elif strong:
        label = DOLLAR_ONLY
        why = "dollar strong hai magar funding calm"
    elif dollar_label == WEAK and funding_label == CALM:
        label = BENIGN
        why = "dollar weak aur funding calm"
    else:
        label = MIXED
        why = "dollar aur funding dono neutral — koi cycle signal nahi"
    return {"label": label, "why": why, "dollar": dollar_label, "funding": funding_label}


def funding_state(as_of, sofr_rows, policy_rows, dollar_rows, spec=None):
    spec = spec or FundingSpec()
    if not sofr_rows or not policy_rows:
        return {
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "SOFR ya policy rate capture nahi hui",
        }

    spread = spread_series(sofr_rows, policy_rows)
    if not spread:
        return {
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "SOFR aur policy rate ke mahine overlap nahi karte",
        }

    history = [value for _, value in spread]
    current_spread = history[-1]
    funding_label = funding_regime(current_spread, history, spec)
    runs = episodes(spread, history, spec)

    dollar_history = [value for _, value in dollar_rows] if dollar_rows else []
    dollar_level = dollar_history[-1] if dollar_history else None
    dollar_label = dollar_regime(dollar_level, dollar_history, spec)
    dollar_momentum = change(dollar_history, spec.change_window)

    policy_values = [value for _, value in policy_rows]

    return {
        "as_of": str(as_of)[:10],
        "available": True,
        "policy_rate": {
            "value": policy_values[-1],
            "period": policy_rows[-1][0],
            "change_bp": round((change(policy_values, spec.change_window) or 0.0) * 100.0, 1),
        },
        "market_rate": {
            "value": sofr_rows[-1][1],
            "period": sofr_rows[-1][0],
        },
        "spread": {
            "value_bp": current_spread,
            "period": spread[-1][0],
            "percentile": round(sum(1 for value in history if value <= current_spread) / len(history), 3),
            "history_months": len(history),
            "regime": funding_label,
            "mean_bp": round(statistics.fmean(history), 2),
        },
        "episodes": {
            "count": len(runs),
            "threshold_bp": round(quantile(history, spec.episode_quantile), 2),
            "months": [run[-1] for run in runs][-5:],
            "note": "top-decile spread ke runs, monthly end-of-period par",
        },
        "dollar": {
            "level": dollar_level,
            "period": dollar_rows[-1][0] if dollar_rows else None,
            "change_3m_pct": dollar_momentum,
            "regime": dollar_label,
        },
        "cycle": cycle(dollar_label, funding_label),
        "spec": spec.to_dict(),
        "limits": {
            "basis": "cross-currency basis capture nahi hui — is liye 'global dollar shortage' ka dawa nahi",
            "reserves": "bank reserves (WRESBAL) aur reverse repo capture nahi hue",
            "resolution": "monthly end-of-period — Sep-2019 jaisa intraday repo spike isme nahi dikhega",
            "policy_rate": "EFFR (FEDFUNDS), IORB nahi",
        },
    }
