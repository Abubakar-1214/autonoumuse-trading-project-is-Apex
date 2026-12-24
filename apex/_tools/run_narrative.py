"""Entry point: narrative aur topic state.

Run from the apex/ workspace root:

    python _tools/run_narrative.py --date 2026-12-19

Layer 01 ke consolidated events + candidates (headline dedupe ke liye).
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from narrative import NarrativeSpec, load_jsonl, narrative_state  # noqa: E402
from records import NARRATIVE_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
EVENTS = APEX / "01_integrity" / "09_event_news" / "events"
EVENT_DAY = "2026-12-10"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Narrative and topic state")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--events-day", default=EVENT_DAY)
    args = ap.parse_args(argv)

    events = load_jsonl((EVENTS / f"{args.events_day}.jsonl").read_text(encoding="utf-8"))
    candidates = json.loads((FIXTURES / "events_sample.json").read_text(encoding="utf-8")).get(
        "candidates", []
    )

    state = narrative_state(events, args.date, candidates, NarrativeSpec())
    out = APEX / "05_positioning" / "07_narrative_topics" / "narrative" / f"{args.date}.json"
    publish_one(state, NARRATIVE_STATE, out)

    if not state["available"]:
        print(f"  unavailable: {state['reason']}")
        return 0

    print(f"  as of {state['as_of']} | {state['event_count']} events from {args.events_day}")
    for topic in state["topics"]:
        surprises = ", ".join(
            f"{row['currency']} {row['event_type']} {row['delta']:+.2f} ({row['direction']})"
            for row in topic["surprises"]
        ) or "no surprise data"
        print(
            f"    {topic['topic']:10s} {topic['events']} event(s) "
            f"[{', '.join(topic['currencies'])}] cred {topic['credibility_mean']} | {surprises}"
        )
    duplicates = state["duplicates"]
    headlines = state["headlines"]
    print(f"  duplicates {duplicates['count']} | headlines {headlines.get('headlines')} "
          f"repeated clusters {headlines.get('repeated_clusters')} | needs human {state['needs_human']}")
    print(f"  narrative shift: {state['narrative_shift']['reason']}")
    print(f"  written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
