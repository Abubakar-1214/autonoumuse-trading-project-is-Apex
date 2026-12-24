"""Entry point: the macro state for one currency, from ECB series captures.

Run from the apex/ workspace root:

    python _tools/run_macro.py --currency EUR --date 2026-12-18

Writes state/<currency>/<date>.json. Dimensions whose latest observation is older
than the staleness limit report `stale` and carry no level at all.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from macro_state import (  # noqa: E402
    StateSpec,
    parse_csv,
    parse_fred,
    relative,
    state,
    year_over_year,
)
from records import MACRO_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"

ECB_FILES = {
    "inflation": FIXTURES / "ecb_hicp_ea.csv",
    "labour": FIXTURES / "ecb_unemp_ea.csv",
    "growth": FIXTURES / "ecb_gdp_ea.csv",
}

FRED_FILES = {
    "inflation": (FIXTURES / "fred_cpi.json", "monthly", 12),
    "labour": (FIXTURES / "fred_unrate.json", "monthly", None),
    "growth": (FIXTURES / "fred_gdp.json", "quarterly", 4),
}


def load_ecb(files=ECB_FILES):
    series = {}
    for name, path in files.items():
        if path.exists():
            series[name] = parse_csv(path.read_text(encoding="utf-8"))
    return series


def load_fred(files=FRED_FILES):
    """US series: CPI and GDP are index levels, so they become year-on-year rates."""
    series = {}
    for name, (path, frequency, periods) in files.items():
        if not path.exists():
            continue
        document = json.loads(path.read_text(encoding="utf-8"))
        document["frequency"] = frequency
        rows = parse_fred(document)
        series[name] = year_over_year(rows, periods) if periods else rows
    return series


SOURCES = {"ecb": load_ecb, "fred": load_fred}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Macro state for one currency")
    ap.add_argument("--currency", default="EUR")
    ap.add_argument("--source", choices=sorted(SOURCES), default="ecb")
    ap.add_argument("--compare-source", choices=sorted(SOURCES), default=None)
    ap.add_argument("--compare-currency", default=None)
    ap.add_argument("--date", default="2026-12-18")
    ap.add_argument("--max-stale-days", type=int, default=StateSpec.max_stale_days)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    spec = StateSpec(max_stale_days=args.max_stale_days)
    report = state(SOURCES[args.source](), args.currency.upper(), args.date, spec)

    other = None
    if args.compare_source and args.compare_currency:
        other = state(
            SOURCES[args.compare_source](), args.compare_currency.upper(), args.date, spec
        )
    report["relative_view"] = relative(report, other)

    out_root = args.out or APEX / "03_macro" / "01_macro_state" / "state"
    target = publish_one(report, MACRO_STATE, out_root / args.currency.upper() / f"{args.date}.json")

    for name, dimension in report["dimensions"].items():
        if dimension["status"] == "available":
            print(
                f"  {name:10s} {dimension['level']:12s} {dimension['momentum'] or '-':14s} "
                f"{dimension['latest_value']} @ {dimension['latest_period']} "
                f"({dimension['staleness_days']}d old, confidence {dimension['confidence']})"
            )
        else:
            print(f"  {name:10s} {dimension['status']:12s} {dimension.get('reason', '')}")
    print(f"  usable {report['usable_dimensions']}/3, stale {report['stale_dimensions']}")
    relative_view = report["relative_view"]
    if relative_view["available"]:
        for name, row in relative_view["dimensions"].items():
            print(
                f"  {name:10s} {relative_view['left']} {row['left_level']!s:14s} "
                f"vs {relative_view['right']} {row['right_level']!s:14s} "
                f"diff {row['difference']}"
            )
    else:
        print(f"  relative view: {relative_view['reason']}")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
