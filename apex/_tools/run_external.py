"""Entry point: external balance for one currency area, from ECB BoP captures.

Run from the apex/ workspace root:

    python _tools/run_external.py --country EUR_AREA --date 2026-12-19

Writes external/<country>/<date>.json. The balance verdict is withheld when the
latest rolling window is too old; the structure block still reports its own period
and staleness so it is not read as current.
"""

import argparse
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from external_balance import ExternalSpec, parse_series, run  # noqa: E402
from records import EXTERNAL_BALANCE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"

SERIES = {
    "current_account": FIXTURES / "ecb_bop_ca.csv",
    "goods_services": FIXTURES / "ecb_bop_gs.csv",
    "capital_account": FIXTURES / "ecb_bop_ka.csv",
}


def load(files=SERIES):
    captures = {}
    for name, path in files.items():
        if path.exists():
            captures[name] = parse_series(path.read_text(encoding="utf-8"))
    return captures


def main(argv=None):
    ap = argparse.ArgumentParser(description="External balance for one currency area")
    ap.add_argument("--country", default="EUR_AREA")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--max-stale-days", type=int, default=ExternalSpec.max_stale_days)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    spec = ExternalSpec(max_stale_days=args.max_stale_days)
    report = run(load(), args.country.upper(), args.date, spec)

    out_root = args.out or APEX / "03_macro" / "08_external_balance" / "external"
    target = publish_one(report, EXTERNAL_BALANCE, out_root / args.country.upper() / f"{args.date}.json")

    balance = report["balance"]
    if balance["status"] == "unavailable":
        print(f"  balance: unavailable — {balance['reason']}")
    else:
        print(
            f"  balance: {balance['status']} {balance['rolling_balance_eur_bn']:+.1f} bn EUR "
            f"(12m to {balance['latest_period']}), {balance['trend']} "
            f"({balance['change_vs_prior_window_pct']:+.1f}% vs prior window)"
        )
    structure = report["structure"]
    if structure["available"]:
        print(
            f"  structure @ {structure['period']} ({structure['staleness_days']}d): "
            f"goods & services {structure['goods_services_eur_bn']:+.1f} bn, "
            f"income & transfers {structure['income_and_transfers_eur_bn']:+.1f} bn"
        )
    print(f"  financing: {report['financing']['status']}")
    print(f"written: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
