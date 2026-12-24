"""Entry point: positioning hypotheses from the CFTC COT report.

Run from the apex/ workspace root:

    python _tools/run_positioning.py

Writes one hypothesis per line to hypotheses/<latest-report-date>.jsonl. Each one
separates what the report observed from what this component inferred, and carries
the instant it became publicly usable.
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from participants import first_usable_utc, headline, run  # noqa: E402
from records import PARTICIPANT_HYPOTHESIS, publish, stamp  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
INPUTS = (
    ("GOLD", FIXTURES / "cftc_cot_gold.json", "legacy"),
    ("EURO FX", FIXTURES / "cftc_cot_eurfx.json", "tff"),
)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Positioning hypotheses from COT")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--now", default=None, help="ISO instant used for the usability check")
    args = ap.parse_args(argv)

    now = (
        datetime.fromisoformat(args.now.replace("Z", "+00:00"))
        if args.now
        else datetime.now(timezone.utc)
    )

    hypotheses, reports = [], []
    for market, path, family in INPUTS:
        if not path.exists():
            print(f"skipping {market}: no capture at {path}")
            continue
        report = run(market, json.loads(path.read_text(encoding="utf-8")), family, now)
        reports.append(report)
        hypotheses.extend(report["hypotheses"])

    latest = max((r["latest_report"] for r in reports if r["latest_report"]), default="unknown")
    out_root = args.out or APEX / "02_microstructure" / "01_participant_intel" / "hypotheses"
    target = publish([stamp(h, PARTICIPANT_HYPOTHESIS) for h in hypotheses], out_root / f"{latest}.jsonl")

    for report in reports:
        print(headline(report))
        print(
            f"  {report['market']}: {report['reports']} reports, "
            f"usable from {first_usable_utc(report['latest_report'])}, "
            f"{len(report['hypotheses'])} hypotheses"
        )
    print(f"written: {target} ({len(hypotheses)} hypotheses)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
