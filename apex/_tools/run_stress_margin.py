"""Entry point: 08.02 stress, margin and liquidation.

Run from the apex/ workspace root:

    python _tools/run_stress_margin.py --date 2026-12-24
    python _tools/run_stress_margin.py --date 2026-12-24 --instrument XAUUSD --notional 10000
    python _tools/run_stress_margin.py --date 2026-12-24 --account state/account_snapshot.json

Reads (latest record dated on or before --date; missing -> unavailable, never invented):
  01.07 broker cfg   ../../01_integrity/07_instrument_intel/instruments/brokers/exness.json
  07.09 risk limits  ../../07_strategy/09_risk_limits/limits/<date>.json
  06.05 carry crash  ../../06_forecasting/05_carry_premium/carry/<instrument>/<date>.json
  04.06 volatility   ../../04_rates/06_volatility/vol/<instrument>/<date>.json
  07.06 cost model   ../../07_strategy/06_cost_model/cost/<instrument>/<date>.json
  daily bars         ../../tests/fixtures/mt5_eurusd_d1_long.json, mt5_xauusd_d1.json
  account snapshot   state/account_snapshot.json (optional MT5 account_info() capture)
  open positions     state/positions.json (optional MT5 positions_get() capture)

Writes:
  08_risk_execution/02_stress_margin/margin/<date>.json  (apex.risk.margin/v1)
  08_risk_execution/02_stress_margin/stress/<date>.json  (apex.risk.margin/v1)
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from stress_margin import (  # noqa: E402
    INSTRUMENTS,
    StressMarginSpec,
    stress_margin_record,
)
from records import MARGIN_RISK, publish_one  # noqa: E402

COMPONENT = APEX / "08_risk_execution" / "02_stress_margin"

BAR_FIXTURES = {
    "EURUSD": "tests/fixtures/mt5_eurusd_d1_long.json",
    "XAUUSD": "tests/fixtures/mt5_xauusd_d1.json",
}


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _load_optional(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return _read(path)
    except (OSError, ValueError):
        return None


def latest_dated(folder, day, prefix=""):
    """(date, record) of the newest record dated on or before `day`."""
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = []
    for path in sorted(folder.glob(f"{prefix}*.json")):
        if path.stem <= day:
            dated.append((path.stem, path))
    if not dated:
        return None, None
    stem, path = dated[-1]
    try:
        return stem, _read(path)
    except (OSError, ValueError):
        return stem, None


def load_broker():
    return _load_optional(
        APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
    )


def load_per_instrument(relative_folder, instruments, day):
    out = {}
    for instrument in instruments:
        _, record = latest_dated(APEX / relative_folder / instrument, day)
        out[instrument] = record
    return out


def load_bars(instruments):
    out = {}
    for instrument in instruments:
        rel = BAR_FIXTURES.get(instrument)
        if not rel:
            continue
        path = APEX / rel
        if not path.exists():
            continue
        try:
            payload = _read(path)
        except (OSError, ValueError):
            continue
        rows = payload.get("bars") if isinstance(payload, dict) else payload
        if isinstance(rows, list):
            out[instrument] = {"source": rel, "bars": rows}
    return out


def describe(record, margin_path, stress_path, out_dir):
    print(
        f"{record['as_of']}: status {record['status']} | available {record['available']} | "
        f"equity {record['account']['equity']} | margin_level {record['margin_level_pct']}"
    )
    print(f"  reason: {record['reason']}")
    cfg = record["broker_config"]
    print(
        f"  broker: {cfg.get('broker')} | leverage {cfg.get('leverage')} | "
        f"account_currency {cfg.get('account_currency')} | valid {cfg.get('valid')} | "
        f"missing {cfg.get('missing_fields')}"
    )
    for instrument in record["instruments"]:
        row = record["margin_schedule"].get(instrument) or {}
        print(
            f"  margin_schedule {instrument}: {row.get('broker_symbol')} | contract_size {row.get('contract_size')} | "
            f"margin_rate_pct {row.get('margin_rate_pct')} ({row.get('margin_rate_basis')}) | "
            f"stop_out {row.get('stop_out_level_pct')} | margin_call {row.get('margin_call_level_pct')}"
        )
    liq = record["liquidation"]
    print(
        f"  liquidation: available {liq['available']} | basis {liq['basis']} | "
        f"stop_out_level_pct {liq['stop_out_level_pct']} | distance_pct {liq['distance_pct']} | "
        f"distance_notional {liq['distance_notional']}"
    )
    print(f"    reason: {liq.get('reason')}")
    for scenario in record["stress"]["scenarios"]:
        print(
            f"  stress {scenario['name']} ({scenario['horizon_days']}d): "
            f"{scenario['per_instrument_pct']} | basis {scenario['basis']}"
        )
    rev = record["stress"]["reverse_stress"]
    print(f"  reverse_stress drawdown_limit_pct {rev['drawdown_limit_pct']} | equity_available {rev['equity_available']}")
    for instrument in record["instruments"]:
        rows = rev["by_instrument"].get(instrument) or {}
        compact = {
            name: {
                "loss_pct": row["loss_pct"],
                "max_notional_pct_equity": row["max_notional_pct_equity"],
            }
            for name, row in rows.items()
        }
        print(f"    {instrument}: {compact}")
    print("  alerts:")
    for row in record["stress"]["alerts"]:
        print(f"    {row['name']}: {row['status']} | value {row['value']} | threshold {row['threshold']} | {row['detail']}")
    if isinstance(record.get("forecast"), dict):
        fc = record["forecast"]
        print(
            f"  forecast {fc['instrument']} notional {fc['notional']}: available {fc['available']} | "
            f"required_margin {fc['required_margin']} | rate {fc['margin_rate_pct']}% | "
            f"utilization_after {fc['utilization_pct_after']} | reason {fc['reason']}"
        )
    print(f"  written {margin_path}")
    print(f"  written {stress_path}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="08.02 stress, margin and liquidation")
    ap.add_argument("--date", default=_date.today().isoformat(), help="data date")
    ap.add_argument("--now", default=None, help="evaluation timestamp for account freshness (default <date>T23:59:59Z)")
    ap.add_argument("--account", default=None, help="optional account snapshot JSON path")
    ap.add_argument("--positions", default=None, help="optional open positions JSON path")
    ap.add_argument("--instrument", default=None, help="instrument for margin forecast")
    ap.add_argument("--notional", type=float, default=None, help="order notional (account currency) for margin forecast")
    ap.add_argument("--lots", type=float, default=None, help="order lots (with --price) for margin forecast")
    ap.add_argument("--price", type=float, default=None, help="instrument price for lots -> notional forecast")
    ap.add_argument("--out-dir", default=None, help="override output folder (default component folder)")
    args = ap.parse_args(argv)

    now = args.now or f"{args.date}T23:59:59Z"
    instruments = INSTRUMENTS
    spec = StressMarginSpec()

    broker = load_broker()
    _, limits = latest_dated(APEX / "07_strategy" / "09_risk_limits" / "limits", args.date)
    carry = load_per_instrument(Path("06_forecasting") / "05_carry_premium" / "carry", instruments, args.date)
    vol = load_per_instrument(Path("04_rates") / "06_volatility" / "vol", instruments, args.date)
    cost = load_per_instrument(Path("07_strategy") / "06_cost_model" / "cost", instruments, args.date)
    bars = load_bars(instruments)

    account_path = Path(args.account) if args.account else COMPONENT / "state" / "account_snapshot.json"
    positions_path = Path(args.positions) if args.positions else COMPONENT / "state" / "positions.json"
    account = _load_optional(account_path)
    positions = _load_optional(positions_path)

    forecast = None
    if args.instrument or args.notional is not None or args.lots is not None:
        forecast = {
            "instrument": args.instrument,
            "notional": args.notional,
            "lots": args.lots,
            "price": args.price,
        }

    record = stress_margin_record(
        as_of=args.date,
        broker_config=broker,
        limits=limits,
        carry_records=carry,
        vol_records=vol,
        cost_records=cost,
        bars=bars,
        account=account,
        positions=positions,
        instruments=instruments,
        spec=spec,
        now=now,
        forecast=forecast,
    )

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    margin_path = out_dir / "margin" / f"{args.date}.json"
    stress_path = out_dir / "stress" / f"{args.date}.json"
    publish_one(record, MARGIN_RISK, margin_path)
    publish_one(record, MARGIN_RISK, stress_path)

    describe(record, margin_path, stress_path, out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
