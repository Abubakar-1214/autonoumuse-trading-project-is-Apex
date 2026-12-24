"""Participant intelligence: what the reported categories are holding, as of Tuesday.

Contract: apex/02_microstructure/01_participant_intel/CONTEXT.md

Every number in this module is three days stale by construction. The CFTC measures
positions at Tuesday's close and publishes them on Friday afternoon, so a system
that keys off `received_at` is trading a picture of last Tuesday while believing it
is looking at today. That is not a small bug; it is the difference between a
positioning signal and a history lesson.

So each record carries two clocks:

    provider_event_time   the Tuesday the positions existed
    first_usable_utc      Friday 15:30 New York, when the world could know them

`usable(record, now)` answers one question: could anyone have acted on this yet?

Four limits travel with every record, because each one changes what the number
means:

- weekly, not realtime
- futures only — euro *futures* positioning is not spot EURUSD positioning
- categories are aggregates, so no individual participant is ever identified
- the commercial side on gold is mostly hedged inventory, not a directional view
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
NEW_YORK = ZoneInfo("America/New_York")

RELEASE_HOUR_NY = (15, 30)

LEGACY = "legacy"
TFF = "tff"
FAMILIES = (LEGACY, TFF)

CATEGORY_FIELDS = {
    LEGACY: {
        "non_commercial": ("noncomm_positions_long_all", "noncomm_positions_short_all"),
        "commercial": ("comm_positions_long_all", "comm_positions_short_all"),
        "non_reportable": ("nonrept_positions_long_all", "nonrept_positions_short_all"),
    },
    TFF: {
        "dealer": ("dealer_positions_long_all", "dealer_positions_short_all"),
        "asset_manager": ("asset_mgr_positions_long", "asset_mgr_positions_short"),
        "leveraged_money": ("lev_money_positions_long", "lev_money_positions_short"),
        "other_reportable": ("other_rept_positions_long", "other_rept_positions_short"),
        "non_reportable": ("nonrept_positions_long_all", "nonrept_positions_short_all"),
    },
}

CROWDED_LONG = "crowded_long"
CROWDED_SHORT = "crowded_short"
BALANCED = "balanced"

CROWDED_PERCENTILE = 0.90
CHEAP_PERCENTILE = 0.10


def _int(value):
    if value in (None, ""):
        return 0
    return int(float(value))


def report_date(row):
    return str(row["report_date_as_yyyy_mm_dd"])[:10]


def first_usable_utc(report_day):
    """Friday 15:30 New York, converted properly across daylight saving."""
    friday = date.fromisoformat(report_day) + timedelta(days=3)
    # The release clock is New York's, so the instant moves with daylight saving.
    release = datetime(
        friday.year, friday.month, friday.day, RELEASE_HOUR_NY[0], RELEASE_HOUR_NY[1], tzinfo=NEW_YORK
    )
    return release.astimezone(UTC).isoformat(timespec="seconds")


def usable(record, now):
    """Could anyone have acted on this record at `now`?"""
    moment = now if isinstance(now, datetime) else datetime.fromisoformat(str(now).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return {
        "usable": moment.astimezone(UTC).isoformat(timespec="seconds") >= record["first_usable_utc"],
        "first_usable_utc": record["first_usable_utc"],
        "checked_at": moment.astimezone(UTC).isoformat(timespec="seconds"),
    }


def parse_reports(rows, family):
    """Normalise either report family into one shape, ordered oldest to newest."""
    if family not in FAMILIES:
        raise ValueError(f"unknown COT family {family!r}; expected one of {FAMILIES}")

    reports = []
    for row in rows:
        open_interest = _int(row.get("open_interest_all"))
        if open_interest <= 0:
            continue
        categories = {}
        for name, (long_key, short_key) in CATEGORY_FIELDS[family].items():
            long_ = _int(row.get(long_key))
            short = _int(row.get(short_key))
            net = long_ - short
            categories[name] = {
                "long": long_,
                "short": short,
                "net": net,
                "net_pct_oi": round(net / open_interest * 100.0, 3),
            }
        reports.append(
            {
                "report_date": report_date(row),
                "family": family,
                "open_interest": open_interest,
                "categories": categories,
            }
        )

    reports.sort(key=lambda r: r["report_date"])
    return reports


def _percentile(values, value):
    if not values:
        return None
    below = sum(1 for v in values if v <= value)
    return round(below / len(values), 3)


def summarise(reports, category):
    """Current net position, its change, and where it sits in its own history."""
    if not reports:
        return None
    series = [r["categories"][category]["net_pct_oi"] for r in reports]
    latest = reports[-1]
    previous = reports[-2] if len(reports) > 1 else None
    net = latest["categories"][category]["net"]
    net_pct = latest["categories"][category]["net_pct_oi"]
    percentile = _percentile(series, net_pct)

    if percentile is None:
        label = BALANCED
    elif percentile >= CROWDED_PERCENTILE:
        label = CROWDED_LONG
    elif percentile <= CHEAP_PERCENTILE:
        label = CROWDED_SHORT
    else:
        label = BALANCED

    change = None
    if previous:
        change = {
            "contracts": net - previous["categories"][category]["net"],
            "since": previous["report_date"],
            "net_pct_oi_change": round(
                net_pct - previous["categories"][category]["net_pct_oi"], 3
            ),
        }

    return {
        "category": category,
        "report_date": latest["report_date"],
        "provider_event_time": latest["report_date"],
        "first_usable_utc": first_usable_utc(latest["report_date"]),
        "open_interest": latest["open_interest"],
        "net": net,
        "net_pct_oi": net_pct,
        "percentile": percentile,
        "weeks_of_history": len(series),
        "label": label,
        "change": change,
    }


def divergence(reports, left, right):
    """Do two categories lean opposite ways, and by how much?"""
    if not reports:
        return None
    latest = reports[-1]["categories"]
    if left not in latest or right not in latest:
        return None
    gap = latest[left]["net_pct_oi"] - latest[right]["net_pct_oi"]
    return {
        "left": left,
        "right": right,
        "left_net_pct_oi": latest[left]["net_pct_oi"],
        "right_net_pct_oi": latest[right]["net_pct_oi"],
        "gap_pct_oi": round(gap, 3),
        "opposed": (latest[left]["net"] > 0) != (latest[right]["net"] > 0),
    }


LIMITS = {
    "frequency": "weekly; the position existed on Tuesday and was published on Friday",
    "scope": "futures only; euro futures positioning is not spot EURUSD positioning",
    "identity": "categories are aggregates, so no individual participant is identified",
    "hedging": (
        "the commercial side is largely hedged exposure — on gold, a large commercial "
        "short is inventory and mine hedging, not a directional forecast"
    ),
    "revisions": "the newest report may be revised; treat it as provisional",
}


def run(market, rows, family, now=None):
    """Whole component for one market: every category summarised, with its clock."""
    reports = parse_reports(rows, family)
    now = now or datetime.now(UTC)

    categories = {}
    for name in CATEGORY_FIELDS[family]:
        summary = summarise(reports, name)
        if summary:
            summary["usable_now"] = usable(summary, now)["usable"]
            categories[name] = summary

    report = {
        "market": market,
        "family": family,
        "reports": len(reports),
        "first_report": reports[0]["report_date"] if reports else None,
        "latest_report": reports[-1]["report_date"] if reports else None,
        "categories": categories,
        "divergence": divergence(reports, "asset_manager", "leveraged_money")
        if family == TFF
        else divergence(reports, "non_commercial", "commercial"),
        "limits": LIMITS,
        "note": (
            "positioning is a weekly, aggregated, three-days-late picture; "
            "it is context for other evidence, never a timing signal on its own"
        ),
    }
    report["hypotheses"] = build_hypotheses(report, reports)
    report["coverage"] = coverage(report)
    return report


def headline(report):
    """One line a human can act on, with its staleness attached."""
    latest = report.get("latest_report")
    if not latest:
        return "no reports parsed"
    parts = []
    for name, summary in report["categories"].items():
        if summary["label"] in (CROWDED_LONG, CROWDED_SHORT):
            parts.append(
                f"{name} {summary['label'].replace('_', ' ')} "
                f"({summary['net_pct_oi']:+.1f}% of open interest, "
                f"{summary['percentile']:.0%} percentile)"
            )
    if not parts:
        return f"no category is at an extreme as of {latest}"
    return f"as of {latest} (usable from {first_usable_utc(latest)}): " + "; ".join(parts)


# --- hypotheses -------------------------------------------------------------
#
# A positioning table is evidence. A hypothesis is a claim about who is doing what
# and why. They are kept in separate fields on purpose: `observed` is what the
# report says, `inferred` is what this module thinks it means, and every inferred
# claim must carry the other explanations it cannot rule out.


def consistency(reports, category):
    """How often this category's net position held the same sign as it does now."""
    if not reports:
        return None
    signs = [1 if r["categories"][category]["net"] > 0 else -1 if r["categories"][category]["net"] < 0 else 0 for r in reports]
    latest = signs[-1]
    if latest == 0:
        return None
    return round(sum(1 for s in signs if s == latest) / len(signs), 3)


def trend_weeks(reports, category):
    """Consecutive weekly changes in the same direction, newest first."""
    if len(reports) < 2:
        return {"direction": 0, "weeks": 0}
    nets = [r["categories"][category]["net"] for r in reports]
    changes = [b - a for a, b in zip(nets, nets[1:])]
    if not changes or changes[-1] == 0:
        return {"direction": 0, "weeks": 0}
    direction = 1 if changes[-1] > 0 else -1
    weeks = 0
    for change in reversed(changes):
        if (change > 0 and direction > 0) or (change < 0 and direction < 0):
            weeks += 1
        else:
            break
    return {"direction": direction, "weeks": weeks}


def _confidence(consistency_value, weeks, change_pct):
    """A transparent formula, so a poor score can be traced to its part."""
    base = 0.45 * (consistency_value or 0.0)
    depth = min(1.0, weeks / 26.0) * 0.25
    size = min(1.0, abs(change_pct or 0.0) / 5.0) * 0.15
    history = min(1.0, weeks / 52.0) * 0.15
    return round(min(0.9, base + depth + size + history), 3)


def build_hypotheses(report, reports):
    """Turn the observed table into claims that can later be proved wrong."""
    found = []
    latest = report.get("latest_report")
    if not latest:
        return found

    for name, summary in report["categories"].items():
        steady = consistency(reports, name)
        trend = trend_weeks(reports, name)
        change = summary.get("change") or {}
        change_pct = change.get("net_pct_oi_change")

        if summary["label"] == BALANCED and (steady or 0) < 0.65:
            continue

        weeks = summary["weeks_of_history"]
        if (steady or 0) >= 0.65:
            statement = (
                f"{name} has held the same side of {report['market']} in "
                f"{round((steady or 0) * 100)}% of the last {weeks} weeks"
            )
            if summary["label"] in (CROWDED_LONG, CROWDED_SHORT):
                statement += f", and is at the {summary['percentile']:.0%} percentile of its own range"
        else:
            statement = (
                f"{name} sits at the {summary['percentile']:.0%} percentile of its own range "
                f"but has only held this side in {round((steady or 0) * 100)}% of the last {weeks} weeks "
                "— there is no persistent side to explain"
            )

        confidence = _confidence(steady, summary["weeks_of_history"], change_pct)
        if confidence < 0.4:
            continue

        found.append(
            {
                "hypothesis_id": f"{report['market'].lower().replace(' ', '_')}:{name}",
                "market": report["market"],
                "category": name,
                "confidence": confidence,
                "observed": {
                    "report_date": summary["report_date"],
                    "provider_event_time": summary["provider_event_time"],
                    "first_usable_utc": summary["first_usable_utc"],
                    "net": summary["net"],
                    "net_pct_oi": summary["net_pct_oi"],
                    "percentile": summary["percentile"],
                    "weeks_of_history": summary["weeks_of_history"],
                    "weekly_change_contracts": change.get("contracts"),
                    "same_side_share": steady,
                    "trend": trend,
                    "source": "cftc_cot",
                },
                "inferred": {
                    "statement": statement,
                    "motive": "not identifiable from a positioning report",
                },
                "alternatives": [
                    "hedging against physical or index exposure rather than a directional view",
                    "portfolio rebalancing at month or quarter end",
                    "a single large participant moving the aggregate",
                    "report classification: a desk can sit in different categories over time",
                ],
                "closes_if": [
                    "the category's net flips sign and holds it for three consecutive reports",
                    "open interest falls by more than a third, making the ratio a different thing",
                ],
                "state": "open",
            }
        )
    return found


def coverage(report):
    """Which participant classes this source cannot see at all."""
    seen = set(report["categories"])
    wanted = ["dealer", "asset_manager", "leveraged_money", "commercial", "non_commercial"]
    return {
        "observable_classes": sorted(seen),
        "not_observable": {
            "central_banks": "identified from official communication, never from flow",
            "retail_spot": "no public positioning source for spot FX",
            "individual_desks": "categories are aggregates; no participant is identified",
            "missing_categories": sorted(set(wanted) - seen),
        },
        "note": "an empty class is reported as empty, not filled with a guess",
    }


def median_net_pct(report):
    values = [s["net_pct_oi"] for s in report["categories"].values()]
    return round(statistics.median(values), 3) if values else None
