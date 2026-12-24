"""Entry point: transaction cost model (spread + slippage + carry) aur breakeven edge.

Run from the apex/ workspace root:

    python _tools/run_cost.py --date 2026-12-20

Per instrument: spread (observed ya conservative default), slippage (02.08 ka curve
jahan ho), commission (koi record nahi), carry (04.03 ka broker swap) aur har horizon
(1w / 1m / 3m) par long/short ka round-trip cost aur min edge.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from cost_model import CostSpec, cost_state  # noqa: E402
from records import COST_MODEL, publish_one  # noqa: E402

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
        spread_day, spread_record = latest_dated(
            APEX / "02_microstructure" / "05_spread_state" / "spread" / instrument, day
        )
        impact_path = APEX / "02_microstructure" / "08_market_impact" / "curves" / f"{instrument}.json"
        forward_day, forward_record = latest_dated(
            APEX / "04_rates" / "03_fx_forward" / "forward" / instrument, day
        )
        sources[instrument] = {
            "spread": {"date": spread_day, "record": spread_record} if spread_record else None,
            "impact": _read(impact_path) if impact_path.exists() else None,
            "forward": forward_record,
        }
    return sources


def describe(instrument, state):
    if not state["available"]:
        print(f"  {instrument}: unavailable — {state.get('reason')}")
        return
    comp = state["components"]
    spread = comp["spread"]
    slip = comp["slippage"]
    carry = comp["carry"]
    print(
        f"  {instrument}: spread {spread['bps']:.3f} bps"
        f"{' (estimated)' if spread['estimated'] else ''}"
        f"{' thin' if spread['thin_evidence'] else ''} | "
        f"slippage {slip['slippage_bps']:.3f} bps [{slip['model']}]"
        f"{' (estimated)' if slip['estimated'] else ''} | "
        f"commission {comp['commission']['bps']:.3f} (estimated)"
    )
    print(
        f"    carry/night long {carry['per_night_bps']['long']:+.3f} bps, "
        f"short {carry['per_night_bps']['short']:+.3f} bps"
        f" [{carry.get('verdict')}]"
    )
    for name, item in state["horizons"].items():
        for side in ("long", "short"):
            cell = item["sides"][side]
            print(
                f"    {name} {side:5s} nights {item['nights']:5.1f}: spread {cell['spread_bps']:.3f} "
                f"+ slip {cell['slippage_bps']:.3f} + comm {cell['commission_bps']:.3f} "
                f"+ carry {cell['carry_bps']:.3f} = {cell['round_trip_bps']:.3f} bps | "
                f"min edge {cell['min_edge_bps']:.3f}"
            )
    cap = state["capacity"]
    if cap.get("available"):
        edges = ", ".join(f"{k}bp->{v}" for k, v in cap["max_participation_by_edge_bps"].items())
        print(
            f"    capacity: spread dominates below {cap['spread_dominance_participation']} participation | "
            f"max participation {edges}"
        )
    else:
        print(f"    capacity: unavailable — {cap.get('reason')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Transaction cost model + breakeven edge")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = CostSpec()
    sources = load_sources(args.date)
    for instrument in INSTRUMENTS:
        state = cost_state(
            instrument,
            args.date,
            spread=sources[instrument]["spread"],
            impact=sources[instrument]["impact"],
            forward=sources[instrument]["forward"],
            spec=spec,
        )
        out = APEX / "07_strategy" / "06_cost_model" / "cost" / instrument / f"{args.date}.json"
        publish_one(state, COST_MODEL, out)
        describe(instrument, state)
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
