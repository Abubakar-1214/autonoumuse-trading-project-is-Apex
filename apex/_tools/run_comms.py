"""Entry point: what changed in a central bank's statement, and does the data agree.

Run from the apex/ workspace root:

    python _tools/run_comms.py --date 2026-12-19

Diffs the two captured ECB statements and cross-checks the stated action against the
deposit-facility series. On this capture the two disagree, and the report says so.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from comms import CommsSpec, run  # noqa: E402
from records import COMMS_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"

CURRENT = FIXTURES / "ecb_statement_2026_12_17.txt"
PREVIOUS = FIXTURES / "ecb_statement_2026_10_29.txt"
DFR = FIXTURES / "ecb_dfr_daily.csv"


def rate_change_over_window(path=DFR, days=45):
    """Change in the deposit rate across the captured window, in basis points."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8").strip().splitlines()[1:]:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                rows.append((parts[-2], float(parts[-1])))
            except ValueError:
                continue
    if len(rows) < 2:
        return None
    rows.sort()
    first = next((value for _, value in rows if value), None)
    last = rows[-1][1]
    if first is None:
        return None
    return round((last - first) * 100.0, 1)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Central-bank communication state")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--rate-change-bps", type=float, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    change = args.rate_change_bps
    if change is None:
        change = rate_change_over_window()

    report = run(
        PREVIOUS.read_text(encoding="utf-8"),
        CURRENT.read_text(encoding="utf-8"),
        args.date,
        change,
        CommsSpec(),
    )
    report["rate_window_change_bps"] = change

    out_root = args.out or APEX / "03_macro" / "05_communication" / "comms"
    target = publish_one(report, COMMS_STATE, out_root / f"{args.date}.json")

    decision = report["decision"]
    print(f"  decision: {decision['action']} {decision['basis_points']}bp — {str(decision['quote'])[:90]}")
    diff = report["diff"]
    print(
        f"  diff: +{len(diff['added'])} added, -{len(diff['removed'])} removed, "
        f"{len(diff['reworded'])} reworded (change score {diff['change_score']})"
    )
    print(f"  themes: {sorted(report['themes'])}")
    check = report["cross_check"]
    print(f"  cross-check: {check['status']} — {check.get('reason', '')}")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
