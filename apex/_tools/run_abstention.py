"""Entry point: forecast uncertainty decomposition aur abstention policy, per pair.

Run from the apex/ workspace root:

    python _tools/run_abstention.py --date 2026-12-20

06.09 ki calibrated distribution par chaar uncertainty sources (data / model /
disagreement / missing), deterministic abstention policy (any breach -> no_trade) aur
historical walk-forward selective risk.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from abstention import AbstentionSpec, abstention_state  # noqa: E402
from records import ABSTENTION_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def describe(pair, state):
    decision = state["decision"]
    uncertainty = state["uncertainty"]
    print(
        f"  {pair}: {state['observations']} bars ({state['period'][0]} -> {state['period'][1]}) | "
        f"decision {decision}"
    )
    print(
        f"    uncertainty: data {uncertainty['data']['score']:.3f} "
        f"(stale {uncertainty['data']['stale_days']}d, missing {uncertainty['data']['missing_sessions_last_60']}, "
        f"invalid {uncertainty['data']['invalid_bars_last_60']}) | "
        f"model {uncertainty['model']['score']:.3f} | "
        f"disagreement {uncertainty['disagreement']['score']:.3f} "
        f"(p_up spread {uncertainty['disagreement']['p_up_spread']}) | "
        f"missing {uncertainty['missing']['score']:.3f} "
        f"(core missing {uncertainty['missing']['missing_core']})"
    )
    for name, item in state["horizons"].items():
        mu = item["model_uncertainty"]
        comp = mu.get("components", {})
        if comp:
            detail = (
                f"model {mu['score']:.3f} [cal_err {comp['calibration_error']['value']:.3f}, "
                f"skill {comp['skill_vs_random_walk']['value']:+.4f}, "
                f"eff_n {comp['effective_n']['value']}, "
                f"regime cov80 {comp['regime_cell'].get('coverage_80', 'n/a')} n={comp['regime_cell'].get('n', 0)}]"
            )
        else:
            detail = f"model {mu['score']:.3f} ({mu.get('reason')})"
        reasons = ", ".join(f"{r['scope']}:{r['rule']}={r['value']}" for r in item["reasons"])
        print(f"    {name}: {item['decision']:13s} | {detail}")
        if reasons:
            print(f"          breaches: {reasons}")
    missing_items = [
        item["name"] for item in state["evidence"]["items"] if item["status"] != "available"
    ]
    print(f"    evidence not available: {missing_items}")
    sr = state["selective_risk"]
    if sr.get("available"):
        print(f"    selective risk (gates: {', '.join(sr['evaluated_gates'])}):")
        for name, item in sr["horizons"].items():
            print(
                f"      {name}: n={item['n_evaluated']:4d} (eff {item['effective_n']:5.1f}) "
                f"coverage {item['coverage']:.3f} | err allowed {item['error_rate_when_allowed']} "
                f"abstained {item['error_rate_when_abstained']} base {item['base_error_rate']} "
                f"| risk_gain {item['risk_gain']} | reasons {item['abstention_reason_counts']}"
            )
    else:
        print(f"    selective risk unavailable — {sr.get('reason')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Uncertainty decomposition + abstention policy")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = AbstentionSpec()
    for pair, fixture in PAIRS.items():
        state = abstention_state(pair, bars(fixture), args.date, spec, apex_root=APEX)
        out = APEX / "06_forecasting" / "10_abstention" / "uncertainty" / pair / f"{args.date}.json"
        publish_one(state, ABSTENTION_STATE, out)
        describe(pair, state)
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
