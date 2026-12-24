"""Entry point: probabilistic forecast aur uski walk-forward calibration, per pair.

Run from the apex/ workspace root:

    python _tools/run_calibration.py --date 2026-12-20

Har horizon (1w, 1m, 3m) ka quantile band (10/25/50/75/90), P(up), walk-forward
coverage (50/80), Brier skill vs random walk, aur regime ke andar calibration.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from calibration import CalibrationSpec, forecast_state  # noqa: E402
from records import FORECAST_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def describe(pair, state):
    if not state["available"]:
        print(f"  {pair}: unavailable — {state.get('reason')}")
        return
    print(
        f"  {pair}: {state['observations']} bars ({state['period'][0]} -> {state['period'][1]}) | "
        f"regime {state['regime']} | state {state['state_labels']}"
    )
    for name, item in state["horizons"].items():
        forecast = item["forecast"]
        calibration = item["calibration"]
        if forecast.get("available"):
            q = forecast["quantiles_pct"]
            print(
                f"    {name}: p_up {forecast['p_up']:.3f} | q10 {q['10']:+.2f} q25 {q['25']:+.2f} "
                f"q50 {q['50']:+.2f} q75 {q['75']:+.2f} q90 {q['90']:+.2f} % | "
                f"{forecast['conditioning']['basis']} (table n={forecast['conditioning']['table_n']})"
            )
        else:
            print(f"    {name}: forecast unavailable — {forecast.get('reason')}")
        if calibration.get("available"):
            cov = calibration["coverage"]
            brier = calibration["brier"]
            rw = calibration["random_walk_coverage"]
            print(
                f"        coverage 50 {cov['50']['realized']:.3f} / 80 {cov['80']['realized']:.3f} "
                f"(rw {rw['50']:.3f} / {rw['80']:.3f}) | brier {brier['model']:.4f} "
                f"uncond {brier['unconditional']:.4f} rw {brier['random_walk']:.4f} | "
                f"skill {brier['skill_vs_random_walk']:+.3f} vs rw, "
                f"{brier['skill_vs_unconditional']:+.3f} vs uncond | "
                f"n={calibration['n']} eff={calibration['effective_n']}"
            )
            for regime_name, cell in calibration["by_regime"]["cells"].items():
                print(
                    f"        regime {regime_name:18s} n={cell['n']:4d} cov80 {cell['coverage_80']:.3f} "
                    f"brier {cell['brier_model']:.4f} skill {cell['skill_vs_random_walk']:+.3f}"
                )
        else:
            print(f"        calibration unavailable — {calibration.get('reason')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Probabilistic forecast + calibration")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = CalibrationSpec()
    for pair, fixture in PAIRS.items():
        state = forecast_state(pair, bars(fixture), args.date, spec)
        out = APEX / "06_forecasting" / "09_calibration" / "forecast" / pair / f"{args.date}.json"
        publish_one(state, FORECAST_STATE, out)
        describe(pair, state)
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
