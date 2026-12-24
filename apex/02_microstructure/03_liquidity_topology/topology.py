"""Liquidity topology: which venues we can actually reach, and what they hide.

Contract: apex/02_microstructure/03_liquidity_topology/CONTEXT.md

The failure this component exists to prevent is comfortable: believing we trade in
a market when we trade against one counterparty. A retail broker is not a window
onto interbank liquidity; it is the other side of the trade, and any flow that
never leaves its book never touches the market our models think they are reading.

So the map has two rules, and both are enforced in code rather than in a comment:

1. **Every edge is labelled `observed` or `assumed`.** Observed means we have
   landed data from that venue for that instrument. Assumed means a document says
   it should work.
2. **Hidden liquidity is recorded as unknown, never as zero.** Internalisation and
   LP panels are not published, so the map says `unknown` and the coverage figure
   stays a floor, not an estimate.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

OBSERVED = "observed"
ASSUMED = "assumed"

SINGLE_DEALER_ONLY = "single_dealer_only"
MULTI_VENUE = "multi_venue"
NO_TRADABLE_VENUE = "no_tradable_venue"


def parse_front_matter(text):
    """Read the leading `---` block of a markdown file into a flat dict."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}

    meta = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line or line.startswith((" ", "\t")):
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[key.strip()] = [
                item.strip().strip('"').strip("'")
                for item in value.strip("[]").split(",")
                if item.strip()
            ]
        else:
            meta[key.strip()] = value.strip('"').strip("'")
    return meta


def load_sources(source_dir):
    sources = []
    for path in sorted(Path(source_dir).glob("*.md")):
        meta = parse_front_matter(path.read_text(encoding="utf-8"))
        if meta:
            meta["_file"] = path.name
            sources.append(meta)
    return sources


def load_venues(venue_dir):
    venues = {}
    for path in sorted(Path(venue_dir).glob("*.json")):
        venue = json.loads(path.read_text(encoding="utf-8"))
        venues[venue["venue_id"]] = venue
    return venues


def observed_sources(landing_root):
    """Which sources have actually landed data, and how recently."""
    root = Path(landing_root)
    seen = {}
    if not root.exists():
        return seen
    for source_dir in root.iterdir():
        if not source_dir.is_dir():
            continue
        files = sorted(source_dir.rglob("*.json"))
        if files:
            dates = ["-".join(f.relative_to(source_dir).parts[:3]) for f in files]
            seen[source_dir.name] = max(dates) if dates else ""
    return seen


def coverage(venues, instruments, observed):
    """Per instrument: who quotes it, who can be traded, who is independent."""
    table = {}
    for instrument in instruments:
        providers = [
            venue for venue in venues.values() if instrument.upper() in [i.upper() for i in venue.get("instruments", [])]
        ]
        tradable = [v for v in providers if v.get("tradable")]
        independent = [v for v in tradable if v.get("dealer_role") != "principal_counterparty"]
        reference = [v for v in providers if not v.get("tradable")]

        edges = []
        for venue in providers:
            landed = observed.get(venue.get("source_id") or venue["venue_id"])
            edges.append(
                {
                    "venue_id": venue["venue_id"],
                    "venue_type": venue.get("venue_type"),
                    "dealer_role": venue.get("dealer_role"),
                    "tradable": bool(venue.get("tradable")),
                    "evidence": OBSERVED if landed else ASSUMED,
                    "observed_through": landed or None,
                    "internalisation": venue.get("internalisation", "unknown"),
                }
            )

        if not tradable:
            verdict = NO_TRADABLE_VENUE
        elif len(tradable) == 1 and not independent:
            verdict = SINGLE_DEALER_ONLY
        else:
            verdict = MULTI_VENUE

        table[instrument.upper()] = {
            "providers": [v["venue_id"] for v in providers],
            "tradable_venues": len(tradable),
            "independent_tradable": len(independent),
            "reference_only": [v["venue_id"] for v in reference],
            "verdict": verdict,
            "edges": edges,
        }
    return table


def freshness(venues, today, max_age_days=30):
    rows = []
    for venue_id, venue in venues.items():
        checked = venue.get("last_verified")
        if not checked:
            rows.append({"venue_id": venue_id, "age_days": None, "stale": True, "last_verified": None})
            continue
        age = (date.fromisoformat(today) - date.fromisoformat(checked)).days
        rows.append(
            {
                "venue_id": venue_id,
                "age_days": age,
                "stale": age > max_age_days,
                "last_verified": checked,
            }
        )
    return rows


def hidden_liquidity(venues):
    """What the map cannot see, counted rather than assumed away."""
    unknown = [
        venue_id
        for venue_id, venue in venues.items()
        if venue.get("internalisation") in (None, "unknown")
    ]
    return {
        "venues_with_unknown_internalisation": unknown,
        "unknown_share": round(len(unknown) / len(venues), 3) if venues else None,
        "coverage_is_a_floor": True,
        "note": "unpublished liquidity is unknown, not absent; no number is invented for it",
    }


def build(sources, venues, instruments, observed, today, max_age_days=30):
    table = coverage(venues, instruments, observed)

    single = [i for i, row in table.items() if row["verdict"] == SINGLE_DEALER_ONLY]
    multi = [i for i, row in table.items() if row["verdict"] == MULTI_VENUE]
    approved = [s["source_id"] for s in sources if s.get("status") == "approved"]
    proposed = [s["source_id"] for s in sources if s.get("status") == "proposed"]

    return {
        "as_of": today,
        "instruments": table,
        "single_dealer_instruments": single,
        "multi_venue_instruments": multi,
        "coverage_pct": round(len(multi) / len(table), 3) if table else None,
        "sources": {
            "approved": approved,
            "proposed": proposed,
            "observed_landing": observed,
        },
        "freshness": freshness(venues, today, max_age_days),
        "hidden_liquidity": hidden_liquidity(venues),
        "headline": (
            f"{len(multi)} of {len(table)} instruments have more than one tradable venue"
            if table
            else "no instruments in scope"
        ),
        "what_this_is_not": [
            "a view of interbank liquidity",
            "a count of venues we cannot reach",
            "an estimate of hidden depth",
        ],
    }
