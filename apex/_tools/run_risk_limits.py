"""Entry point: risk limits aur constraint gate — exposure, correlation, VaR/CVaR verdict.

Run from the apex/ workspace root:

    python _tools/run_risk_limits.py --date 2026-12-24

Reads (latest record dated on or before --date):
  07.08 portfolio    portfolio/<date>.json                     (proposal source)
  04.07 cross-asset  dependency/<instrument>/<date>.json       (stable driver clusters)
  06.05 carry        carry/<instrument>/<date>.json            (crash tail stress)
  06.06 strength     strength/<date>.json                      (context)
  04.06 volatility   vol/<instrument>/<date>.json              (context)
  04.09 risk         risk/<date>.json                          (context)
  01.09 events       events/<yyyy-mm-dd>.jsonl                 (event blackout)
  daily bars         tests/fixtures/mt5_*.json                 (historical VaR/CVaR)
  01.07 registry     instruments/registry.json                 (currency legs)

Account equity / peak / day P&L: unavailable — Layer 08 (Risk, Execution & Trade
Lifecycle) owns the account; drawdown stop and daily loss checks stay `unavailable`.

Writes: 07_strategy/09_risk_limits/limits/<date>.json
"""

import argparse
import json
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from risk_limits import RiskLimitsSpec, RiskPolicy, limits_state  # noqa: E402
from records import RISK_LIMITS, publish_one  # noqa: E402

INSTRUMENTS = ("EURUSD", "XAUUSD")
BARS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}
FIXTURES = APEX / "tests" / "fixtures"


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


def latest_instrument(folder, instrument, day):
    if not folder.exists():
        return None
    dated = []
    for path in sorted(folder.glob("*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None
    return _read(dated[-1][1])


def load_bars():
    bars = {}
    for symbol, name in BARS.items():
        path = FIXTURES / f"{name}.json"
        if path.exists():
            payload = _read(path)
            bars[symbol] = payload.get("bars") if isinstance(payload, dict) else payload
    return bars


def load_events():
    folder = APEX / "01_integrity" / "09_event_news" / "events"
    if not folder.exists():
        return []
    events = []
    for path in sorted(folder.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    return events


def load_sources(day):
    sources = {
        "cross_asset": {},
        "carry": {},
        "volatility": {},
    }
    _, sources["portfolio"] = latest_dated(
        APEX / "07_strategy" / "08_portfolio_construction" / "portfolio", day
    )
    for instrument in INSTRUMENTS:
        sources["cross_asset"][instrument] = latest_instrument(
            APEX / "04_rates" / "07_cross_asset" / "dependency" / instrument, instrument, day
        )
        sources["carry"][instrument] = latest_instrument(
            APEX / "06_forecasting" / "05_carry_premium" / "carry" / instrument, instrument, day
        )
        sources["volatility"][instrument] = latest_instrument(
            APEX / "04_rates" / "06_volatility" / "vol" / instrument, instrument, day
        )
    _, sources["strength"] = latest_dated(
        APEX / "06_forecasting" / "06_currency_strength" / "strength", day
    )
    _, sources["risk_appetite"] = latest_dated(
        APEX / "04_rates" / "09_risk_appetite" / "risk", day
    )
    sources["bars"] = load_bars()
    sources["events"] = load_events()
    registry_path = APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "registry.json"
    registry = _read(registry_path) if registry_path.exists() else {}
    legs = {}
    for symbol in INSTRUMENTS:
        legs[symbol] = {"base": symbol[:3], "quote": symbol[3:]}
    for item in registry.get("instruments") or []:
        symbol = item.get("symbol")
        if symbol in legs and item.get("base") and item.get("quote"):
            legs[symbol] = {"base": item["base"], "quote": item["quote"]}
    sources["legs"] = legs
    return sources


def describe(state):
    print(
        f"  {state['as_of']}: status {state['status']} | available {state['available']} | "
        f"verdicts {len(state['verdicts'])} | data_through {state['data_through']}"
    )
    print(f"    reason: {state['reason']}")
    print(f"    policy {state['policy']['version']} digest {state['policy']['digest']}")
    account = state["account"]
    if account["available"]:
        print(
            f"    account: equity {account['equity']} drawdown {account['drawdown_pct']}% "
            f"(limit {account['drawdown_limit_pct']}%) day_pnl {account['day_pnl_pct']}%"
        )
    else:
        print(f"    account: unavailable — {account['reason']}")
    for symbol, row in state["market_risk"].items():
        base = row["standalone"]
        if base.get("available"):
            print(
                f"    {symbol}: 1d 95% VaR {base['var_1d_pct']}% CVaR {base['cvar_1d_pct']}% "
                f"(n {base['n']}, through {base['as_of']}) | worst 1d {base['worst_day_pct']}% "
                f"5d {base['worst_5day_pct']}% | carry crash stress 5d {row['stress_5d_pct']}%"
            )
        else:
            print(f"    {symbol}: VaR unavailable — {base.get('reason')}")
    for pair, row in state["clusters"]["pairs"].items():
        print(f"    pair {pair}: linked {row['linked']} bases {row['bases']}")
    for entry in state["verdicts"]:
        print(
            f"    verdict {entry['instrument']} {entry['horizon']} {entry['direction']} "
            f"{entry['verdict']} ({entry['notional_requested']} -> {entry['adjusted_notional']}) "
            f"— {entry['reason']}"
        )
    gates = state["gates"]
    print(
        f"    gates: market {gates['market_open']['status']} | "
        f"blackout {gates['event_blackout']['active']} ({gates['event_blackout']['reason']})"
    )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Risk limits — exposure, VaR/CVaR verdict")
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--at", default=None, help="ISO datetime for blackout/market window")
    args = ap.parse_args(argv)

    sources = load_sources(args.date)
    state = limits_state(
        args.date,
        portfolio=sources["portfolio"],
        cross_asset=sources["cross_asset"],
        carry=sources["carry"],
        strength=sources["strength"],
        bars=sources["bars"],
        volatility=sources["volatility"],
        risk_appetite=sources["risk_appetite"],
        events=sources["events"],
        at=args.at,
        legs=sources["legs"],
        account_state=None,
        spec=RiskLimitsSpec(),
        policy=RiskPolicy(),
    )
    out = APEX / "07_strategy" / "09_risk_limits" / "limits" / f"{args.date}.json"
    publish_one(state, RISK_LIMITS, out)
    describe(state)
    print(f"    written {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
