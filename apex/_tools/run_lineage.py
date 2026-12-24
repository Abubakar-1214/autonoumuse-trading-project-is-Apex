"""Entry point: build the lineage graph and trace any output back to bytes.

Run from the apex/ workspace root:

    python _tools/run_lineage.py --date 2026-12-12
    python _tools/run_lineage.py --date 2026-12-12 --trace "point:fred.DGS10@2026-12-11"

Prints the chain for a traced node so the answer to "where did this number come
from" is a list of hops, not a promise.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "04_provenance_lineage"))

from asof import VintageWriter
from lineage import build_graph, licence_violations, trace_report
from sources import load_all


def load_index(index_dir, date):
    path = index_dir / f"{date}.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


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


def load_points(vintages_dir):
    directory = Path(vintages_dir)
    if not directory.exists():
        return []
    points = []
    for path in sorted(directory.glob("*.json")):
        dataset = path.stem
        for point in VintageWriter(directory.parent).read(dataset):
            points.append(point.to_dict())
    return points


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build and query the lineage graph")
    ap.add_argument("--date", required=True)
    ap.add_argument("--trace", default=None, help="node id to walk back to source")
    ap.add_argument("--landing-root", type=Path, default=None)
    ap.add_argument("--verdict-dir", type=Path, default=None)
    ap.add_argument("--vintages-dir", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    landing_root = args.landing_root or APEX / "00_acquisition" / "04_raw_landing"
    out_root = args.out or APEX / "01_integrity" / "04_provenance_lineage"

    metas = load_index(landing_root / "index", args.date)
    verdicts = load_verdicts(
        args.verdict_dir or APEX / "01_integrity" / "02_quality_validation" / "verdicts",
        args.date,
    )
    points = load_points(
        args.vintages_dir or APEX / "01_integrity" / "05_point_in_time" / "vintages"
    )

    graph = build_graph(metas, verdicts, points, load_all(), landing_root)

    violations = licence_violations(graph)
    saved = graph.save(out_root / "graph" / f"{args.date}.json")

    report = {
        "date": args.date,
        "nodes": len(graph.nodes),
        "edges": len(graph.edges),
        "graph_path": str(saved),
        "licence_violations": violations,
        "traceable": len(points),
    }
    if args.trace:
        try:
            report["trace"] = trace_report(graph, args.trace)
        except KeyError as exc:
            report["trace_error"] = str(exc)

    print(json.dumps(report, indent=2, default=str))
    return 0 if not violations else 1


if __name__ == "__main__":
    sys.exit(main())
