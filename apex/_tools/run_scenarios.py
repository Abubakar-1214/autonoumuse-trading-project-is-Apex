"""Entry point: scenario tree (base / upside / downside / tail) per pair.

Run from the apex/ workspace root:

    python _tools/run_scenarios.py --date 2026-12-20

Har horizon (1w, 1m, 3m) ke liye chaar scenarios: trigger, assumption, invalidation,
aur realized distribution se likelihood range (Wilson 90%) + Gaussian baseline.
Vol 04.06 se, horizon state 01 se, regime 02 se, crowding 05 se aata hai.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from crowding import CrowdingSpec, crowding_state  # noqa: E402
from public_positioning import PositioningSpec, positioning_state  # noqa: E402
from records import SCENARIO_STATE, publish_one  # noqa: E402
from scenarios import ScenarioSpec, scenario_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {
    "EURUSD": ("EUR_FX", "cftc_cot_eurfx_history", "mt5_eurusd_d1_long"),
    "XAUUSD": ("GOLD", "cftc_cot_gold_history", "mt5_xauusd_d1"),
}


def load_records(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def describe(pair, state):
    if not state["available"]:
        print(f"  {pair}: unavailable — {state.get('reason')}")
        return
    context = state["context"]
    print(
        f"  {pair}: {state['observations']} bars ({state['period'][0]} -> {state['period'][1]}) | "
        f"close {state['reference']['close']} | regime {context['regime']['regime']} | "
        f"state {context['timeframe']['labels']}"
    )
    vol = context["volatility"]
    print(
        f"        vol {vol['short_vol']}% ({vol['short_window']}d) / {vol['long_vol']}% "
        f"({vol['long_window']}d) {vol['regime']} | jumps {vol['jumps']['count']} "
        f"({vol['jumps']['per_year']}/yr, {vol['jumps']['share_of_variance']:.1%} var)"
    )
    positioning = context["positioning"]
    if positioning.get("available"):
        print(
            f"        crowding {positioning['label']} {positioning['score']:.2f} | "
            f"net {positioning['net_side']} | squeeze {positioning['squeeze_side']} | "
            f"report {positioning['report_date']} (lag {positioning['lag_days']}d)"
        )
    else:
        print(f"        crowding unavailable — {positioning.get('reason')}")
    for name, item in state["horizons"].items():
        if not item.get("available"):
            print(f"    {name}: unavailable — {item.get('reason')}")
            continue
        scale = item["scale"]
        print(
            f"    {name}: {item['days']}d scale ±{scale['scale_pct']:.2f}% "
            f"({scale['vol_basis']} vol {scale['annualised_vol_pct']:.2f}%) | "
            f"pool n={item['pool']['n']} eff={item['pool']['effective_n']}"
        )
        for scenario_name in ("base", "upside", "downside", "tail"):
            scenario = item["scenarios"][scenario_name]
            likelihood = scenario["likelihood"]
            band = scenario["return_band_pct"]
            if isinstance(band, list):
                band_text = f"{band[0]:+.2f}..{band[1]:+.2f}%"
            else:
                band_text = f"<= {band['lower'][1]:+.2f}% or >= {band['upper'][0]:+.2f}%"
            conditional = likelihood["conditional_on_regime"]
            cond_text = (
                f"cond {conditional['realized_share']:.3f} (n={conditional['n']})"
                if conditional.get("available")
                else "cond unavailable"
            )
            link = scenario["positioning_link"]
            print(
                f"      {scenario_name:8s} {band_text:24s} | share {likelihood['realized_share']:.3f} "
                f"range [{likelihood['range'][0]:.3f}, {likelihood['range'][1]:.3f}] "
                f"(gauss {likelihood['gaussian_reference']:.3f}) | {cond_text} | "
                f"pos {link.get('relation', 'unavailable')}"
            )
        tail_split = item["scenarios"]["tail"]["likelihood"]["tail_split"]
        print(
            f"      tail split down {tail_split['down_share']:.3f} / up {tail_split['up_share']:.3f}"
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Scenario tree with triggers and likelihood ranges")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = ScenarioSpec()
    for pair, (contract, cot_fixture, bar_fixture) in PAIRS.items():
        day = str(args.date)[:10]
        raw_bars = bars(bar_fixture)
        filtered = [bar for bar in raw_bars if str(bar.get("time", ""))[:10] <= day]
        positioning = positioning_state(contract, load_records(cot_fixture), day, PositioningSpec())
        crowding = crowding_state(pair, positioning, filtered, day, CrowdingSpec())
        state = scenario_state(pair, raw_bars, day, crowding=crowding, spec=spec)
        out = APEX / "06_forecasting" / "08_scenarios" / "scenarios" / pair / f"{day}.json"
        publish_one(state, SCENARIO_STATE, out)
        describe(pair, state)
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
