"""Entry point: 09.02 evaluation harness — deterministic EvalSuite over real records.

Run from the apex/ workspace root:

    python _tools/run_eval.py --date 2026-12-29
    python _tools/run_eval.py --date 2026-12-29 --judge path/to/judges.json
    python _tools/run_eval.py --date 2026-12-29 --cases path/to/cases.json

Reads (all optional; an absent source makes its case unavailable, never a guess):
  06.09 calibration  06_forecasting/09_calibration/forecast/<pair>/<date>.json  (latest <= --date)
  briefs             agents/records/decision_brief/<instrument>/<date>.json      (latest <= --date)
  decision gate      07_strategy/10_decision_gate/decision/<instrument>/<date>.json
  validation         07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json
  08.05 fills        08_risk_execution/05_fill_tracking/fills/<date>.jsonl
  08.06 trades       08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json
  08.10 audit        08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl
  agent traces       agents/traces/<date>.jsonl
  suite definition   suites/<suite_id>.json (reused once written; --suite/--cases override)
  judge feed         --judge <json> (advisory only; advisory: false is refused)

Writes:
  09_learning_eval/02_evaluation_harness/suites/<suite_id>.json
  09_learning_eval/02_evaluation_harness/evals/<date>.json
  09_learning_eval/02_evaluation_harness/evals/<date>/judge/<case_id>.json (judge records only)

Exit codes: 0 run written; 1 suite invalid; 2 input unusable — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from evaluation_harness import (  # noqa: E402
    SUITE_ID,
    SUITE_NAME,
    SUITE_VERSION,
    build_suite,
    normalize_judge,
    run_suite,
    validate_suite,
    write_judge,
    write_run,
    write_suite,
)

COMPONENT = APEX / "09_learning_eval" / "02_evaluation_harness"


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def existing_suite(out_dir):
    path = Path(out_dir) / "suites" / f"{SUITE_ID}.json"
    if not path.exists():
        return None
    return load_json(path)


def merge_cases(suite, extra):
    if isinstance(extra, dict) and "cases" in extra:
        payload = extra["cases"]
    elif isinstance(extra, dict) and "case_id" in extra:
        payload = [extra]
    else:
        payload = extra
    if not isinstance(payload, list):
        raise ValueError("--cases must be a JSON case, list of cases, or {cases: [...]}")
    merged = list(suite.get("cases", [])) + list(payload)
    merged.sort(key=lambda case: str(case.get("case_id", "")))
    record = dict(suite)
    record["cases"] = merged
    return record


def load_judges(path):
    payload = load_json(path)
    records = payload if isinstance(payload, list) else [payload]
    return [normalize_judge(record) for record in records]


def describe(run, suite, as_of, out_dir, judges, no_write):
    counts = run["counts"]
    print(f"eval suite: {suite['suite_id']} v{suite['version']} | as_of {as_of} | cases {len(run['results'])}")
    print(
        f"overall: {run['overall']} | pass {counts.get('pass', 0)} fail {counts.get('fail', 0)} "
        f"unavailable {counts.get('unavailable', 0)} | judge advisory_only"
    )
    for result in run["results"]:
        score = "-" if result["score"] is None else result["score"]
        line = f"  [{result['status']}] {result['case_id']} score {score} | {result['reason']}"
        if "judge" in result:
            judge = result["judge"]
            line += f" | judge(advisory) {judge['model_id']} {judge['scores']}"
        print(line)
    if no_write:
        print("  (no-write: nothing written)")
        return
    print(f"  suite: {Path(out_dir) / 'suites' / (suite['suite_id'] + '.json')}")
    print(f"  run:   {Path(out_dir) / 'evals' / (as_of + '.json')}")
    for judge in judges:
        print(f"  judge: {Path(out_dir) / 'evals' / as_of / 'judge' / (judge['case_id'] + '.json')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="09.02 evaluation harness — deterministic EvalSuite over real records")
    ap.add_argument("--date", default=_date.today().isoformat(), help="as-of date (YYYY-MM-DD)")
    ap.add_argument("--out-dir", default=None, help="override output directory (default: component folder)")
    ap.add_argument("--suite", default=None, help="path to a full suite JSON (apex.eval.suite/v1 body)")
    ap.add_argument("--cases", default=None, help="JSON file with extra eval cases, or a full suite")
    ap.add_argument("--judge", default=None, help="JSON file with advisory judge record(s)")
    ap.add_argument("--no-write", action="store_true", help="compute and print only; write nothing")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT

    try:
        if args.suite:
            suite = load_json(args.suite)
            if not isinstance(suite, dict):
                raise ValueError("--suite file must be a JSON object")
        else:
            suite = existing_suite(out_dir) or build_suite()
        if args.cases:
            extra = load_json(args.cases)
            if isinstance(extra, dict) and "suite_id" in extra and "cases" in extra:
                suite = extra
            else:
                suite = merge_cases(suite, extra)
    except (OSError, ValueError) as exc:
        print(f"ERROR: suite/cases unreadable: {exc} — nothing written")
        return 1

    try:
        validate_suite(suite)
    except ValueError as exc:
        print(f"ERROR: invalid suite: {exc} — nothing written")
        return 1

    judges = []
    if args.judge:
        try:
            judges = load_judges(args.judge)
        except (OSError, ValueError) as exc:
            print(f"ERROR: judge record unusable: {exc} — nothing written")
            return 2

    try:
        run = run_suite(suite, APEX, args.date, judges=judges)
    except ValueError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 2

    if not args.no_write:
        try:
            target = out_dir / "suites" / f"{suite['suite_id']}.json"
            if not target.exists():
                write_suite(suite, out_dir)
            elif not args.suite and not args.cases:
                existing = load_json(target)
                if existing.get("cases") != suite.get("cases"):
                    print("WARNING: existing suite file differs from the canonical suite; keeping the file (versioned)")
            write_run(run, out_dir, args.date)
            for judge in judges:
                write_judge(judge, out_dir, args.date)
        except (OSError, ValueError) as exc:
            print(f"ERROR: write failed: {exc}")
            return 2

    describe(run, suite, args.date, out_dir, judges, args.no_write)
    return 0


if __name__ == "__main__":
    sys.exit(main())
