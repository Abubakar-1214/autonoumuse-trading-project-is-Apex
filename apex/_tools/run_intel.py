"""Entry point: load instruments and print the numbers traders actually need.

Run from the apex/ workspace root:

    python _tools/run_intel.py
    python _tools/run_intel.py --account-currency EUR --risk 250 --stop-pips 20 \\
        --prices EURUSD=1.0850,GBPUSD=1.2710,USDJPY=150.20,EURJPY=163.10,USDCHF=0.8790

Every number here comes from an instrument spec plus a rate. Nothing is a
constant that "usually works".
"""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "07_instrument_intel"))

from instruments import (
    RateBook,
    convert,
    known_answer_checks,
    make_instrument,
    pip_value,
    position_size,
    quantize,
)

DEFAULT_PRICES = {
    "EURUSD": "1.0850",
    "GBPUSD": "1.2710",
    "AUDUSD": "0.6520",
    "USDJPY": "150.20",
    "EURJPY": "163.10",
    "USDCHF": "0.8790",
}


def load_registry(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_prices(text):
    if not text:
        return dict(DEFAULT_PRICES)
    prices = {}
    for pair in text.split(","):
        symbol, _, value = pair.partition("=")
        if symbol and value:
            prices[symbol.strip().upper()] = value.strip()
    return prices


def main(argv=None):
    ap = argparse.ArgumentParser(description="Instrument calculators")
    ap.add_argument("--registry", type=Path, default=None)
    ap.add_argument("--prices", default=None, help="EURUSD=1.0850,USDJPY=150.20")
    ap.add_argument("--account-currency", default=None)
    ap.add_argument("--lots", default="1")
    ap.add_argument("--risk", default="100")
    ap.add_argument("--stop-pips", default="20")
    args = ap.parse_args(argv)

    registry_path = args.registry or (
        APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "registry.json"
    )
    registry = load_registry(registry_path)
    account = (args.account_currency or registry.get("account_currency") or "USD").upper()
    rates = RateBook(parse_prices(args.prices))

    rows = []
    for spec in registry["instruments"]:
        instrument = make_instrument(
            spec["symbol"],
            spec["base"],
            spec["quote"],
            contract_size=Decimal(spec["contract_size"]),
            source=spec.get("source", "convention"),
        )
        try:
            per_pip = pip_value(instrument, args.lots, account, rates)
            price = rates.get(instrument.symbol)
            lots = position_size(instrument, args.risk, args.stop_pips, account, rates)
        except Exception as exc:  # noqa: BLE001 - report, do not hide the pair
            rows.append({"symbol": instrument.symbol, "error": str(exc)})
            continue

        rows.append(
            {
                "symbol": instrument.symbol,
                "base": instrument.base,
                "quote": instrument.quote,
                "price": str(quantize(price, "0.00001")),
                "pip_size": str(instrument.pip_size),
                "contract_size": str(instrument.contract_size),
                "pip_value_account": str(quantize(per_pip, "0.0001")),
                "lots_for_risk": str(quantize(lots, "0.0001")),
            }
        )

    report = {
        "account_currency": account,
        "lots": args.lots,
        "risk_amount": args.risk,
        "stop_pips": args.stop_pips,
        "instruments": rows,
        "known_answer_checks": known_answer_checks(rates, account),
        "account_value_of_1000_quote_eur": str(
            quantize(convert(1000, "EUR", account, rates), "0.01")
        ),
    }
    print(json.dumps(report, indent=2))
    failed = [c for c in report["known_answer_checks"] if not c["ok"]]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
