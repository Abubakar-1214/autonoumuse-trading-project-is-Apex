"""Month-end rebalancing: ek hypothesis ko naapna, guarantee nahi maan lena.

Contract: apex/05_positioning/05_month_end_rebalance/CONTEXT.md

Rebalancing ki kahani aasan hai: mahine ke aakhir mein portfolio weights drift se
wapas laaye jate hain, aur us se currency flow banta hai. Masla yeh hai ke **hum woh flow
nahi dekh sakte** — jo hum dekh sakte hain woh price hai. Is liye yeh component ek hi
sawal poochhta hai:

    jab month ke dauran equity up gayi, month-end window mein EURUSD kya kiya?

Aur jawab ki teen sharten hain:

    sign       beta ka rukh (kaunsi theory se milta hai, claim nahi)
    halves     dono halves mein same sign (warna ek episode ka asar)
    size       effect cost se bara ho

Jo bhi na mile, woh `no_evidence` hai — mechanical rebalancing formula ko "guaranteed
spot flow" samajhna is component ka sab se bara khatra hai.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date

EQUITIES_UP_SELL_USD = "equities_up_sell_usd"
EQUITIES_UP_BUY_USD = "equities_up_buy_usd"
NO_EVIDENCE = "no_evidence"

RFX_COST_BP = 1.0


@dataclass(frozen=True)
class RebalanceSpec:
    tail_days: int = 3
    min_months: int = 24
    floor_bp: float = RFX_COST_BP

    def to_dict(self):
        return {
            "tail_days": self.tail_days,
            "min_months": self.min_months,
            "floor_bp": self.floor_bp,
        }


def month_of(day):
    return str(day)[:7]


def grouped_by_month(bars):
    """{month: [(day, close)]} — bars ki tarteeb barqarar."""
    groups = {}
    for bar in bars:
        day = str(bar.get("time", ""))[:10]
        close = bar.get("close")
        if not day or not close:
            continue
        groups.setdefault(month_of(day), []).append((day, float(close)))
    return groups


def tail_return(bars_in_month, tail_days):
    """Month ke aakhri N trading dinon ka return, percent mein."""
    if len(bars_in_month) < 2:
        return None
    window = bars_in_month[-(tail_days + 1):]
    first = window[0][1]
    if not first:
        return None
    return round((bars_in_month[-1][1] / first - 1.0) * 100.0, 4)


def month_returns(rows):
    """Monthly level series se {(month, return pct)}."""
    out = {}
    for index in range(1, len(rows)):
        previous = rows[index - 1][1]
        if previous:
            out[rows[index][0]] = (rows[index][1] / previous - 1.0) * 100.0
    return out


def pair_up(bars, equity_returns, spec):
    """Sirf woh mahine jahan dono cheezein hain, months order mein."""
    groups = grouped_by_month(bars)
    pairs = []
    for month in sorted(groups):
        if month not in equity_returns:
            continue
        value = tail_return(groups[month], spec.tail_days)
        if value is None:
            continue
        pairs.append((month, equity_returns[month], value))
    return pairs


def beta(target, source):
    if len(target) < 3:
        return None
    mean_t, mean_s = statistics.fmean(target), statistics.fmean(source)
    ds = [value - mean_s for value in source]
    variance = sum(value * value for value in ds)
    if variance == 0:
        return None
    return sum((t - mean_t) * (s - mean_s) for t, s in zip(target, source)) / variance


def halves_beta(pairs):
    midpoint = len(pairs) // 2
    out = []
    for subset in (pairs[:midpoint], pairs[midpoint:]):
        if len(subset) < 8:
            out.append(None)
            continue
        out.append(beta([value for _, _, value in subset], [value for _, value, _ in subset]))
    return out


def rebalance_state(pair, bars, equity_rows, as_of, spec=None):
    spec = spec or RebalanceSpec()
    equity_returns = month_returns(equity_rows)
    pairs = pair_up(bars, equity_returns, spec)
    if len(pairs) < spec.min_months:
        return {
            "pair": pair,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(pairs)} month-end months; {spec.min_months} needed",
        }

    fx_tail = [value for _, _, value in pairs]
    equity_month = [value for _, value, _ in pairs]
    overall = beta(fx_tail, equity_month)
    halves = halves_beta(pairs)
    mean_tail = round(statistics.fmean(fx_tail), 3)
    mean_equity = round(statistics.fmean(equity_month), 3)

    stable = all(value is not None for value in halves) and (halves[0] > 0) == (halves[1] > 0)
    size_bp = round(abs(beta(fx_tail, equity_month) or 0.0) * abs(mean_equity) * 100.0, 2)

    if overall is None or not stable or size_bp < spec.floor_bp:
        label = NO_EVIDENCE
        why = (
            "sign halves mein barqarar nahi"
            if not stable
            else f"effect {size_bp}bp cost {spec.floor_bp}bp se chhota"
            if size_bp < spec.floor_bp
            else "beta compute nahi ho saka"
        )
    elif overall > 0:
        label = EQUITIES_UP_SELL_USD
        why = "equity up ne month-end par EURUSD ko ooper dhakela — USD selling se mel khata hai"
    else:
        label = EQUITIES_UP_BUY_USD
        why = "equity up ne month-end par EURUSD ko neeche dhakela — USD buying se mel khata hai"

    return {
        "pair": pair,
        "as_of": str(as_of)[:10],
        "available": True,
        "months": len(pairs),
        "period": [pairs[0][0], pairs[-1][0]],
        "tail_days": spec.tail_days,
        "beta": round(overall, 3) if overall is not None else None,
        "halves_beta": [round(value, 3) if value is not None else None for value in halves],
        "mean_tail_return": mean_tail,
        "mean_equity_return": mean_equity,
        "effect_bp": size_bp,
        "label": label,
        "why": why,
        "recent": [
            {"month": month, "equity": round(equity, 2), "fx_tail": round(fx, 3)}
            for month, equity, fx in pairs[-4:]
        ],
        "spec": spec.to_dict(),
        "limits": {
            "unobservable_flow": "rebalancing ka actual flow nazar nahi aata — sirf price ka jawab",
            "hedge_ratio": "hedge ratios public nahi; mechanical formula ko guaranteed flow nahi keh sakte",
            "window": f"month ke aakhri {spec.tail_days} trading din",
            "overlap": "weekday/month patterns `06_seasonality` mein test hote hain, yahan sirf equity-conditioned sawal",
        },
    }
