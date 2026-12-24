"""Broker override tests: what the MT5 terminal actually reported.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

These pin the facts measured from the local Exness terminal on 2026-12-13. If a
broker changes a contract size or a digit count, a position size changes with
it, so the numbers are asserted rather than assumed.
"""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "_tools"))
sys.path.insert(0, str(ROOT / "01_integrity" / "07_instrument_intel"))

import apexpath

apexpath.bootstrap(ROOT)

from instruments import (
    RateBook,
    make_from_symbol,
    make_instrument,
    pip_size_for,
    pip_value,
    position_size,
)

BROKER_FILE = (
    ROOT / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
)


class TestMetalsAreNotCurrencyPairs(unittest.TestCase):
    def test_gold_pip_is_one_cent_not_a_fraction_of_a_cent(self):
        self.assertEqual(pip_size_for("USD", "XAU"), Decimal("0.01"))

    def test_a_currency_pair_still_uses_four_decimals(self):
        self.assertEqual(pip_size_for("USD", "EUR"), Decimal("0.0001"))

    def test_jpy_pair_is_unaffected_by_the_metal_rule(self):
        self.assertEqual(pip_size_for("JPY", "USD"), Decimal("0.01"))

    def test_gold_lot_is_one_hundred_ounces(self):
        gold = make_from_symbol("XAUUSD")
        self.assertEqual(gold.base, "XAU")
        self.assertEqual(gold.pip_size, Decimal("0.01"))
        self.assertEqual(gold.contract_size, Decimal("100"))

    def test_one_gold_lot_moves_one_dollar_per_pip(self):
        gold = make_from_symbol("XAUUSD")
        value = pip_value(gold, 1, "USD", RateBook({}))
        self.assertEqual(value, Decimal("1.00"))

    def test_gold_position_sizing_uses_ounces_not_units(self):
        gold = make_from_symbol("XAUUSD")
        lots = position_size(gold, 100, 20, "USD", RateBook({}))
        self.assertEqual(lots, Decimal("5"))

    def test_unknown_metal_falls_back_to_the_quote_rule(self):
        self.assertEqual(pip_size_for("USD", "ZZZ"), Decimal("0.0001"))


class TestBrokerFile(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads(BROKER_FILE.read_text(encoding="utf-8"))

    def test_broker_symbols_carry_the_suffix(self):
        self.assertEqual(self.doc["symbols"]["XAUUSD"]["broker_symbol"], "XAUUSDm")

    def test_gold_contract_matches_what_the_terminal_reported(self):
        gold = self.doc["symbols"]["XAUUSD"]
        self.assertEqual(gold["contract_size"], "100")
        self.assertEqual(gold["digits"], 3)
        self.assertEqual(gold["point"], "0.001")

    def test_a_pip_is_ten_points_on_a_five_digit_pair(self):
        eurusd = self.doc["symbols"]["EURUSD"]
        point = Decimal(eurusd["point"])
        pip = Decimal("0.0001")
        self.assertEqual(pip / point, Decimal("10"))

    def test_gold_block_agrees_with_the_calculator(self):
        gold = make_from_symbol("XAUUSD")
        spec = self.doc["symbols"]["XAUUSD"]
        self.assertEqual(gold.contract_size, Decimal(spec["contract_size"]))
        self.assertEqual(gold.pip_size, Decimal("0.01"))

    def test_broker_definition_overrides_the_registry(self):
        spec = self.doc["symbols"]["XAUUSD"]
        instrument = make_instrument(
            spec["broker_symbol"],
            spec["base"],
            spec["quote"],
            contract_size=Decimal(spec["contract_size"]),
            tick_size=Decimal(spec["point"]),
            source="broker_sheet",
        )
        self.assertEqual(instrument.symbol, "XAUUSDm")
        self.assertEqual(instrument.tick_size, Decimal("0.001"))
        self.assertEqual(instrument.source, "broker_sheet")


if __name__ == "__main__":
    unittest.main()
