"""Corporate hedging windows: aggregate trade balance ka seasonal profile.

Contract: apex/05_positioning/03_corporate_hedging/CONTEXT.md

Yeh component **company-level** kuch nahi jaanta aur jaanne ka dawa nahi karta. Jo hai
woh yeh: euro-area goods & services balance ka monthly profile, jisse pata chalta hai kaunse
mahine historically bade numbers laate hain. Bade trade numbers ke mahine hi woh mahine hain
jinmein exporters/importers ke conversion flows concentrate hote hain — yeh ek **hypothesis**
hai, observation nahi.

Do guard hain:

    staleness   BoP capture 2025-12 par khatam hai; aaj se gap `staleness_days` mein aata hai
                aur gap bara ho to verdict `stale_input` (chhupaya nahi jata)
    direction   aggregate surplus se "EUR khareeda jayega" kehna hypothesis hai — record usay
                `confidence: low` ke saath rakhta hai, fact ke tor par nahi
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date

USABLE = "usable_profile"
STALE = "stale_input"

# BoP ka capture is din se aage nahi jata jab tak dobara capture na ho.
STALE_AFTER_DAYS = 90


@dataclass(frozen=True)
class HedgingSpec:
    window_fraction: float = 0.33
    min_years: int = 2
    stale_after_days: int = STALE_AFTER_DAYS

    def to_dict(self):
        return {
            "window_fraction": self.window_fraction,
            "min_years": self.min_years,
            "stale_after_days": self.stale_after_days,
        }


def parse_bop(text):
    """ECB BoP csvdata into [(month, value_eur_mn)], oldest first."""
    rows = []
    lines = str(text).strip().splitlines()
    if not lines:
        return rows
    for line in lines[1:]:
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 2:
            continue
        try:
            rows.append((parts[-2], float(parts[-1])))
        except ValueError:
            continue
    return sorted(rows)


def calendar_month(period):
    try:
        return int(str(period)[5:7])
    except ValueError:
        return None


def seasonal_profile(rows):
    """Har calendar month ka mean balance aur years ka count."""
    buckets = {}
    for period, value in rows:
        month = calendar_month(period)
        if month is None:
            continue
        buckets.setdefault(month, []).append(value)

    profile = []
    for month in sorted(buckets):
        values = buckets[month]
        profile.append(
            {
                "month": month,
                "observations": len(values),
                "mean_eur_mn": round(statistics.fmean(values), 1),
                "stdev_eur_mn": round(statistics.stdev(values), 1) if len(values) > 2 else None,
            }
        )
    return profile


def hedging_windows(profile, spec):
    """Sab se bade absolute means — woh mahine jahan conversion flows concentrate hote hain."""
    means = [abs(row["mean_eur_mn"]) for row in profile if row["mean_eur_mn"] is not None]
    if not means:
        return []
    ordered = sorted(means, reverse=True)
    cutoff_index = max(0, int(len(ordered) * spec.window_fraction) - 1)
    cutoff = ordered[cutoff_index]
    return [
        {
            "month": row["month"],
            "mean_eur_mn": row["mean_eur_mn"],
            "observations": row["observations"],
            "magnitude_rank": sorted(means, reverse=True).index(abs(row["mean_eur_mn"])) + 1,
        }
        for row in profile
        if row["mean_eur_mn"] is not None and abs(row["mean_eur_mn"]) >= cutoff
    ]


def staleness_days(last_period, as_of):
    try:
        last = date.fromisoformat(f"{last_period}-01")
        current = date.fromisoformat(str(as_of)[:10])
    except ValueError:
        return None
    return (current - last).days


def hedging_state(as_of, rows, spec=None):
    spec = spec or HedgingSpec()
    if not rows:
        return {
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": "koi BoP capture nahi",
        }

    profile = seasonal_profile(rows)
    years = len({period[:4] for period, _ in rows})
    if years < spec.min_years:
        return {
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {years} year(s) of BoP; {spec.min_years} needed for a seasonal profile",
        }

    gap = staleness_days(rows[-1][0], as_of)
    windows = hedging_windows(profile, spec)
    biggest = max(profile, key=lambda row: abs(row["mean_eur_mn"]))
    smallest = min(profile, key=lambda row: abs(row["mean_eur_mn"]))

    return {
        "as_of": str(as_of)[:10],
        "available": True,
        "source_period": [rows[0][0], rows[-1][0]],
        "observations": len(rows),
        "years": years,
        "staleness_days": gap,
        "verdict": STALE if gap is not None and gap > spec.stale_after_days else USABLE,
        "profile": profile,
        "windows": windows,
        "spread": {
            "largest_month": biggest["month"],
            "largest_mean_eur_mn": biggest["mean_eur_mn"],
            "smallest_month": smallest["month"],
            "smallest_mean_eur_mn": smallest["mean_eur_mn"],
            "ratio": round(abs(biggest["mean_eur_mn"]) / abs(smallest["mean_eur_mn"]), 2)
            if smallest["mean_eur_mn"]
            else None,
        },
        "direction": {
            "hypothesis": "bade goods surplus ke mahine euro-area exporters ke EUR conversion flows concentrate kar sakte hain",
            "confidence": "low",
            "why_low": "aggregate balance se company-level timing nahi nikalta; flow ka rukh hedge ratios par depend karta hai",
        },
        "spec": spec.to_dict(),
        "limits": {
            "aggregate_only": "koi company-level ya confidential flow nahi; sirf euro-area aggregate",
            "stale": f"BoP capture {rows[-1][0]} par khatam; {gap} din purani hai",
            "revisions": "BoP revisions aati hain; yeh ek capture hai, vintage nahi",
            "not_a_forecast": "hedging window ek hypothesis hai, calendar signal nahi",
        },
    }
