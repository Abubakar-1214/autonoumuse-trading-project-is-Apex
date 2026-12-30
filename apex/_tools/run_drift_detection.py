"""Entry point: 09.04 concept drift detection — advisory drift report + alerts.

Run from the apex/ workspace root:

    python _tools/run_drift_detection.py --date 2026-12-30
    python _tools/run_drift_detection.py --date 2026-12-30 --dry-run
    python _tools/run_drift_detection.py --date 2026-12-30 --out some/tmp/dir
    python _tools/run_drift_detection.py --date 2026-12-30 --series feed.json

Reads (every source is sliced at --date; future records are ignored):
  bars             tests/fixtures/mt5_<pair>_d1*.json
  calibration      06_forecasting/09_calibration/forecast/<pair>/<date>.json
  regime           06_forecasting/02_market_regime/regime/<pair>/<date>.json
  cross-asset      04_rates/07_cross_asset/dependency/<pair>/<date>.json
  execution grades 08_risk_execution/05_fill_tracking/grades/<date>.json
  fills            08_risk_execution/05_fill_tracking/fills/<date>.jsonl
  decisions        07_strategy/10_decision_gate/decision/<instrument>/<date>.json
  drift history    09_learning_eval/04_drift_detection/drift/history.jsonl

Writes (default output dir 09_learning_eval/04_drift_detection):
  drift/<date>.json       apex.drift.report/v1
  alerts/<date>.jsonl     apex.drift.alert/v1 (only when a detector breaches)
  drift/history.jsonl     apex.drift.history/v1 (append-only, one line per instrument)

Exit codes: 0 ok; 2 unusable input (bad --date or malformed --series feed) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from drift_detection import (  # noqa: E402
    DriftError,
    DriftSpec,
    build_drift_report,
    default_as_of,
    validate_feed,
    write_drift,
)


def parse_day(value):
    text = str(value)[:10]
    try:
        _date.fromisoformat(text)
    except ValueError:
        return None
    return text


def load_feed(path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DriftError(f"series feed unreadable: {error}")
    return doc


def _detector_line(detector):
    value = "null" if detector["value"] is None else detector["value"]
    head = (
        f"    {detector['name']}: {detector['status']} | value={value} "
        f"| threshold={detector['threshold']} | n={detector['n_observations']}"
    )
    if detector.get("reason"):
        head += f" — {detector['reason']}"
    return head


def describe(outcome):
    report = outcome["report"]
    lines = [
        f"drift detection | as_of {report['as_of']} | status {report['status']} "
        f"| available={report['available']}",
    ]
    for instrument, rec in sorted(report["instruments"].items()):
        alert = rec.get("alert_level") or "-"
        affected = ", ".join(rec["affected_components"]) or "-"
        lines.append(
            f"  {instrument}: status {rec['status']} | alert={alert} | affected={affected} "
            f"| history_points={rec['history_points']}"
        )
        for detector in rec["detectors"]:
            lines.append(_detector_line(detector))
    alerts = outcome.get("alerts") or []
    if alerts:
        parts = ", ".join(f"{a['instrument']}={a['level']}({a['action']})" for a in alerts)
        lines.append(f"alerts: {len(alerts)} ({parts})")
    else:
        lines.append("alerts: 0")
    lines.append(f"report_id: {report['report_id']}")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description="09.04 concept drift detection")
    parser.add_argument("--date", default=None, help="as-of date (default: latest on-disk data date <= today)")
    parser.add_argument("--out", default=None, help="output directory (default: component dir)")
    parser.add_argument("--series", default=None, help="explicit series feed JSON")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    as_of = parse_day(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print(f"unusable input: bad --date {args.date!r} (expected YYYY-MM-DD)")
        return 2

    feed = None
    if args.series:
        try:
            feed = load_feed(args.series)
        except DriftError as error:
            print(f"unusable input: {error}")
            return 2
        feed_error = validate_feed(feed)
        if feed_error:
            print(f"unusable input: {feed_error}")
            return 2

    try:
        outcome = build_drift_report(
            APEX,
            as_of,
            spec=DriftSpec(),
            feed=feed,
            out_dir=Path(args.out) if args.out else None,
        )
    except DriftError as error:
        print(f"unusable input: {error}")
        return 2

    for line in describe(outcome):
        print(line)

    if args.dry_run:
        print("dry-run: nothing written")
        return 0

    result = write_drift(APEX, outcome, out_dir=Path(args.out) if args.out else None)
    report_state = "written" if result["report"]["written"] else "duplicate skipped"
    if result["alerts"]["count"]:
        alerts_state = "written" if result["alerts"]["written"] else "duplicate skipped"
        alerts_line = f"alerts {result['alerts']['count']} ({alerts_state})"
    else:
        alerts_line = "alerts 0 (none)"
    history_line = f"history +{result['history']['appended']} (skipped {result['history']['skipped']})"
    print(
        f"wrote: drift/{as_of}.json ({report_state}) | {alerts_line} | {history_line}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
