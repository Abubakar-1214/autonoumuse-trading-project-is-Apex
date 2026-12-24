"""Institutional flow ka proxy: COT ke net position change ko notional mein badalna.

Contract: apex/05_positioning/02_institutional_flow/CONTEXT.md

Yeh component **proxy** hai aur khud ko proxy kehta hai. Jo hum dekh sakte hain woh yeh hai:

    weekly net position change (contracts)  ->  notional (USD, price se)

Jo hum nahi dekh sakte: woh actual trades jo positions ke peeche thin. Net position badal
sakti hai bina naye trade ke (price move se mark-to-market, ya spread positions), aur futures
positioning spot FX ka chhota hissa hai. Is liye har record mein `proxy: true` aur
`alternatives` maujood hain.

Contract sizes real hain: CME EURO FX = €125,000 per contract, COMEX gold = 100 oz per
contract. Notional price se nikalta hai, is liye woh "isi price par" ka naap hai — flow ka
exact size nahi.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

ADDING = "adding"
REDUCING = "reducing"
FLAT = "flat"

INSTITUTIONAL = {"asset_manager", "dealer", "leveraged_money", "commercial", "non_commercial"}

CONTRACT_SPECS = {
    "EUR_FX": {"size": 125000.0, "unit": "EUR", "quote": "EURUSD", "label": "CME EURO FX"},
    "GOLD": {"size": 100.0, "unit": "oz", "quote": "USD", "label": "COMEX gold"},
}


@dataclass(frozen=True)
class FlowSpec:
    change_weeks: int = 4
    flat_floor_contracts: int = 250
    min_weeks: int = 30

    def to_dict(self):
        return {
            "change_weeks": self.change_weeks,
            "flat_floor_contracts": self.flat_floor_contracts,
            "min_weeks": self.min_weeks,
        }


def _int(record, key):
    try:
        return int(float(record.get(key)))
    except (TypeError, ValueError):
        return 0


def net_by_category(record):
    if "lev_money_positions_long" in record:
        return {
            "dealer": _int(record, "dealer_positions_long_all") - _int(record, "dealer_positions_short_all"),
            "asset_manager": _int(record, "asset_mgr_positions_long") - _int(record, "asset_mgr_positions_short"),
            "leveraged_money": _int(record, "lev_money_positions_long") - _int(record, "lev_money_positions_short"),
            "other_reportable": _int(record, "other_rept_positions_long") - _int(record, "other_rept_positions_short"),
        }
    if "noncomm_positions_long_all" in record:
        return {
            "non_commercial": _int(record, "noncomm_positions_long_all") - _int(record, "noncomm_positions_short_all"),
            "commercial": _int(record, "comm_positions_long_all") - _int(record, "comm_positions_short_all"),
        }
    return {}


def iso_week(day):
    try:
        year, week, _ = date.fromisoformat(str(day)[:10]).isocalendar()
    except ValueError:
        return None
    return f"{year:04d}-W{week:02d}"


def weekly_positions(records):
    """Oldest-first [(week, {category: net})], ek hafte ek row."""
    by_week = {}
    for record in records:
        week = iso_week(record.get("report_date_as_yyyy_mm_dd"))
        nets = net_by_category(record)
        if week and nets:
            by_week[week] = nets
    return sorted(by_week.items())


def weekly_prices(bars):
    """MT5 daily bars se ISO-week ka aakhri close."""
    weekly = {}
    for bar in bars:
        week = iso_week(str(bar.get("time", ""))[:10])
        close = bar.get("close")
        if week and close:
            weekly[week] = float(close)
    return dict(sorted(weekly.items()))


def notional_usd(contracts, contract, price):
    """Contract delta ko USD notional mein badalna, maujooda price par."""
    spec = CONTRACT_SPECS.get(contract)
    if spec is None or price is None:
        return None
    return round(contracts * spec["size"] * float(price), 0)


def category_flow(series, category, prices, contract, spec):
    values = [(week, nets[category]) for week, nets in series if category in nets]
    if len(values) < spec.change_weeks + 1:
        return None
    last_week, last_net = values[-1]
    previous = values[-1 - spec.change_weeks][1]
    change = last_net - previous
    price = prices.get(last_week)

    if abs(change) <= spec.flat_floor_contracts:
        label = FLAT
    elif change > 0:
        label = ADDING
    else:
        label = REDUCING

    return {
        "category": category,
        "net_contracts": last_net,
        "change_contracts": change,
        "change_weeks": spec.change_weeks,
        "notional_usd": notional_usd(change, contract, price),
        "price_used": price,
        "week": last_week,
        "label": label,
        "institutional": category in INSTITUTIONAL,
    }


def flow_state(contract, records, bars, as_of, spec=None):
    spec = spec or FlowSpec()
    series = weekly_positions(records)
    if len(series) < spec.min_weeks:
        return {
            "contract": contract,
            "as_of": str(as_of)[:10],
            "available": False,
            "reason": f"only {len(series)} weeks; {spec.min_weeks} needed for a change reading",
        }

    prices = weekly_prices(bars)
    categories = sorted({name for _, nets in series for name in nets})
    rows = [category_flow(series, name, prices, contract, spec) for name in categories]
    rows = [row for row in rows if row]

    total = sum(row["notional_usd"] or 0 for row in rows if row["institutional"])
    return {
        "contract": contract,
        "as_of": str(as_of)[:10],
        "available": True,
        "proxy": True,
        "weeks": len(series),
        "period": [series[0][0], series[-1][0]],
        "contract_spec": CONTRACT_SPECS.get(contract),
        "categories": rows,
        "institutional_net_notional_usd": round(total, 0),
        "spec": spec.to_dict(),
        "alternatives": [
            "net position price move se bhi badalti hai — naya trade zaroori nahi",
            "futures positioning spot FX ka chhota hissa hai",
            "notional maujooda price par hai, us waqt ke execution price par nahi",
        ],
        "limits": {
            "proxy": "yeh flow ka proxy hai, flow nahi — `proxy: true` har record mein",
            "coverage": "ek futures contract, ek exchange; spot aur options shamil nahi",
            "lag": "COT Tuesday ki position, Friday release",
            "gross_vs_net": "gross flows nahi, sirf net position ka change",
        },
    }
