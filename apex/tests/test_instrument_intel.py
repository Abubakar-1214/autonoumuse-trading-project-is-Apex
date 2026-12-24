"""Layer 01 — instrument intelligence tests.

Run from the apex/ workspace root:

    python -m unittest discover -s tests -v

Every expectation here is a known answer, not a snapshot: 1 lot of EURUSD is
10 USD per pip by definition, and a $100 risk with a 20 pip stop is 0.5 lots.
If one of these fails, a position size is wrong.
"""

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
    CurrencyRouteMissing,
    InstrumentError,
    RateBook,
    convert,
    inverted_price,
    known_answer_checks,
    make_from_symbol,
    make_instrument,
    pip_size_for,
    pip_value,
    position_size,
)

PRICES = {
    "EURUSD": "1.0850",
    "GBPUSD": "1.2710",
    "USDJPY": "150.20",
    "EURJPY": "163.10",
    "USDCHF": "0.8790",
}


def book():
    return RateBook(PRICES)


class TestConventions(unittest.TestCase):
    def test_jpy_quotes_use_two_decimals(self):
        self.assertEqual(pip_size_for("JPY"), Decimal("0.01"))

    def test_most_quotes_use_four(self):
        self.assertEqual(pip_size_for("EUR"), Decimal("0.0001"))
        self.assertEqual(pip_size_for("USD"), Decimal("0.0001"))

    def test_symbol_split_is_base_then_quote(self):
        instrument = make_from_symbol("EURUSD")
        self.assertEqual((instrument.base, instrument.quote), ("EUR", "USD"))

    def test_jpy_pair_split(self):
        instrument = make_from_symbol("USDJPY")
        self.assertEqual((instrument.base, instrument.quote), ("USD", "JPY"))
        self.assertEqual(instrument.pip_size, Decimal("0.01"))

    def test_ambiguous_symbol_is_refused_not_guessed(self):
        with self.assertRaises(InstrumentError):
            make_from_symbol("BTCUSDT")

    def test_digits_are_refused(self):
        with self.assertRaises(InstrumentError):
            make_from_symbol("EUR1UD")

    def test_inverted_symbol(self):
        self.assertEqual(make_from_symbol("EURUSD").inverted_symbol(), "USDEUR")


class TestPipValue(unittest.TestCase):
    def test_eurusd_one_lot_is_ten_dollars(self):
        value = pip_value(make_from_symbol("EURUSD"), 1, "USD", book())
        self.assertEqual(value, Decimal("10.0000"))

    def test_pip_value_is_exact_decimal_not_a_float_approximation(self):
        value = pip_value(make_from_symbol("EURUSD"), "0.3333333", "USD", book())
        self.assertIsInstance(value, Decimal)
        self.assertEqual(value, Decimal("0.0001") * Decimal("0.3333333") * Decimal("100000"))

    def test_usdjpy_one_lot_converts_through_the_rate(self):
        value = pip_value(make_from_symbol("USDJPY"), 1, "USD", book())
        self.assertAlmostEqual(float(value), 1000 / 150.20, places=6)

    def test_eurjpy_pip_converts_jpy_to_account_currency(self):
        value = pip_value(make_from_symbol("EURJPY"), 1, "USD", book())
        self.assertAlmostEqual(float(value), 1000 / 150.20, places=6)

    def test_pip_value_in_a_non_usd_account(self):
        value = pip_value(make_from_symbol("EURUSD"), 1, "EUR", book())
        self.assertAlmostEqual(float(value), 10 / 1.085, places=6)

    def test_quarter_lot_scales_linearly(self):
        one = pip_value(make_from_symbol("EURUSD"), 1, "USD", book())
        quarter = pip_value(make_from_symbol("EURUSD"), "0.25", "USD", book())
        self.assertEqual(quarter * 4, one)

    def test_missing_rate_raises_instead_of_approximating(self):
        with self.assertRaises(CurrencyRouteMissing):
            pip_value(make_from_symbol("USDCHF"), 1, "USD", RateBook({}))


class TestPositionSizing(unittest.TestCase):
    def test_hundred_dollar_risk_twenty_pip_stop_is_half_a_lot(self):
        lots = position_size(make_from_symbol("EURUSD"), 100, 20, "USD", book())
        self.assertEqual(lots, Decimal("0.5"))

    def test_jpy_pair_sizes_differently_for_the_same_risk(self):
        lots = position_size(make_from_symbol("USDJPY"), 100, 20, "USD", book())
        self.assertAlmostEqual(float(lots), 100 / (20 * (1000 / 150.20)), places=6)
        self.assertGreater(lots, Decimal("0.7"))

    def test_zero_stop_is_refused(self):
        with self.assertRaises(InstrumentError):
            position_size(make_from_symbol("EURUSD"), 100, 0, "USD", book())

    def test_negative_stop_is_refused(self):
        with self.assertRaises(InstrumentError):
            position_size(make_from_symbol("EURUSD"), 100, -5, "USD", book())

    def test_bigger_risk_gives_bigger_size(self):
        small = position_size(make_from_symbol("EURUSD"), 100, 20, "USD", book())
        large = position_size(make_from_symbol("EURUSD"), 200, 20, "USD", book())
        self.assertEqual(large, small * 2)


class TestRateBook(unittest.TestCase):
    def test_direct_lookup(self):
        self.assertEqual(book().get("EURUSD"), Decimal("1.0850"))

    def test_inverse_lookup(self):
        self.assertAlmostEqual(float(book().get("USDEUR")), 1 / 1.085, places=10)

    def test_unknown_pair_raises(self):
        with self.assertRaises(CurrencyRouteMissing):
            book().get("EURGBP")

    def test_has_reports_inverse_availability(self):
        self.assertTrue(book().has("USDEUR"))
        self.assertFalse(book().has("EURGBP"))


class TestConversion(unittest.TestCase):
    def test_same_currency_is_identity(self):
        self.assertEqual(convert(500, "USD", "USD", book()), Decimal("500"))

    def test_eur_to_usd(self):
        self.assertEqual(convert(1000, "EUR", "USD", book()), Decimal("1085.0000"))

    def test_round_trip_is_close(self):
        forward = convert(1000, "EUR", "USD", book())
        back = convert(forward, "USD", "EUR", book())
        self.assertAlmostEqual(float(back), 1000.0, places=6)


class TestInversion(unittest.TestCase):
    def test_inverted_price(self):
        self.assertAlmostEqual(float(inverted_price("1.25")), 0.8, places=10)

    def test_double_inversion_returns_the_original(self):
        self.assertAlmostEqual(float(inverted_price(inverted_price("1.0850"))), 1.0850, places=10)

    def test_zero_price_is_refused(self):
        with self.assertRaises(InstrumentError):
            inverted_price(0)


class TestKnownAnswers(unittest.TestCase):
    def test_all_self_checks_pass(self):
        checks = known_answer_checks(book(), "USD")
        self.assertTrue(checks)
        for check in checks:
            self.assertTrue(check["ok"], f"{check['name']}: {check['detail']}")

    def test_explicit_contract_size_is_respected(self):
        mini = make_instrument("EURUSD", "EUR", "USD", contract_size=Decimal("10000"))
        self.assertEqual(pip_value(mini, 1, "USD", book()), Decimal("1.0000"))


if __name__ == "__main__":
    unittest.main()
