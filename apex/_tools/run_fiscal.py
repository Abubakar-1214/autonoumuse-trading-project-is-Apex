"""Entry point: fiscal and sovereign profile for one country.

Run from the apex/ workspace root:

    python _tools/run_fiscal.py --country US --date 2026-12-19

Writes sovereign/<country>/<date>.json. Pressure flags are reported; a currency
forecast is not.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from fiscal import FiscalSpec, parse_fred, run, summary  # noqa: E402
from records import SOVEREIGN_PROFILE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"

SERIES = {
    "debt_gdp": (FIXTURES / "fred_debt_gdp.json", "quarterly"),
    "deficit_gdp": (FIXTURES / "fred_deficit_gdp.json", "annual"),
    "interest": (FIXTURES / "fred_interest.json", "quarterly"),
}


def load(files=SERIES):
    captures = {}
    for name, (path, frequency) in files.items():
        if path.exists():
            captures[name] = parse_fred(json.loads(path.read_text(encoding="utf-8")), frequency)
    return captures


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fiscal and sovereign profile")
    ap.add_argument("--country", default="US")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    report = run(load(), args.country.upper(), args.date, FiscalSpec())

    out_root = args.out or APEX / "03_macro" / "07_fiscal_sovereign" / "sovereign"
    target = publish_one(
        report, SOVEREIGN_PROFILE, out_root / args.country.upper() / f"{args.date}.json"
    )

    print(f"  {summary(report)}")
    for name in ("debt", "deficit", "interest"):
        block = report[name]
        if block["status"] == "available":
            print(
                f"  {name:8s} {block['value']:>10} @ {block['period']} "
                f"({block['staleness_days']}d, trend {block['trend']['direction']})"
            )
        else:
            print(f"  {name:8s} {block['status']} — {block.get('reason')}")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
