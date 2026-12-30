"""Entry point: 09.05 strategy decay monitor — rolling net edge vs baseline.

Run from the apex/ workspace root:

    python _tools/run_decay_monitor.py
    python _tools/run_decay_monitor.py --date 2026-12-29
    python _tools/run_decay_monitor.py --date 2026-12-29 --min-observations 40
    python _tools/run_decay_monitor.py --date 2026-12-29 --out some/tmp/dir
    python _tools/run_decay_monitor.py --date 2026-12-29 --dry-run

Reads (every source is sliced at --date; future records are ignored):
  07.04 library       07_strategy/04_strategy_library/library/<strategy_id>.json
  07.02 validation    07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json
  06.09 calibration   06_forecasting/09_calibration/forecast/<pair>/<date>.json
  08.06 trades        08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json
  08.05 fills         08_risk_execution/05_fill_tracking/fills/<date>.jsonl (fact only)
  08.09 mode          08_risk_execution/09_mode_gate/state/mode.json
  09.07 track record  09_learning_eval/07_track_record/track_record/<date>.json (fact only)
  09.04 drift alerts  09_learning_eval/04_drift_detection/alerts/<date>.jsonl (fact only)

Writes (default output dir 09_learning_eval/05_decay_monitor):
  decay/<date>.json              apex.decay.report/v1
  monitors/<strategy_id>.json    apex.decay.monitor/v1 (only when a strategy exists)

Exit codes: 0 ok; 2 unusable input (bad --date / --min-observations /
--calibration-threshold) — nothing written.
"""

import argparse
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from decay_monitor import (  # noqa: E402
    DecaySpec,
    build_decay,
    default_as_of,
    write_decay,
)


def parse_day(value):
    text = str(value)[:10]
    try:
        _date.fromisoformat(text)
    except ValueError:
        return None
    return text


def describe(outcome):
    report = outcome["report"]
    counts = report["counts"]
    sources = report["sources"]
    spec = report["spec"]
    windows = spec["windows"]
    lines = [
        f"decay monitor | as_of {report['as_of']} | windows short={windows['short']} "
        f"mid={windows['mid']} long={windows['long']} | min_observations={spec['min_observations']} "
        f"| calibration_threshold={spec['calibration_threshold']}",
        f"status: {report['status']} | available={report['available']}",
        f"  strategies: {counts['strategies']} (monitored {counts['monitored']} | retired skipped "
        f"{counts['retired_skipped']} | stable {counts['stable']} | decaying {counts['decaying']} "
        f"| insufficient_history {counts['insufficient_history']} | no_history {counts['no_history']} "
        f"| unavailable {counts['unavailable']})",
    ]
    library = sources["library"]
    validation = sources["validation_history"]
    calibration = sources["calibration_history"]
    trades = sources["trades"]
    fills = sources["fills"]
    track = sources["track_record"]
    drift = sources["drift_alerts"]
    validation_dates = ", ".join(validation["dates"]) if validation["dates"] else "none"
    calibration_dates = ", ".join(calibration["dates"]) if calibration["dates"] else "none"
    track_status = track["status"] if track["available"] else "absent"
    lines.append(
        f"  sources: library {library['records']} spec(s) ({library['library_state'] or 'unknown'}) "
        f"| validation {validation['records']} record(s) over {len(validation['dates'])} date(s) [{validation_dates}] "
        f"| calibration {calibration['records']} record(s) over {len(calibration['dates'])} date(s) [{calibration_dates}] "
        f"| trades {trades['records']} | fills {fills['records']} "
        f"| track_record {track_status} | drift alerts {drift['alerts']}"
    )
    for monitor in report["monitors"]:
        lines.append(
            f"    {monitor['strategy_id']} [{monitor['state']}]: status={monitor['status']} "
            f"| basis={monitor['basis']} | n={monitor['series_points']} "
            f"| short_net_edge_bps={monitor['short_net_edge_bps']} "
            f"| short_delta_vs_baseline_bps={monitor['short_delta_vs_baseline_bps']} "
            f"| handoff={monitor['handoff']}"
        )
    handoff = report["handoff"]
    lines.append(
        f"  handoff: {len(handoff['items'])} item(s) -> {handoff['target']} (advisory={handoff['advisory']}) "
        f"| {handoff['reason']}"
    )
    lines.append(f"  reason: {report['reason']}")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description="09.05 strategy decay monitor")
    parser.add_argument("--date", default=None, help="as-of date (default: latest on-disk data date <= today)")
    parser.add_argument("--min-observations", type=int, default=40, help="minimum usable observations (default 40)")
    parser.add_argument(
        "--calibration-threshold",
        type=float,
        default=0.05,
        help="calibration error threshold for the decay rule (default 0.05)",
    )
    parser.add_argument("--out", default=None, help="output directory (default: component dir)")
    parser.add_argument("--dry-run", action="store_true", help="compute but write nothing")
    args = parser.parse_args(argv)

    if args.min_observations < 1:
        print("unusable input: --min-observations must be >= 1")
        return 2
    if args.calibration_threshold <= 0:
        print("unusable input: --calibration-threshold must be > 0")
        return 2
    as_of = parse_day(args.date) if args.date else default_as_of(APEX)
    if as_of is None:
        print(f"unusable input: bad --date {args.date!r} (expected YYYY-MM-DD)")
        return 2

    spec = DecaySpec(
        min_observations=args.min_observations,
        calibration_threshold=args.calibration_threshold,
    )
    out_dir = Path(args.out) if args.out else None
    outcome = build_decay(APEX, as_of, spec=spec, out_dir=out_dir)
    for line in describe(outcome):
        print(line)

    if args.dry_run:
        print("dry-run: nothing written")
        return 0

    result = write_decay(APEX, outcome, out_dir=out_dir)
    report = result["report"]
    print(
        f"wrote: {Path(report['path']).name} ({'written' if report['written'] else 'duplicate skipped'}) "
        f"| monitors {len(result['monitors'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
