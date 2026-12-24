"""Entry point: deduplicate event candidates into ranked events.

Run from the apex/ workspace root:

    python _tools/run_events.py --candidates tests/fixtures/events_sample.json

The interesting output is not the event list, it is the conflict list: when a
lower-ranked source disagrees with the official number, that disagreement is
recorded rather than silently dropped.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "09_event_news"))

from entitlement import parse_simple_yaml
from events import (
    Candidate,
    Ranking,
    accuracy_by_source,
    deduplicate,
    duplicate_report,
)

RANKING_PATH = APEX / "01_integrity" / "09_event_news" / "sources" / "ranking.yaml"


def load_ranking(path):
    return Ranking.load(parse_simple_yaml(Path(path).read_text(encoding="utf-8")))


def load_candidates(path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = doc.get("candidates", doc if isinstance(doc, list) else [])
    return [Candidate(**row) for row in rows]


def run(candidates, ranking, out_root, day):
    events = deduplicate(candidates, ranking)

    event_dir = out_root / "events"
    dedup_dir = out_root / "dedup"
    accuracy_dir = out_root / "accuracy"
    for directory in (event_dir, dedup_dir, accuracy_dir):
        directory.mkdir(parents=True, exist_ok=True)

    with open(event_dir / f"{day}.jsonl", "w", encoding="utf-8") as fh:
        for event in events:
            fh.write(json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")

    duplicates = duplicate_report(candidates, events)
    (dedup_dir / f"{day}.json").write_text(
        json.dumps(duplicates, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    accuracy = accuracy_by_source(candidates, events)
    for source_id, stats in accuracy.items():
        (accuracy_dir / f"{source_id}.json").write_text(
            json.dumps(stats, indent=2), encoding="utf-8"
        )

    return {
        "day": day,
        "candidates": len(candidates),
        "events": len(events),
        "collapsed": duplicates["collapsed"],
        "conflicted_events": [e.to_dict() for e in events if e.conflicts],
        "requires_review": [e.event_id for e in events if e.requires_review],
        "accuracy": accuracy,
        "events_detail": [e.to_dict() for e in events],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Deduplicate and rank event candidates")
    ap.add_argument("--candidates", type=Path, required=True)
    ap.add_argument("--ranking", type=Path, default=None)
    ap.add_argument("--date", default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    candidates = load_candidates(args.candidates)
    day = args.date or (candidates[0].scheduled_at[:10] if candidates else "unknown")

    report = run(
        candidates,
        load_ranking(args.ranking or RANKING_PATH),
        args.out or APEX / "01_integrity" / "09_event_news",
        day,
    )
    report["events_detail"] = report["events_detail"][:10]
    print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
