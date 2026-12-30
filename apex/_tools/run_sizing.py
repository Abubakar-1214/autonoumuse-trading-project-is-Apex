"""Entry point: position sizing from the calibrated 06.09 distribution + 07.06 cost.

Run from the apex/ workspace root:

    python _tools/run_sizing.py --date 2026-12-20

Per instrument: forecast distribution stats, gross edge (distribution mean) per side,
07.06 round-trip / min edge, net edge, fractional Kelly vs vol target, route factor,
uncertainty shrink, carry tail, and the resulting risk_pct / notional_pct / lots.
Equity is unavailable (Layer 08), so lots are reported unavailable and size is % of equity.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from position_sizing import SizingSpec, sizing_state  # noqa: E402
from records import POSITION_SIZING_STATE, publish_one  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def latest_dated(folder, day):
    """(date, record) of the newest record dated on or before `day`."""
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob("*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    return stem, _read(path)


def load_sources(day):
    sources = {}
    for instrument in INSTRUMENTS:
        sources[instrument] = {
            "forecast": latest_dated(
                APEX / "06_forecasting" / "09_calibration" / "forecast" / instrument, day
            )[1],
            "cost": latest_dated(
                APEX / "07_strategy" / "06_cost_model" / "cost" / instrument, day
            )[1],
            "carry": latest_dated(
                APEX / "06_forecasting" / "05_carry_premium" / "carry" / instrument, day
            )[1],
            "abstention": latest_dated(
                APEX / "06_forecasting" / "10_abstention" / "uncertainty" / instrument, day
            )[1],
            "routing": latest_dated(
                APEX / "07_strategy" / "05_regime_routing" / "routing" / instrument, day
            )[1],
        }
    library_path = APEX / "07_strategy" / "04_strategy_library" / "library" / "index.json"
    library = _read(library_path) if library_path.exists() else None
    broker_path = APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
    broker = _read(broker_path) if broker_path.exists() else {}
    return sources, library, broker


def describe(instrument, state):
    if not state["available"]:
        print(f"  {instrument}: unavailable — {state.get('reason')}")
        return
    print(f"  {instrument}: result {state['result']} | {state['reason']}")
    for horizon, block in state["horizons"].items():
        edge = block["edge"]
        if edge.get("available"):
            print(
                f"    {horizon}: side {block['side']} | dist mean {block['distribution']['mean_pct']:+.4f}% "
                f"sigma {block['distribution']['sigma_pct']:.4f}% | gross {edge['gross_edge_bps']:+.2f} bps "
                f"− cost {edge['round_trip_bps']:.4f} = net {edge['net_edge_bps']:+.2f} "
                f"(min edge {edge['min_edge_bps']:.4f}) | stop {block['stop_bps']:.2f} bps | "
                f"kelly {block['kelly']['fractional_kelly']:.4f} -> risk {block['kelly']['risk_pct']:.4f}% | "
                f"vol-target risk {block['vol_target']['risk_pct']:.4f}% | cap {block['cap']['risk_before_factors_pct']:.4f}% "
                f"[{block['cap']['binding']}]"
            )
        else:
            print(f"    {horizon}: edge unavailable — {edge.get('reason')}")
        print(
            f"        skill {block['calibration']['skill_vs_random_walk']} | "
            f"abstention {block['abstention']['decision']} (uncertainty {block['abstention']['score']}) | "
            f"route {block['routing']['route']} x{block['routing']['factor']} | "
            f"carry_tail x{block['factors']['carry_tail']} | decision {block['decision']} "
            f"risk {block['risk_pct']:.4f}% notional {block['notional_pct']:.4f}% | lots {block['lots'].get('value')}"
        )
        for breach in block["gate"]["reasons"]:
            print(f"        gate: {breach['scope']}.{breach['rule']} value={breach.get('value')} threshold={breach.get('threshold')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Position sizing + risk budget from the calibrated forecast")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = SizingSpec()
    sources, library, broker = load_sources(args.date)
    for instrument in INSTRUMENTS:
        src = sources[instrument]
        symbol = ((broker or {}).get("symbols") or {}).get(instrument)
        state = sizing_state(
            instrument,
            args.date,
            forecast=src["forecast"],
            cost=src["cost"],
            carry=src["carry"],
            abstention=src["abstention"],
            routing=src["routing"],
            library=library,
            spec=spec,
            equity=None,
            price=None,
            broker=symbol,
        )
        out = APEX / "07_strategy" / "07_position_sizing" / "sizing" / instrument / f"{args.date}.json"
        publish_one(state, POSITION_SIZING_STATE, out)
        describe(instrument, state)
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
