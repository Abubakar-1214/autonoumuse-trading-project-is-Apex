"""Entry point: reaction-function stance for one or both currencies.

Run from the apex/ workspace root:

    python _tools/run_reaction.py --date 2026-12-19

Reads the macro state inputs already in the layer (inflation, unemployment) plus the
policy rate captures, runs three rule variants, and prints the stance and the
EUR/USD differential. Stale inputs make the output `provisional`.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import REACTION_ESTIMATE, publish_one  # noqa: E402
from reaction import RuleSpec, relative, run  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"


def last_value(rows):
    return rows[-1][1] if rows else None


def ecb_values():
    """Euro-area inputs: HICP year-on-year, unemployment, and the deposit rate."""
    from macro_state import parse_csv, year_over_year

    hicp = parse_csv((FIXTURES / "ecb_hicp_ea.csv").read_text(encoding="utf-8"))
    unemp = parse_csv((FIXTURES / "ecb_unemp_ea.csv").read_text(encoding="utf-8"))
    dfr = [
        (line.split(",")[-2].strip(), float(line.split(",")[-1]))
        for line in (FIXTURES / "ecb_dfr_daily.csv").read_text(encoding="utf-8").strip().splitlines()[1:]
        if line.strip()
    ]
    # This capture is already an annual rate of change, so it is used as published;
    # applying year_over_year to a rate would compound it into nonsense.
    del year_over_year
    return {"inflation": last_value(hicp), "unemployment": last_value(unemp), "rate": last_value(dfr)}


def fred_values():
    from macro_state import parse_fred, year_over_year

    def load(name, frequency="monthly"):
        document = json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8"))
        document["frequency"] = frequency
        return parse_fred(document)

    cpi = year_over_year(load("cpi"), 12)
    return {
        "inflation": last_value(cpi),
        "unemployment": last_value(load("unrate")),
        "rate": last_value(load("fedfunds")),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reaction-function stance")
    ap.add_argument("--date", default="2026-12-19")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    spec = RuleSpec()
    eur_inputs, usd_inputs = ecb_values(), fred_values()

    eur = run(
        "EUR",
        eur_inputs["inflation"],
        eur_inputs["unemployment"],
        eur_inputs["rate"],
        args.date,
        spec,
        stale_inputs=["inflation (2025-12 capture)"],
    )
    usd = run(
        "USD",
        usd_inputs["inflation"],
        usd_inputs["unemployment"],
        usd_inputs["rate"],
        args.date,
        spec,
    )
    eur["relative"] = relative(eur, usd)
    usd["relative"] = relative(usd, eur)

    out_root = APEX / "03_macro" / "02_reaction_function" / "reaction"
    for currency, report in (("EUR", eur), ("USD", usd)):
        publish_one(report, REACTION_ESTIMATE, out_root / currency / f"{args.date}.json")
        stance = report["stance"]
        print(
            f"  {currency}: policy {report['policy_rate']}% | implied "
            f"{stance['implied_band']} | gap {stance['average_gap']:+.2f} | "
            f"{stance['verdict']}{' (provisional)' if stance['provisional'] else ''}"
        )
    print(
        f"  differential: actual {eur['relative']['actual_differential']:+.2f} pts, "
        f"implied {eur['relative']['implied_differential']:+.2f} pts (EUR minus USD)"
    )
    print(f"written: {out_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
