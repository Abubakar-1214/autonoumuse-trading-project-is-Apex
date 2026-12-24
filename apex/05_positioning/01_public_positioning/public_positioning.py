"""Public positioning: COT se net positions, percentiles aur crowding.

Contract: apex/05_positioning/01_public_positioning/CONTEXT.md

Yeh component wohi data Layer 02 ke `01_participant_intel` ne bhi dekha tha — magar sawal
alag hai. Wahan sawal tha "kaun hila", yahan sawal hai "kitna bharosa hai aur kitna
crowded hai". Isi liye har record ke saath teen cheezein lazmi hain:

    lag         report Tuesday ki position hai, release Friday ko — lag code mein
    coverage    ek contract, ek exchange, ek snapshot — poora FX market nahi
    history     percentile sirf jitni history hai usi par; chhoti history par label
                `insufficient_history` hai, number ke saath

Teesri cheez sab se zyada ignore hoti hai. 17 hafte ke data par "90th percentile" ka matlab
90th percentile-of-17-weeks hai — usay "historic extreme" kehna jhoot hoga.
"""

from __future__ import annotations

from dataclasses import dataclass

CROWDED_LONG = "crowded_long"
CROWDED_SHORT = "crowded_short"
BALANCED = "balanced"
INSUFFICIENT = "insufficient_history"

REPORT_LAG_DAYS = 3
MIN_HISTORY = 30


@dataclass(frozen=True)
class PositioningSpec:
    change_weeks: int = 4
    crowding_quantile: float = 0.90
    min_history: int = MIN_HISTORY

    def to_dict(self):
        return {
            "change_weeks": self.change_weeks,
            "crowding_quantile": self.crowding_quantile,
            "min_history": self.min_history,
        }


def _int(record, key):
    value = record.get(key)
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def net_by_category(record):
    """TFF aur legacy dono formats ko ek shape mein le aata hai."""
    if "lev_money_positions_long" in record:
        return {
            "dealer": _int(record, "dealer_positions_long_all") - _int(record, "dealer_positions_short_all"),
            "asset_manager": _int(record, "asset_mgr_positions_long") - _int(record, "asset_mgr_positions_short"),
            "leveraged_money": _int(record, "lev_money_positions_long") - _int(record, "lev_money_positions_short"),
            "other_reportable": _int(record, "other_rept_positions_long") - _int(record, "other_rept_positions_short"),
            "retail": _int(record, "nonrept_positions_long_all") - _int(record, "nonrept_positions_short_all"),
        }
    if "noncomm_positions_long_all" in record:
        return {
            "non_commercial": _int(record, "noncomm_positions_long_all") - _int(record, "noncomm_positions_short_all"),
            "commercial": _int(record, "comm_positions_long_all") - _int(record, "comm_positions_short_all"),
            "retail": _int(record, "nonrept_positions_long_all") - _int(record, "nonrept_positions_short_all"),
        }
    return {}


def report_format(record):
    return "tff" if "lev_money_positions_long" in record else "legacy"


def parse_reports(records):
    """Newest-first COT records into oldest-first [(date, nets, open_interest)].

    Deduped per ISO week: do sources report date as Tuesday aur doosre Wednesday, aur
    dono ek hi hafte ki position hain. Ek hafte ko do gine to percentile jhoota ho jata hai.
    """
    by_week = {}
    for record in records:
        day = str(record.get("report_date_as_yyyy_mm_dd", ""))[:10]
        nets = net_by_category(record)
        if not day or not nets:
            continue
        week = _iso_week(day)
        if week is None:
            continue
        previous = by_week.get(week)
        if previous is None or day > previous[0]:
            by_week[week] = (day, nets, _int(record, "open_interest_all"))
    return sorted(by_week.values())


def _iso_week(day):
    from datetime import date

    try:
        year, week, _ = date.fromisoformat(day).isocalendar()
    except ValueError:
        return None
    return (year, week)


def percentile(history, value):
    if not history:
        return None
    return round(sum(1 for item in history if item <= value) / len(history), 3)


def crowding_label(value_percentile, spec=None):
    spec = spec or PositioningSpec()
    if value_percentile is None:
        return None
    if value_percentile >= spec.crowding_quantile:
        return CROWDED_LONG
    if value_percentile <= 1 - spec.crowding_quantile:
        return CROWDED_SHORT
    return BALANCED


def category_state(name, series, open_interest, spec):
    """Ek category ka net, percentile, change aur crowding label."""
    values = [value for _, value in series]
    current = values[-1]
    change = current - values[-1 - spec.change_weeks] if len(values) > spec.change_weeks else None
    value_percentile = percentile(values, current)
    reliable = len(values) >= spec.min_history
    return {
        "category": name,
        "net": current,
        "net_side": "long" if current > 0 else "short" if current < 0 else "flat",
        "net_pct_of_open_interest": round(current / open_interest * 100.0, 2) if open_interest else None,
        "percentile": value_percentile,
        "change_weeks": change,
        "change_window": spec.change_weeks,
        "crowding": crowding_label(value_percentile, spec) if reliable else INSUFFICIENT,
        "history_weeks": len(values),
        "reliable": reliable,
    }


def positioning_state(contract, records, as_of, spec=None):
    spec = spec or PositioningSpec()
    rows = parse_reports(records)
    if not rows:
        return {"contract": contract, "as_of": str(as_of)[:10], "available": False,
                "reason": "koi COT report parse nahi hui"}

    categories = sorted({name for _, nets, _ in rows for name in nets})
    series = {
        name: [(day, nets[name]) for day, nets, _ in rows if name in nets] for name in categories
    }
    latest_date, _, open_interest = rows[-1]
    lag_days = _days_between(latest_date, str(as_of)[:10])

    states = [category_state(name, series[name], open_interest, spec) for name in categories]
    reliable = [state for state in states if state["reliable"]]
    crowded = [state for state in reliable if state["crowding"] in (CROWDED_LONG, CROWDED_SHORT)]

    return {
        "contract": contract,
        "as_of": str(as_of)[:10],
        "available": True,
        "report_date": latest_date,
        "report_format": report_format(records[0]),
        "open_interest": open_interest,
        "categories": states,
        "crowded_categories": [state["category"] for state in crowded],
        "history_weeks": len(rows),
        "lag_days": lag_days,
        "spec": spec.to_dict(),
        "limits": {
            "lag": f"report Tuesday ki position hai, release {REPORT_LAG_DAYS} din baad — provider_event_time = report_date",
            "coverage": "ek futures contract; spot FX positioning isme nahi aati",
            "history": f"{len(rows)} hafte — percentile isi window ka hai, poori history ka nahi",
            "reliability": (
                f"label `{INSUFFICIENT}` jab history {spec.min_history} hafte se kam ho"
            ),
            "not_flow": "net positioning stock hai, flow nahi — change flow ka proxy hai",
            "labels": "crowding label net position ke percentile par hai; net_side batata hai long ya short",
        },
    }


def _days_between(start, end):
    from datetime import date

    try:
        first = date.fromisoformat(start)
        second = date.fromisoformat(end)
    except ValueError:
        return None
    return (second - first).days
