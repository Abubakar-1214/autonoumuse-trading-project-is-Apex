"""Entry point: terms-of-trade association between a pair and a commodity.

Run from the apex/ workspace root:

    python _tools/run_tot.py --pair EURUSD --commodity brent --date 2026-12-19

Writes tot/<pair>/<commodity>/<date>.json with the fitted beta, its rolling history
and the instability between regimes.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import TOT_EXPOSURE, publish_one  # noqa: E402
from tot import TotSpec, parse_levels, run  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"

FX = FIXTURES / "ecb_eurusd_monthly.csv"
COMMODITIES = {
    "brent": FIXTURES / "fred_brent.json",
    "commodity_index": FIXTURES / "fred_commodity_index.json",
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Commodity association for one pair")
    ap.add_argument("--pair", default="EURUSD")
    ap.add_argument("--commodity", default="brent", choices=sorted(COMMODITIES))
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--window-months", type=int, default=TotSpec.window_months)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    commodity_path = COMMODITIES[args.commodity]
    if not commodity_path.exists():
        raise SystemExit(f"no capture for {args.commodity} at {commodity_path}")

    spec = TotSpec(window_months=args.window_months)
    report = run(
        args.pair.upper(),
        parse_levels(FX.read_text(encoding="utf-8")),
        parse_levels(json.loads(commodity_path.read_text(encoding="utf-8"))),
        args.date,
        args.commodity,
        spec,
    )

    out_root = APEX / "03_macro" / "09_terms_of_trade" / "tot"
    target = publish_one(
        report,
        TOT_EXPOSURE,
        out_root / args.pair.upper() / args.commodity / f"{args.date}.json",
    )

    if not report["available"]:
        print(f"  unavailable — {report['reason']}")
        print(f"written: {target}")
        return 0

    latest = report["latest_window_beta"]
    regime = report["regime"]
    print(f"  months: {report['months']} ({report['first_month']} .. {report['last_month']})")
    print(
        f"  full sample beta {report['full_sample_beta']['beta']:+.4f} "
        f"(R2 {report['full_sample_beta']['r_squared']})"
    )
    print(
        f"  latest {spec.window_months}m beta {latest['beta']:+.4f} "
        f"(R2 {latest['r_squared']}) — strength {report['strength']}"
    )
    print(
        f"  regime: {regime['regime_label']} — beta range [{regime['min_beta']}, "
        f"{regime['max_beta']}], {regime['sign_flips']} sign flips in {regime['windows']} windows"
    )
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
