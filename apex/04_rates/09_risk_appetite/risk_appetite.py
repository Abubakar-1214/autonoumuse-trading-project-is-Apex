"""Risk appetite and safe-haven behaviour.

Contract: apex/04_rates/09_risk_appetite/CONTEXT.md

Two questions, kept apart on purpose:

    appetite   what regime are we in now (vol, credit, equity momentum)
    haven      when stress actually arrived, which asset held its value

The second one is the trap. Any asset that happened to rise in one crisis gets
called a safe haven forever, and the ranking is then used as a fact. So the ranking
here counts *episodes*, not months: a run of stress months is one episode, and with
fewer than `min_episodes` episodes the ranking is withheld entirely (`ranked: false`)
rather than being published with a confident-looking order.

The defensive score is deliberately simple and auditable:

    score = mean return in stress months - mean return in calm months

A haven has a positive score, a risk asset has a negative one, and the per-episode
hit rate is reported next to the score so a single lucky month cannot carry it.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

CALM = "calm"
NORMAL = "normal"
STRESSED = "stressed"

RISK_ON = "risk_on"
NEUTRAL = "neutral"
RISK_OFF = "risk_off"
MIXED = "mixed"

HAVEN = "haven"
CONDITIONAL = "conditional_haven"
RISK_ASSET = "risk_asset"
UNRANKED = "unranked"


@dataclass(frozen=True)
class RiskSpec:
    stress_quantile: float = 0.85
    calm_quantile: float = 0.50
    min_episodes: int = 3
    hit_rate_floor: float = 0.6
    momentum_window: int = 3

    def to_dict(self):
        return {
            "stress_quantile": self.stress_quantile,
            "calm_quantile": self.calm_quantile,
            "min_episodes": self.min_episodes,
            "hit_rate_floor": self.hit_rate_floor,
            "momentum_window": self.momentum_window,
        }


def parse_fred(document):
    """FRED observation document into [(month, value)], oldest first."""
    if isinstance(document, str):
        import json

        document = json.loads(document)
    rows = []
    for observation in document.get("observations", []):
        day = str(observation.get("date", ""))[:10]
        value = observation.get("value")
        if not day or value in (None, "", "."):
            continue
        try:
            rows.append((day[:7], float(value)))
        except (TypeError, ValueError):
            continue
    return sorted(rows)


def monthly_from_bars(bars):
    """Daily bars into month-end closes, the same shape as the FRED captures."""
    closes = {}
    for bar in bars:
        month = str(bar.get("time", ""))[:7]
        close = bar.get("close")
        if month and close:
            closes[month] = float(close)
    return sorted(closes.items())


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


def levels(rows):
    return [value for _, value in rows]


def returns(rows):
    """Period-over-period percentage change, first row dropped."""
    out = []
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous:
            out.append((rows[index][0], round((rows[index][1] / previous - 1.0) * 100.0, 4)))
    return out


def regime(value, history, spec=None, low_label=CALM, high_label=STRESSED):
    """Rank one reading against its own history. Relative by construction, and says so."""
    spec = spec or RiskSpec()
    if value is None or not history:
        return None
    if value >= quantile(history, spec.stress_quantile):
        return high_label
    if value <= quantile(history, spec.calm_quantile):
        return low_label
    return NORMAL


def appetite(components):
    """Majority vote over components. No majority means `mixed`, not a coin flip."""
    usable = [c["stance"] for c in components if c.get("stance") in (RISK_ON, RISK_OFF, NEUTRAL)]
    if not usable:
        return {"label": MIXED, "agreement": 0, "reason": "no component is usable"}

    counts = {label: usable.count(label) for label in (RISK_OFF, RISK_ON, NEUTRAL)}
    label, count = max(counts.items(), key=lambda item: item[1])
    if count * 2 <= len(usable) and len(usable) > 1:
        return {
            "label": MIXED,
            "agreement": round(count / len(usable), 2),
            "counts": counts,
            "reason": "no majority; components disagree",
        }
    return {
        "label": label,
        "agreement": round(count / len(usable), 2),
        "counts": counts,
    }


def stress_months(vix_rows, spec=None):
    """Months at or above the stress quantile, clustered into episodes."""
    spec = spec or RiskSpec()
    history = levels(vix_rows)
    if len(history) < 10:
        return [], []
    threshold = quantile(history, spec.stress_quantile)
    months = [month for month, value in vix_rows if value >= threshold]

    episodes = []
    for month in months:
        if episodes and _next_month(episodes[-1][-1]) == month:
            episodes[-1].append(month)
        else:
            episodes.append([month])
    return months, episodes


def _next_month(month):
    year, number = month.split("-")
    year, number = int(year), int(number) + 1
    if number > 12:
        year, number = year + 1, 1
    return f"{year:04d}-{number:02d}"


def defensive_score(asset_returns, stress_set, calm_set):
    in_stress = [value for month, value in asset_returns if month in stress_set]
    in_calm = [value for month, value in asset_returns if month in calm_set]
    if not in_stress or not in_calm:
        return None
    return {
        "mean_stress": round(statistics.fmean(in_stress), 3),
        "mean_calm": round(statistics.fmean(in_calm), 3),
        "score": round(statistics.fmean(in_stress) - statistics.fmean(in_calm), 3),
        "stress_months": len(in_stress),
        "episode_hit_rate": None,
    }


def haven_ranking(assets, vix_rows, spec=None):
    """Rank assets by how they behaved in stress, with the evidence that produced it."""
    spec = spec or RiskSpec()
    _, episodes = stress_months(vix_rows, spec)
    if len(episodes) < spec.min_episodes:
        return {
            "ranked": False,
            "label": UNRANKED,
            "episodes": len(episodes),
            "reason": (
                f"only {len(episodes)} stress episode(s) in the capture; "
                f"{spec.min_episodes} needed before calling anything a haven"
            ),
        }

    stress_set = {month for episode in episodes for month in episode}
    calm_history = [value for _, value in vix_rows]
    calm_threshold = quantile(calm_history, spec.calm_quantile)
    calm_set = {month for month, value in vix_rows if value <= calm_threshold}

    common_months = None
    for rows in assets.values():
        months = {month for month, _ in returns(rows)}
        common_months = months if common_months is None else (common_months & months)
    common_months = common_months or set()

    ranked = []
    for name, rows in assets.items():
        asset_returns = [(m, v) for m, v in returns(rows) if m in common_months]
        scored = defensive_score(asset_returns, stress_set, calm_set)
        if scored is None:
            continue
        hits = 0
        for episode in episodes:
            month_returns = [v for m, v in asset_returns if m in set(episode)]
            if month_returns and statistics.fmean(month_returns) >= 0:
                hits += 1
        hit_rate = round(hits / len(episodes), 2)
        scored["episode_hit_rate"] = hit_rate
        if scored["score"] > 0 and hit_rate >= spec.hit_rate_floor:
            scored["label"] = HAVEN
        elif scored["score"] > 0:
            scored["label"] = CONDITIONAL
        else:
            scored["label"] = RISK_ASSET
        scored["asset"] = name
        ranked.append(scored)

    ranked.sort(key=lambda row: row["score"], reverse=True)
    return {
        "ranked": True,
        "label": ranked[0]["label"] if ranked else UNRANKED,
        "episodes": len(episodes),
        "episode_months": [episode[0] for episode in episodes],
        "months_compared": len(common_months),
        "ranking": ranked,
        "limits": {
            "episodes_not_months": "a run of stress months is one episode, not several",
            "window": "only months present in every asset are compared",
            "caveat": "five years of history is not a regime library; ranking can still flip",
        },
    }


def risk_state(as_of, vix_rows, credit_rows, equity_rows, dollar_rows, gold_rows, spec=None):
    spec = spec or RiskSpec()
    if not vix_rows:
        return {"as_of": str(as_of)[:10], "available": False, "reason": "no volatility capture"}

    vix_history = levels(vix_rows)
    vix_regime = regime(vix_history[-1], vix_history, spec)

    components = [
        {
            "name": "volatility",
            "value": vix_history[-1],
            "regime": vix_regime,
            "stance": RISK_OFF if vix_regime == STRESSED else RISK_ON if vix_regime == CALM else NEUTRAL,
            "source": "VIX (FRED VIXCLS), monthly end-of-period",
        }
    ]

    if credit_rows:
        credit_history = levels(credit_rows)
        credit_regime = regime(credit_history[-1], credit_history, spec, low_label="tight", high_label="wide")
        components.append(
            {
                "name": "credit",
                "value": credit_history[-1],
                "regime": credit_regime,
                "stance": RISK_OFF if credit_regime == "wide" else RISK_ON if credit_regime == "tight" else NEUTRAL,
                "source": "BAMLC0A0CM (FRED), monthly end-of-period, 2024-01 se",
            }
        )

    momentum = None
    if len(equity_rows) > spec.momentum_window:
        window = spec.momentum_window
        momentum = round((equity_rows[-1][1] / equity_rows[-1 - window][1] - 1.0) * 100.0, 2)
        components.append(
            {
                "name": "equity_momentum",
                "value": momentum,
                "regime": "up" if momentum > 0 else "down",
                "stance": RISK_ON if momentum > 0 else RISK_OFF,
                "source": "S&P 500 (FRED SP500), 3-period change",
            }
        )

    assets = {"equity": equity_rows, "gold": gold_rows, "dollar": dollar_rows}
    ranking = haven_ranking({name: rows for name, rows in assets.items() if rows}, vix_rows, spec)

    return {
        "as_of": str(as_of)[:10],
        "available": True,
        "vix": vix_history[-1],
        "appetite": appetite(components),
        "components": components,
        "haven": ranking,
        "spec": spec.to_dict(),
        "limits": {
            "bands": "regimes are quantiles of this capture, so they are relative to the window, not absolute",
            "proxies": "gold is one broker's XAUUSD; the dollar is a broad trade-weighted index, not EURUSD",
            "missing": "JPY aur CHF haven behaviour capture nahi hui — yeh ranking unke bagair hai",
        },
    }
