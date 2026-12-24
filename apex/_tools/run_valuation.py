"""Entry point: long-run valuation for one pair, from price levels and the rate.

Run from the apex/ workspace root:

    python _tools/run_valuation.py --date 2026-12-19

Writes valuation/<pair>/<date>.json with both models, their disagreement, and the
horizon attached to every gap.
"""

import argparse
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import VALUATION_RANGE, publish_one  # noqa: E402
from valuation import ValuationSpec, parse_periods, run  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"

FX = FIXTURES / "ecb_eurusd_monthly.csv"
DOMESTIC = FIXTURES / "ecb_hicp_index.csv"
FOREIGN = FIXTURES / "fred_cpi.json"


def us_price_levels(path=FOREIGN):
    """FRED CPI into monthly price levels, keyed the same way as the ECB series."""
    import json

    document = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = [
        (str(observation["date"])[:7], float(observation["value"]))
        for observation in document.get("observations", [])
        if observation.get("value") not in (None, "")
    ]
    rows.sort(key=lambda r: r[0])
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description="Long-run valuation for one pair")
    ap.add_argument("--pair", default="EURUSD")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--base-period", default=ValuationSpec.base_period)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    spec = ValuationSpec(base_period=args.base_period)
    report = run(
        args.pair.upper(),
        parse_periods(FX.read_text(encoding="utf-8")),
        parse_periods(DOMESTIC.read_text(encoding="utf-8")),
        us_price_levels(),
        args.date,
        spec,
    )

    out_root = args.out or APEX / "03_macro" / "10_valuation" / "valuation"
    target = publish_one(report, VALUATION_RANGE, out_root / args.pair.upper() / f"{args.date}.json")

    for name, model in report["models"].items():
        if model.get("available"):
            print(
                f"  {name:14s} {model['period']}  actual {model['actual']}  "
                f"gap {model['gap_pct']:+.2f}%"
            )
        else:
            print(f"  {name:14s} unavailable — {model.get('reason')}")
    verdict = report["verdict"]
    print(
        f"  verdict: {verdict['status']} "
        f"(avg {verdict.get('average_gap_pct')}%, range {verdict.get('gap_range_pct')}, "
        f"models agree: {verdict.get('models_agree')})"
    )
    print(f"  horizon: {report['horizon_years']} years — not an entry signal")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
