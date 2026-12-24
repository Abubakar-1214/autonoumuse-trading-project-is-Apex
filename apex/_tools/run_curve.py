"""Entry point: yield-curve state for USD and EUR, and the differential.

Run from the apex/ workspace root:

    python _tools/run_curve.py --date 2026-12-19

US: FRED nominal, real and breakeven series. EUR: ECB AAA spot rates (no real or
breakeven capture yet, and the report says so rather than borrowing the US split).
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import CURVE_STATE, publish_one  # noqa: E402
from yield_curve import CurveSpec, curve_state, parse_levels, relative  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def fred(name):
    return parse_levels(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))


def ecb(name):
    return parse_levels((FIXTURES / f"{name}.csv").read_text(encoding="utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Yield-curve state")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    spec = CurveSpec()
    usd = curve_state(
        "USD",
        fred("dgs10_monthly"),
        fred("dgs2_monthly"),
        args.date,
        nominal_rows=fred("dgs10_monthly"),
        real_rows=fred("dfii10_monthly"),
        breakeven_rows=fred("t10yie_monthly"),
        spec=spec,
    )
    eur = curve_state("EUR", ecb("ecb_10y"), ecb("ecb_2y"), args.date, spec=spec)

    view = relative(usd, eur)
    usd["relative"] = view
    eur["relative"] = view

    out_root = APEX / "04_rates" / "01_yield_curve" / "curve"
    for currency, report in (("USD", usd), ("EUR", eur)):
        publish_one(report, CURVE_STATE, out_root / currency / f"{args.date}.json")
        decomposition = report.get("decomposition", {})
        driver = report.get("driver", {})
        print(
            f"  {currency}: 10y {report['long_yield']} | 2y {report['short_yield']} | "
            f"slope {report['slope']:+.3f} ({report['shape']}) | "
            f"driver {driver.get('label')}"
        )
        if decomposition.get("available"):
            print(
                f"        real {decomposition['real']} + breakeven {decomposition['breakeven']} "
                f"= {decomposition['nominal']} (residual {decomposition['residual']})"
            )
    print(
        f"  differential: 10y {view['long_differential']:+.3f} pts (USD - EUR), "
        f"slope difference {view['slope_difference']:+.3f}"
    )
    print(f"written: {out_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
