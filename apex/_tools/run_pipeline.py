"""One command for the whole day's pipeline.

Run from the apex/ workspace root:

    python _tools/run_pipeline.py --date 2026-12-13 --fixture tests/fixtures/fred_dgs10.json
    python _tools/run_pipeline.py --date 2026-12-13            # skips ingest, uses what landed

Steps, in order, each depending on the one before:

    ingest   raw bytes land on disk
    quality  every landed object gets a verdict
    align    records go onto one UTC timeline
    asof     per-observation points with known_at
    lineage  the chain from each point back to bytes

The point of a runner is not convenience. It is that the pipeline either works
end to end or names the step that broke, instead of six scripts that each look
fine on their own.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

import run_align
import run_asof
import run_lineage
import run_quality

from base import FileStateStore
from fred import FredConnector
from landing import RawLanding
from poller import run_poll, summarise
from sources import load_all


def step_ingest(root, date, fixture, series):
    landing = RawLanding(root / "00_acquisition" / "04_raw_landing")
    state = FileStateStore(
        root / "00_acquisition" / "03_api_polling" / "state" / f"fred_{series}.json"
    )
    connector = FredConnector(series_id=series, fixture=fixture)
    reports = run_poll(connector, landing, state, cycles=1)
    summary = summarise(reports)
    return {
        "ok": summary["failed"] == 0,
        "detail": summary,
        "health": reports[0]["health"] if reports else None,
    }


def step_quality(root, date):
    ruleset = (
        APEX
        / "01_integrity"
        / "02_quality_validation"
        / "rulesets"
        / "macro_daily_v1.json"
    )
    landing_root = root / "00_acquisition" / "04_raw_landing"
    report = run_quality.validate_day(
        date,
        landing_root,
        landing_root / "index",
        ruleset,
        root / "01_integrity" / "02_quality_validation",
    )
    return {
        "ok": not report.get("error"),
        "detail": {"indexed": report["indexed"], "counts": report.get("counts", {})},
        "error": report.get("error"),
    }


def step_align(root, date):
    landing_root = root / "00_acquisition" / "04_raw_landing"
    report = run_align.run(
        date,
        landing_root,
        landing_root / "index",
        root / "01_integrity" / "02_quality_validation" / "verdicts",
        APEX / "00_acquisition" / "01_source_registry" / "sources",
        root / "01_integrity" / "03_time_alignment",
    )
    return {
        "ok": not report.get("error"),
        "detail": {
            "aligned": report.get("aligned"),
            "clock": report.get("clock"),
            "skipped": report.get("skipped"),
        },
        "error": report.get("error"),
    }


def step_asof(root, date):
    landing_root = root / "00_acquisition" / "04_raw_landing"
    out_root = root / "01_integrity" / "05_point_in_time"
    book, error = run_asof.build_book(
        date,
        landing_root,
        root / "01_integrity" / "03_time_alignment" / "timeline",
        APEX / "00_acquisition" / "01_source_registry" / "sources",
    )
    if error:
        return {"ok": False, "error": error}

    written = run_asof.VintageWriter(out_root).write(book.points)
    return {
        "ok": True,
        "detail": {"points": len(book.points), "vintages": len(written)},
    }


def step_lineage(root, date):
    landing_root = root / "00_acquisition" / "04_raw_landing"
    verdict_dir = root / "01_integrity" / "02_quality_validation" / "verdicts"
    vintages_dir = root / "01_integrity" / "05_point_in_time" / "vintages"

    metas = run_lineage.load_index(landing_root / "index", date)
    verdicts = run_lineage.load_verdicts(verdict_dir, date)
    points = run_lineage.load_points(vintages_dir)
    graph = run_lineage.build_graph(metas, verdicts, points, load_all(), landing_root)
    saved = graph.save(root / "01_integrity" / "04_provenance_lineage" / "graph" / f"{date}.json")

    violations = run_lineage.licence_violations(graph)
    return {
        "ok": not violations,
        "detail": {
            "nodes": len(graph.nodes),
            "edges": len(graph.edges),
            "graph": str(saved),
            "licence_violations": violations,
        },
    }


STEPS = (
    ("ingest", step_ingest),
    ("quality", step_quality),
    ("align", step_align),
    ("asof", step_asof),
    ("lineage", step_lineage),
)


def newest_index_day(root):
    index_dir = root / "00_acquisition" / "04_raw_landing" / "index"
    days = sorted(p.stem for p in index_dir.glob("*.jsonl")) if index_dir.exists() else []
    return days[-1] if days else None


def run_pipeline(root, date, fixture=None, series="DGS10", skip=()):
    report = {"date": date, "root": str(root), "steps": []}
    effective = date

    for name, function in STEPS:
        if name in skip:
            report["steps"].append({"step": name, "ok": True, "skipped": True})
            continue

        started = time.perf_counter()
        try:
            if name == "ingest":
                result = function(root, date, fixture, series)
                # The index is sharded by receipt day. A re-poll of identical
                # bytes is a write-once no-op, so today can legitimately hold no
                # new index file; carry on with the newest day that has data.
                newest = newest_index_day(root)
                if newest and newest != effective:
                    effective = newest
                    report["date_note"] = (
                        f"no index for {date}; using newest index day {newest}"
                    )
            else:
                result = function(root, effective)
        except Exception as exc:  # noqa: BLE001 - a broken step must not hide
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        result["step"] = name
        result["ms"] = round((time.perf_counter() - started) * 1000, 1)
        report["steps"].append(result)

        if not result.get("ok"):
            report["failed_at"] = name
            break

    report["effective_date"] = effective
    report["ok"] = "failed_at" not in report
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the full day pipeline")
    ap.add_argument("--date", required=True)
    ap.add_argument("--fixture", type=Path, default=None)
    ap.add_argument("--series", default="DGS10")
    ap.add_argument("--root", type=Path, default=None, help="data root, defaults to apex/")
    ap.add_argument("--skip", default="", help="comma separated step names")
    args = ap.parse_args(argv)

    root = args.root or APEX
    fixture = args.fixture.read_bytes() if args.fixture else None
    skip = tuple(s.strip() for s in args.skip.split(",") if s.strip())

    report = run_pipeline(root, args.date, fixture, args.series, skip)
    print(json.dumps(report, indent=2, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
