"""Entry point: build vintages and answer an as-of query.

Run from the apex/ workspace root:

    python _tools/run_asof.py --date 2026-12-12 --as-of 2026-12-11T12:00:00Z

Expands the aligned timeline into per-observation points, stores them as
vintages, then answers "what did we know at --as-of" and runs the leakage test.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "05_point_in_time"))

from alignment import parse_lag
from asof import AsOfBook, VintageWriter, expand_entry, leakage_test
from parsers import parse_raw
from sources import load_source


def build_book(date, landing_root, timeline_dir, source_registry):
    timeline_file = timeline_dir / f"{date}.jsonl"
    if not timeline_file.exists():
        return None, f"no timeline at {timeline_file}"

    book = AsOfBook()
    for line in timeline_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        obj = landing_root / entry.get("raw_path", "")
        if not entry.get("raw_path"):
            index_file = landing_root / "index" / f"{date}.jsonl"
            for raw_line in index_file.read_text(encoding="utf-8").splitlines():
                if not raw_line.strip():
                    continue
                meta = json.loads(raw_line)
                if meta["event_id"] == entry["event_id"]:
                    obj = landing_root / meta["path"]
                    entry["raw_path"] = meta["path"]
                    break
        if not obj.exists():
            continue

        source = load_source(entry["source_id"], source_registry)
        lag = parse_lag(source.get("publication_lag")) or 0.0
        payload = parse_raw(obj.read_bytes(), entry)
        book.extend(expand_entry(entry, payload, lag))

    return book, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build vintages and query as-of")
    ap.add_argument("--date", required=True)
    ap.add_argument("--as-of", default=None, help="ISO instant, defaults to now")
    ap.add_argument("--dataset", default=None, help="e.g. fred.DGS10")
    ap.add_argument("--landing-root", type=Path, default=None)
    ap.add_argument("--timeline-dir", type=Path, default=None)
    ap.add_argument("--source-registry", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    landing_root = args.landing_root or APEX / "00_acquisition" / "04_raw_landing"
    out_root = args.out or APEX / "01_integrity" / "05_point_in_time"

    book, error = build_book(
        args.date,
        landing_root,
        args.timeline_dir or APEX / "01_integrity" / "03_time_alignment" / "timeline",
        args.source_registry or APEX / "00_acquisition" / "01_source_registry" / "sources",
    )
    if error:
        print(json.dumps({"error": error}, indent=2))
        return 1

    written = VintageWriter(out_root).write(book.points)

    as_of = args.as_of or "2026-12-12T23:59:59Z"
    datasets = sorted({p.dataset for p in book.points})
    checkpoints = [as_of, "2026-12-10T23:59:59Z", "2026-12-11T23:59:59Z"]

    report = {
        "date": args.date,
        "points": len(book.points),
        "datasets": datasets,
        "vintages_written": written,
        "as_of": as_of,
        "snapshot": book.snapshot(as_of),
        "leakage": leakage_test(book, checkpoints),
    }
    if args.dataset:
        report["series"] = book.series_at(args.dataset, as_of)

    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
