"""Entry point: causal channel checklist per pair.

Run from the apex/ workspace root:

    python _tools/run_mechanism.py --date 2026-12-24

Paanch channels — rate differential, real yield, risk appetite, dollar funding,
positioning — har ek ka evidence level (measured / contradicted / theoretical /
untested) aur falsification test. Upstream records (curve, funding, risk, crowding)
sirf current reading ke liye padhe jate hain, aur `upstream` mein unka status likha
jata hai.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))
sys.path.insert(0, str(APEX / "04_rates" / "09_risk_appetite"))

from records import MECHANISM_STATE, publish_one  # noqa: E402
from risk_appetite import parse_fred  # noqa: E402
from mechanism import MechanismSpec, mechanism_state  # noqa: E402

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {
    "EURUSD": {"bars": "mt5_eurusd_d1_long", "cot": "cftc_cot_eurfx_history"},
    "XAUUSD": {"bars": "mt5_xauusd_d1", "cot": "cftc_cot_gold_history"},
}


def fred(name):
    return parse_fred(json.loads((FIXTURES / f"fred_{name}.json").read_text(encoding="utf-8")))


def ecb_monthly(name):
    lines = (FIXTURES / f"{name}.csv").read_text(encoding="utf-8").splitlines()
    reader = csv.reader(lines)
    header = [cell.strip() for cell in next(reader)]
    period_idx = header.index("TIME_PERIOD")
    value_idx = header.index("OBS_VALUE")
    by_day = {}
    for row in reader:
        if len(row) <= max(period_idx, value_idx):
            continue
        try:
            day = row[period_idx].strip()
            value = float(row[value_idx].strip())
        except ValueError:
            continue
        by_day[day] = value
    closes = {}
    for day in sorted(by_day):
        closes[day[:7]] = by_day[day]
    return sorted(closes.items())


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def cot_records(fixture):
    document = json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    return document.get("observations", [])


def latest_record(folder, as_of):
    if not folder.exists():
        return None
    candidates = sorted(path for path in folder.glob("*.json") if path.stem <= as_of)
    if not candidates:
        return None
    return json.loads(candidates[-1].read_text(encoding="utf-8"))


def series():
    return {
        "real_yield": fred("dfii10_monthly"),
        "us_10y": fred("dgs10_monthly"),
        "eur_10y": ecb_monthly("ecb_10y"),
        "vix": fred("vix"),
        "sp500": fred("sp500"),
        "dxy": fred("dxy"),
        "sofr": fred("sofr"),
        "policy_rate": fred("fedfunds"),
    }


def context(pair, as_of):
    return {
        "curve_usd": latest_record(APEX / "04_rates" / "01_yield_curve" / "curve" / "USD", as_of),
        "curve_eur": latest_record(APEX / "04_rates" / "01_yield_curve" / "curve" / "EUR", as_of),
        "funding": latest_record(APEX / "04_rates" / "08_dollar_funding" / "funding", as_of),
        "risk": latest_record(APEX / "04_rates" / "09_risk_appetite" / "risk", as_of),
        "cross_asset": latest_record(APEX / "04_rates" / "07_cross_asset" / "dependency" / "EURUSD", as_of),
        "crowding": latest_record(APEX / "05_positioning" / "10_crowding" / "crowding" / pair, as_of),
    }


def test_digest(channel):
    parts = []
    for test in channel["tests"]:
        if test.get("correlation") is not None:
            parts.append(f"{test['name']} r {test['correlation']:+.3f} n={test['n']} ({test['verdict']})")
        else:
            parts.append(f"{test['name']} n={test['n']} ({test['verdict']})")
    return "; ".join(parts) if parts else "no tests"


def describe(pair, state):
    if not state["available"]:
        print(f"  {pair}: unavailable — {state['reason']}")
        return
    print(
        f"  {pair} as of {state['as_of']} | {state['observations']} months through {state['data_through']} | "
        f"causal {state['causal']}"
    )
    for name, channel in state["channels"].items():
        current = channel["current"]
        reading = (
            f"{current['direction']:9s} ({current.get('period')})"
            if current.get("available")
            else f"unavailable ({current.get('reason')})"
        )
        print(
            f"    {name:18s} {channel['evidence_level']:12s} {reading:34s} | "
            f"{test_digest(channel)}"
        )
        print(f"      -> {channel['evidence_reason']}")
        falsification = channel["falsification"]
        print(f"      falsification [{falsification['status']}]: {falsification['claim']}")
    summary = state["summary"]
    print(f"    levels: {summary['levels']}")
    print(
        f"    falsification: {summary['falsification']['falsified']} of "
        f"{summary['falsification']['tested']} tested (rate {summary['falsification']['rate']})"
    )
    print(f"    directional (measured only): {summary['directional_measured']}")
    print(f"    directional (theory, all): {summary['directional_theory']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Causal channel checklist")
    ap.add_argument("--date", default="2026-12-24")
    args = ap.parse_args(argv)

    spec = MechanismSpec()
    data = series()
    for pair, sources in PAIRS.items():
        state = mechanism_state(
            pair,
            bars(sources["bars"]),
            args.date,
            series=data,
            cot=cot_records(sources["cot"]),
            context=context(pair, args.date),
            spec=spec,
        )
        out = APEX / "06_forecasting" / "07_mechanism" / "mechanism" / pair / f"{args.date}.json"
        publish_one(state, MECHANISM_STATE, out)
        describe(pair, state)
        print(f"        written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
