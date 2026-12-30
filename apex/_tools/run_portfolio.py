"""Entry point: portfolio construction — exposure accounting aur portfolio target.

Run from the apex/ workspace root:

    python _tools/run_portfolio.py --date 2026-12-24

Reads (all latest dated on or before --date):
  07.07 sizing      sizing/<instrument>/<date>.json        (optional, contract)
  07.09 limits      limits/<date>.json                     (optional, binding verdict)
  06 cost model     cost/<instrument>/<date>.json
  07.04 library     library/index.json (+ specs)
  05.09 spillover   spillover/<date>.json                  (cluster links)
  04.07 dependency  dependency/<instrument>/<date>.json    (context)
  06.06 strength    strength/<date>.json                   (context, no tilt)
  06.02 regime      regime/<instrument>/<date>.json        (context)
  04.09 risk        risk/<date>.json                       (context)
  01.07 registry    instruments/registry.json              (currency legs)

Writes: 07_strategy/08_portfolio_construction/portfolio/<date>.json
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from portfolio_construction import (  # noqa: E402
    PortfolioSpec,
    legs_from_registry,
    portfolio_state,
)
from records import PORTFOLIO_TARGET, publish_one  # noqa: E402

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


def load_library():
    folder = APEX / "07_strategy" / "04_strategy_library" / "library"
    index_path = folder / "index.json"
    if not index_path.exists():
        return None
    specs = {}
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json":
            continue
        record = _read(path)
        specs[record.get("id") or path.stem] = record
    return {"index": _read(index_path), "specs": specs}


def load_sources(day):
    sources = {
        "sizing": {},
        "costs": {},
        "cross_asset": {},
        "regime": {},
    }
    for instrument in INSTRUMENTS:
        _, sources["sizing"][instrument] = latest_dated(
            APEX / "07_strategy" / "07_position_sizing" / "sizing" / instrument, day
        )
        _, sources["costs"][instrument] = latest_dated(
            APEX / "07_strategy" / "06_cost_model" / "cost" / instrument, day
        )
        _, sources["cross_asset"][instrument] = latest_dated(
            APEX / "04_rates" / "07_cross_asset" / "dependency" / instrument, day
        )
        _, sources["regime"][instrument] = latest_dated(
            APEX / "06_forecasting" / "02_market_regime" / "regime" / instrument, day
        )
    _, sources["limits"] = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", day)
    _, sources["strength"] = latest_dated(
        APEX / "06_forecasting" / "06_currency_strength" / "strength", day
    )
    _, sources["spillover"] = latest_dated(
        APEX / "05_positioning" / "09_contagion_spillover" / "spillover", day
    )
    _, sources["risk_appetite"] = latest_dated(APEX / "04_rates" / "09_risk_appetite" / "risk", day)
    sources["library"] = load_library()
    registry_path = APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "registry.json"
    registry = _read(registry_path) if registry_path.exists() else {}
    sources["legs"] = legs_from_registry(registry, INSTRUMENTS)
    return sources


def describe(state):
    print(
        f"  {state['as_of']}: status {state['status']} | empty {state['empty']} | "
        f"targets {len(state['targets'])} | excluded {len(state['excluded'])} | "
        f"unit {state['exposure_unit']} | data_through {state['data_through']}"
    )
    print(f"    reason: {state['reason']}")
    exp = state["exposures"]
    print(
        f"    gross {exp['gross']} | net {exp['net']} | long {exp['long']} | short {exp['short']}"
    )
    for ccy, row in exp["by_currency"].items():
        print(
            f"      {ccy} ({row['kind']}): gross {row['gross']} net {row['net']} "
            f"instruments {row['instruments']}"
        )
    for cid, row in exp["by_cluster"].items():
        print(
            f"      {cid} {row['members']} gross {row['gross']} net {row['net']} "
            f"basis {row['basis']}"
        )
    for entry in state["excluded"]:
        print(
            f"      excluded {entry['instrument']} {entry['horizon']} {entry['direction']} "
            f"[{entry['stage']}] {entry['reason']} — {entry['detail']}"
        )
    ctx = state["context"]
    strength = ctx["currency_strength"]
    print(
        f"    currency_strength: available {strength.get('available')} "
        f"cross_section {strength.get('cross_section')} tilt {strength.get('tilt_applied')}"
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Portfolio construction — exposure accounting + target")
    ap.add_argument("--date", default="2026-12-24")
    args = ap.parse_args(argv)

    spec = PortfolioSpec()
    sources = load_sources(args.date)
    state = portfolio_state(
        args.date,
        sizing=sources["sizing"],
        limits=sources["limits"],
        costs=sources["costs"],
        library=sources["library"],
        legs=sources["legs"],
        spillover=sources["spillover"],
        cross_asset=sources["cross_asset"],
        strength=sources["strength"],
        regime=sources["regime"],
        risk_appetite=sources["risk_appetite"],
        spec=spec,
    )
    out = (
        APEX
        / "07_strategy"
        / "08_portfolio_construction"
        / "portfolio"
        / f"{args.date}.json"
    )
    publish_one(state, PORTFOLIO_TARGET, out)
    describe(state)
    print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
