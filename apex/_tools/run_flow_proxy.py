"""Entry point: institutional flow proxy.

Run from the apex/ workspace root:

    python _tools/run_flow_proxy.py --date 2026-12-19

COT net position ke 4-hafte change ko contract size aur price se USD notional mein badalta
hai. Yeh proxy hai — record yeh khud likhta hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from institutional_flow import FlowSpec, flow_state  # noqa: E402
from records import FLOW_STATE, publish_one  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
CONTRACTS = {
    "EUR_FX": ("cftc_cot_eurfx_history", "mt5_eurusd_d1_long"),
    "GOLD": ("cftc_cot_gold_history", "mt5_xauusd_d1"),
}


def load(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document["observations"] if isinstance(document, dict) else document


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Institutional flow proxy")
    ap.add_argument("--date", default="2026-12-19")
    args = ap.parse_args(argv)

    spec = FlowSpec()
    for contract, (cot_fixture, bar_fixture) in CONTRACTS.items():
        state = flow_state(contract, load(cot_fixture), bars(bar_fixture), args.date, spec)
        out = APEX / "05_positioning" / "02_institutional_flow" / "flows" / contract / f"{args.date}.json"
        publish_one(state, FLOW_STATE, out)

        if not state["available"]:
            print(f"  {contract}: unavailable — {state['reason']}")
            continue
        print(f"  {contract}: {state['weeks']} weeks {state['period']} | spec {state['contract_spec']['label']}")
        for row in state["categories"]:
            print(
                f"    {row['category']:16s} {row['label']:9s} {row['change_contracts']:+7d} contracts "
                f"({row['change_weeks']}w) = {row['notional_usd']:>15,.0f} USD @ {row['price_used']}"
            )
        print(f"    institutional net notional: {state['institutional_net_notional_usd']:,.0f} USD")
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
