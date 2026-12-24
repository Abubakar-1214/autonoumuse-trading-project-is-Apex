"""Cross-feed reconciliation: compare two providers without picking a winner.

Contract: apex/01_integrity/06_cross_feed_recon/CONTEXT.md

There is no consolidated tape in FX. Two providers disagreeing is not
automatically an error — a broker that quotes continuously and a central bank
that strikes one fixing at 14:15 will differ, by design. So nothing here says
"source X is wrong". It says: these two prices, at these two instants, differ by
this much, against this band, and here is the evidence.

What it will catch is the opposite: a real jump in the divergence that cannot be
explained by time-of-day or by the instrument's normal spread.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timezone

UTC = timezone.utc

IN_TOLERANCE = "in_tolerance"
DIVERGENCE = "divergence"
UNMATCHED = "unmatched"


@dataclass(frozen=True)
class Band:
    """How much two sources may legitimately disagree, in basis points."""

    name: str
    bps: float
    basis: str = "venue_specific"

    def to_dict(self):
        return {"name": self.name, "bps": self.bps, "basis": self.basis}


# Defaults are deliberately loose. A fixing and a live quote are different
# instruments in the short run; a tight band would flag them as broken daily.
DEFAULT_BANDS = {
    "EURUSD": Band("eurusd_fixing_vs_quote", 25.0, "fixing_versus_live_quote"),
    "XAUUSD": Band("xauusd_broker_vs_broker", 15.0, "same_instrument_two_brokers"),
}
FALLBACK_BAND = Band("uncalibrated", 50.0, "no_calibration_for_this_instrument")


def band_for(instrument, bands=None):
    table = bands or DEFAULT_BANDS
    return table.get(instrument.upper(), FALLBACK_BAND)


def bps(left, right):
    """Difference in basis points, relative to the left price."""
    if left == 0:
        raise ValueError("cannot compute bps against a zero price")
    return (right - left) / left * 10000.0


def reconcile(left, right, instrument, band=None):
    """Compare two {date: value} series, source by source.

    `left` and `right` are dicts of {"source_id", "observations": [{date, value}]}.
    """
    band = band or band_for(instrument)
    left_by_date = {o["date"]: o["value"] for o in left["observations"]}
    right_by_date = {o["date"]: o["value"] for o in right["observations"]}

    common = sorted(set(left_by_date) & set(right_by_date))
    rows = []
    for day in common:
        l_val = left_by_date[day]
        r_val = right_by_date[day]
        if l_val in (None, 0):
            continue
        delta_bps = bps(l_val, r_val)
        rows.append(
            {
                "date": day,
                "left": l_val,
                "right": r_val,
                "diff": round(r_val - l_val, 8),
                "diff_bps": round(delta_bps, 3),
                "status": IN_TOLERANCE
                if abs(delta_bps) <= band.bps
                else DIVERGENCE,
            }
        )

    unmatched = sorted(set(left_by_date) ^ set(right_by_date))
    magnitudes = [abs(r["diff_bps"]) for r in rows]

    return {
        "instrument": instrument.upper(),
        "left_source": left["source_id"],
        "right_source": right["source_id"],
        "band": band.to_dict(),
        "compared": len(rows),
        "divergences": sum(1 for r in rows if r["status"] == DIVERGENCE),
        "max_abs_bps": round(max(magnitudes), 3) if magnitudes else None,
        "mean_abs_bps": round(statistics.fmean(magnitudes), 3) if magnitudes else None,
        "unmatched_dates": unmatched,
        "rows": rows,
    }


def source_profile(reports):
    """Reliability per source, expressed as agreement rather than a ranking."""
    profile = {}
    for report in reports:
        for side in ("left_source", "right_source"):
            source = report[side]
            bucket = profile.setdefault(
                source,
                {"comparisons": 0, "divergences": 0, "max_abs_bps": 0.0, "instruments": set()},
            )
            bucket["comparisons"] += report["compared"]
            bucket["divergences"] += report["divergences"]
            bucket["instruments"].add(report["instrument"])
            if report["max_abs_bps"] is not None:
                bucket["max_abs_bps"] = max(bucket["max_abs_bps"], report["max_abs_bps"])

    for source, bucket in profile.items():
        bucket["agreement_rate"] = (
            round(1 - bucket["divergences"] / bucket["comparisons"], 3)
            if bucket["comparisons"]
            else None
        )
        bucket["instruments"] = sorted(bucket["instruments"])
    return profile


def sustained_divergence(report, min_run=3):
    """Consecutive days outside the band. One bad print is noise; a run is a signal."""
    runs, current = [], []
    for row in report["rows"]:
        if row["status"] == DIVERGENCE:
            current.append(row["date"])
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)

    sustained = [run for run in runs if len(run) >= min_run]
    return {
        "min_run": min_run,
        "runs": runs,
        "sustained": sustained,
        "signal": bool(sustained),
    }


def provenanced_note(report):
    """A one-line human summary that never claims more than the data supports."""
    if report["compared"] == 0:
        return "no overlapping dates; nothing was compared"
    if report["divergences"] == 0:
        return (
            f"{report['compared']} dates compared, all within "
            f"{report['band']['bps']} bps ({report['band']['basis']})"
        )
    return (
        f"{report['divergences']} of {report['compared']} dates outside "
        f"{report['band']['bps']} bps; max {report['max_abs_bps']} bps — "
        "a divergence is not by itself an error"
    )
