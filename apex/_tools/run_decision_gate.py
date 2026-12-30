"""Entry point: decision gate — final Layer 07 trade intent ya no_trade.

Run from the apex/ workspace root:

    python _tools/run_decision_gate.py --date 2026-12-24

Reads (all latest dated on or before --date):
  06.09 forecast     forecast/<pair>/<date>.json
  06.10 abstention   uncertainty/<pair>/<date>.json
  07.05 routing      routing/<instrument>/<date>.json
  07.06 cost model   cost/<instrument>/<date>.json
  07.07 sizing       sizing/<instrument>/<date>.json
  07.08 portfolio    portfolio/<date>.json
  07.09 limits       limits/<date>.json                   (optional, binding verdict)
  07.04 library      library/index.json

Writes: 07_strategy/10_decision_gate/decision/<instrument>/<date>.json
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from decision_gate import DecisionSpec, decision_state  # noqa: E402
from records import DECISION_INTENT, publish_one  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def latest_dated(folder, day, prefix=""):
    """(date, record) of the newest record dated on or before `day`."""
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob(f"{prefix}*.json")):
        stem = path.stem
        if stem <= day:
            dated.append((stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    return stem, _read(path)


def load_library():
    path = APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json"
    if not path.exists():
        return None
    try:
        return _read(path)
    except (OSError, ValueError):
        return None


def load_sources(day):
    sources = {
        "forecast": {},
        "abstention": {},
        "routing": {},
        "cost": {},
        "sizing": {},
    }
    for instrument in INSTRUMENTS:
        _, sources["forecast"][instrument] = latest_dated(
            APEX / "06_forecasting" / "09_calibration" / "forecast" / instrument, day
        )
        _, sources["abstention"][instrument] = latest_dated(
            APEX / "06_forecasting" / "10_abstention" / "uncertainty" / instrument, day
        )
        _, sources["routing"][instrument] = latest_dated(
            APEX / "07_strategy" / "05_regime_routing" / "routing" / instrument, day
        )
        _, sources["cost"][instrument] = latest_dated(
            APEX / "07_strategy" / "06_cost_model" / "cost" / instrument, day
        )
        _, sources["sizing"][instrument] = latest_dated(
            APEX / "07_strategy" / "07_position_sizing" / "sizing" / instrument, day
        )
    _, sources["portfolio"] = latest_dated(
        APEX / "07_strategy" / "08_portfolio_construction" / "portfolio", day
    )
    _, sources["limits"] = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", day)
    sources["library"] = load_library()
    return sources


def describe(state):
    print(
        f"  {state['as_of']}: decision {state['decision']} | reason {state['reason']} | "
        f"intents {len(state['intents'])} | data_through {state['data_through']}"
    )
    for name, block in state["horizons"].items():
        ev = block["evidence"]
        cal = ev["calibration"]
        edge = ev["edge"]
        routing = ev["routing"]
        abst = ev["abstention"]
        print(
            f"    {name}: {block['action']} | reason {block['reason']} | "
            f"skill {cal['skill_vs_random_walk']} | abstention {abst['decision']} "
            f"(pair {abst['pair_decision']}) | route {routing['route']} x{routing['factor']} | "
            f"edge gross {edge.get('gross_edge_bps')} net {edge.get('net_edge_bps')} "
            f"min {edge.get('min_edge_bps')} passes {edge.get('passes')} | "
            f"breaches {[b['code'] for b in block['reasons']]}"
        )
    for entry in state["reasons"]:
        print(f"    reason {entry['code']} {entry['horizons']}: {entry['detail']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Decision gate — final Layer 07 trade intent")
    ap.add_argument("--date", default="2026-12-24")
    args = ap.parse_args(argv)

    spec = DecisionSpec()
    sources = load_sources(args.date)
    for instrument in INSTRUMENTS:
        state = decision_state(
            instrument,
            args.date,
            forecast=sources["forecast"][instrument],
            abstention=sources["abstention"][instrument],
            routing=sources["routing"][instrument],
            cost=sources["cost"][instrument],
            sizing=sources["sizing"][instrument],
            portfolio=sources["portfolio"],
            limits=sources["limits"],
            library=sources["library"],
            spec=spec,
        )
        out = (
            APEX
            / "07_strategy"
            / "10_decision_gate"
            / "decision"
            / instrument
            / f"{args.date}.json"
        )
        publish_one(state, DECISION_INTENT, out)
        print(f"{instrument}:")
        describe(state)
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
