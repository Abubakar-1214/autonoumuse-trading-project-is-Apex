"""Entry point: build the aligned timeline for one day.

Run from the apex/ workspace root:

    python _tools/run_align.py --date 2026-12-12

Reads the object index, skips records whose quality verdict was `quarantine`,
and writes an aligned timeline plus a clock-quality summary per source.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "03_time_alignment"))

from alignment import TimeAligner, clock_summary
from sources import load_source


def load_verdicts(verdict_dir, date):
    path = verdict_dir / f"{date}.jsonl"
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            verdict = json.loads(line)
            out[verdict["record_id"]] = verdict
    return out


def run(date, landing_root, index_dir, verdict_dir, source_registry, out_root):
    index_file = index_dir / f"{date}.jsonl"
    if not index_file.exists():
        return {"date": date, "error": f"no index at {index_file}"}

    metas = [
        json.loads(line)
        for line in index_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    verdicts = load_verdicts(verdict_dir, date)

    accepted, skipped = [], []
    for meta in metas:
        verdict = verdicts.get(meta["event_id"])
        if verdict and verdict["verdict"] == "quarantine":
            skipped.append({"event_id": meta["event_id"], "reason": "quarantined"})
            continue
        accepted.append(dict(meta, quality_verdict=(verdict or {}).get("verdict")))

    by_source = defaultdict(list)
    for meta in accepted:
        by_source[meta["source_id"]].append(meta)

    timeline_dir = out_root / "timeline"
    clock_dir = out_root / "clock"
    timeline_dir.mkdir(parents=True, exist_ok=True)
    clock_dir.mkdir(parents=True, exist_ok=True)

    entries, summaries = [], {}
    for source_id, group in by_source.items():
        aligner = TimeAligner(load_source(source_id, source_registry))
        aligned = aligner.align_batch(group)
        entries.extend(aligned)
        summaries[source_id] = clock_summary(aligned)
        (clock_dir / f"{source_id}.json").write_text(
            json.dumps(summaries[source_id], indent=2), encoding="utf-8"
        )

    entries.sort(key=lambda e: e["known_at_utc"] or "")
    with open(timeline_dir / f"{date}.jsonl", "w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")

    return {
        "date": date,
        "indexed": len(metas),
        "aligned": len(entries),
        "skipped": skipped,
        "clock": summaries,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Align records onto a UTC timeline")
    ap.add_argument("--date", required=True, help="index day, yyyy-mm-dd")
    ap.add_argument("--landing-root", type=Path, default=None)
    ap.add_argument("--index-dir", type=Path, default=None)
    ap.add_argument("--verdict-dir", type=Path, default=None)
    ap.add_argument("--source-registry", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    landing_root = args.landing_root or APEX / "00_acquisition" / "04_raw_landing"
    report = run(
        args.date,
        landing_root,
        args.index_dir or landing_root / "index",
        args.verdict_dir or APEX / "01_integrity" / "02_quality_validation" / "verdicts",
        args.source_registry or APEX / "00_acquisition" / "01_source_registry" / "sources",
        args.out or APEX / "01_integrity" / "03_time_alignment",
    )
    print(json.dumps(report, indent=2, default=str))
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    sys.exit(main())
