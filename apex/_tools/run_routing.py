"""Entry point: regime, horizon aur change-point routing.

Run from the apex/ workspace root:

    python _tools/run_routing.py --date 2026-12-20

Per instrument: 06.02 regime state, 06.03 change-point report, 06.01 horizon states,
06.09 calibration by_regime cells, aur 07.02 validation records (strategy candidates)
→ `07_strategy/05_regime_routing/routing/<instrument>/<date>.json`.
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import ROUTING_RECORD, publish_one  # noqa: E402
from regime_routing import RoutingSpec, routing_state  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")
VALIDATION = APEX / "07_strategy" / "02_research_protocol" / "validation"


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


def load_instrument_sources(instrument, day):
    root = APEX / "06_forecasting"
    _, regime = latest_dated(root / "02_market_regime" / "regime" / instrument, day)
    _, changepoint = latest_dated(root / "03_change_point" / "changepoint" / instrument, day)
    _, horizons = latest_dated(root / "01_multi_timeframe" / "state" / instrument, day)
    _, calibration = latest_dated(root / "09_calibration" / "forecast" / instrument, day)
    return {
        "regime": regime,
        "changepoint": changepoint,
        "horizons": horizons,
        "calibration": calibration,
    }


def load_strategies(day):
    """Latest validation record per hypothesis (07.02), dated on or before `day`."""
    records = []
    if not VALIDATION.exists():
        return records
    for folder in sorted(VALIDATION.iterdir()):
        if not folder.is_dir():
            continue
        _, record = latest_dated(folder, day)
        if record:
            records.append(record)
    return records


def describe(instrument, state):
    if not state["available"]:
        print(f"  {instrument}: unavailable — {state.get('reason')}")
        return
    regime = state["regime"]
    cp = state["changepoint"]
    horizons = state["horizons"]
    summary = state["summary"]
    print(
        f"  {instrument}: regime {regime['label']} "
        f"(trend={regime['trend']}, vol={regime['vol_regime']}, "
        f"transition_alert={regime['transition_alert']}, "
        f"last change {regime['last_change_bars_ago']} bars ago)"
    )
    print(
        f"    changepoint: {cp['break_state']} (active={cp['active']}, "
        f"affected_models={cp['affected_models']})"
    )
    if horizons["available"]:
        labels = ", ".join(
            f"{name}:{item['label']}" for name, item in horizons["states"].items()
        )
        print(f"    horizon states: {labels} | conflicts {horizons['conflicts']}")
    else:
        print(f"    horizon states: unavailable — {horizons.get('reason')}")
    print(
        f"    strategies {summary['total']}: active {summary['active']} | "
        f"reduced {summary['reduced']} | off {summary['off']} | "
        f"horizon conflicts {summary['horizon_conflicts']}"
    )
    print(f"    by_reason: {summary['by_reason']}")
    print(f"    regime map cells: {summary['regime_map_cells']}")
    print(f"    evidence sources at current regime: {summary['current_evidence_sources']}")
    for entry in state["strategies"]:
        current = entry["current_regime"]
        score = "n/a" if current.get("score") is None else f"{current['score']:+.4f}"
        print(
            f"      {entry['horizon']:>3s} {entry['strategy_id']:46s} "
            f"{entry['route']:7s} {entry['sizing_factor']:.2f} | "
            f"cell n={current.get('n')} score={score} [{current.get('source')}] "
            f"| verdict {entry['validation']['verdict']} | {', '.join(entry['reasons'])}"
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Regime, horizon and change-point routing")
    ap.add_argument("--date", default="2026-12-20")
    args = ap.parse_args(argv)

    spec = RoutingSpec()
    strategies = load_strategies(args.date)
    for instrument in INSTRUMENTS:
        sources = load_instrument_sources(instrument, args.date)
        state = routing_state(
            instrument,
            args.date,
            regime=sources["regime"],
            changepoint=sources["changepoint"],
            horizons=sources["horizons"],
            calibration=sources["calibration"],
            strategies=strategies,
            spec=spec,
        )
        out = (
            APEX
            / "07_strategy"
            / "05_regime_routing"
            / "routing"
            / instrument
            / f"{args.date}.json"
        )
        publish_one(state, ROUTING_RECORD, out)
        describe(instrument, state)
        print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
