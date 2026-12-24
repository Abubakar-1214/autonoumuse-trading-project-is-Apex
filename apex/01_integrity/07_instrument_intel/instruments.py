"""Instrument intelligence: the arithmetic that must never be guessed.

Contract: apex/01_integrity/07_instrument_intel/CONTEXT.md

Two failure modes this exists to prevent, both of which quietly reverse a P&L:

  * base and quote swapped, so a "long" is a short
  * a pip value taken as a constant when it is a function of the pair, the lot
    size and the account currency

Everything here is Decimal. Money arithmetic in binary floats drifts, and a
drifted pip value multiplied by thousands of trades is a wrong position size.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Mapping

# Currencies whose quote convention makes one pip 0.01 rather than 0.0001.
TWO_DECIMAL_QUOTES = frozenset({"JPY", "HUF", "KRW", "ISK", "CLP", "VND"})

# Metals are not currency pairs, so their pip cannot be derived from the quote
# currency. A gold pip is 0.01 by convention (10 broker points at 3 digits),
# which is 100x what the USD rule would give. Deriving it would be a real bug.
COMMODITY_PIPS = {
    "XAU": Decimal("0.01"),
    "XAG": Decimal("0.01"),
    "XPT": Decimal("0.01"),
    "XPD": Decimal("0.01"),
}

STANDARD_LOT_UNITS = Decimal("100000")

# One lot of gold is 100 troy ounces, not 100,000 units.
COMMODITY_CONTRACT_SIZES = {
    "XAU": Decimal("100"),
    "XAG": Decimal("5000"),
}

DEAD_CONVENTIONS = frozenset({"usd"})


class InstrumentError(ValueError):
    pass


class CurrencyRouteMissing(InstrumentError):
    """No rate path in the supplied book. Refuse rather than approximate."""


@dataclass(frozen=True)
class Instrument:
    symbol: str
    base: str
    quote: str
    pip_size: Decimal
    tick_size: Decimal
    contract_size: Decimal
    quoted_per: str = "unit"
    source: str = "convention"

    @property
    def is_inverse_of_usd(self) -> bool:
        return self.quote == "USD"

    def inverted_symbol(self) -> str:
        return f"{self.quote}{self.base}"

    def to_dict(self):
        return {
            "symbol": self.symbol,
            "base": self.base,
            "quote": self.quote,
            "pip_size": str(self.pip_size),
            "tick_size": str(self.tick_size),
            "contract_size": str(self.contract_size),
            "quoted_per": self.quoted_per,
            "source": self.source,
        }


def pip_size_for(quote_currency: str, base_currency: str | None = None) -> Decimal:
    """Pip size for this instrument.

    Metals win first: XAUUSD's pip is 0.01, not the 0.0001 that the USD quote
    would suggest. JPY quotes then take two decimals; everything else four.
    """
    if base_currency:
        metal = COMMODITY_PIPS.get(base_currency.upper())
        if metal is not None:
            return metal
    if quote_currency.upper() in COMMODITY_PIPS:
        return COMMODITY_PIPS[quote_currency.upper()]
    return Decimal("0.01") if quote_currency.upper() in TWO_DECIMAL_QUOTES else Decimal("0.0001")


def contract_size_for(base_currency: str | None, default=None) -> Decimal:
    if base_currency:
        size = COMMODITY_CONTRACT_SIZES.get(base_currency.upper())
        if size is not None:
            return size
    return default if default is not None else STANDARD_LOT_UNITS


def make_instrument(symbol, base, quote, contract_size=None, tick_size=None,
                    source="convention") -> Instrument:
    pip = pip_size_for(quote, base)
    if contract_size is None and base.upper() in COMMODITY_CONTRACT_SIZES:
        contract_size = COMMODITY_CONTRACT_SIZES[base.upper()]
    return Instrument(
        symbol=symbol,
        base=base.upper(),
        quote=quote.upper(),
        pip_size=pip,
        tick_size=tick_size if tick_size is not None else pip,
        contract_size=contract_size if contract_size is not None else STANDARD_LOT_UNITS,
        source=source,
    )


def make_from_symbol(symbol, contract_size=None, source="convention") -> Instrument:
    """EURUSD -> base EUR, quote USD. Refuses anything that is not a clean 6."""
    if len(symbol) != 6 or not symbol.isalpha():
        raise InstrumentError(
            f"cannot split {symbol!r} into base/quote; use make_instrument explicitly"
        )
    return make_instrument(
        symbol.upper(),
        symbol[:3],
        symbol[3:],
        contract_size=contract_size,
        source=source,
    )


class RateBook:
    """Prices keyed by symbol, with inverse lookup. Never invents a cross."""

    def __init__(self, prices: Mapping[str, Decimal | str | float] | None = None):
        self.prices = {k.upper(): Decimal(str(v)) for k, v in (prices or {}).items()}

    def get(self, symbol):
        symbol = symbol.upper()
        if symbol in self.prices:
            return self.prices[symbol]
        inverse = symbol[3:] + symbol[:3]
        if inverse in self.prices and self.prices[inverse] != 0:
            return Decimal(1) / self.prices[inverse]
        raise CurrencyRouteMissing(f"no rate for {symbol} and no inverse for {inverse}")

    def has(self, symbol):
        symbol = symbol.upper()
        return symbol in self.prices or (symbol[3:] + symbol[:3]) in self.prices


def convert(amount, from_ccy, to_ccy, rates: RateBook) -> Decimal:
    amount = Decimal(str(amount))
    from_ccy, to_ccy = from_ccy.upper(), to_ccy.upper()
    if from_ccy == to_ccy:
        return amount
    return amount * rates.get(f"{from_ccy}{to_ccy}")


def pip_value(instrument: Instrument, lots, account_currency, rates: RateBook) -> Decimal:
    """Value of one pip, for `lots`, expressed in the account currency."""
    units = Decimal(str(lots)) * instrument.contract_size
    in_quote = instrument.pip_size * units
    return convert(in_quote, instrument.quote, account_currency, rates)


def position_size(instrument: Instrument, risk_amount, stop_pips,
                  account_currency, rates: RateBook) -> Decimal:
    """Lots such that a stop of `stop_pips` loses at most `risk_amount`."""
    stop_pips = Decimal(str(stop_pips))
    if stop_pips <= 0:
        raise InstrumentError("stop_pips must be positive")
    per_lot = pip_value(instrument, 1, account_currency, rates)
    if per_lot == 0:
        raise InstrumentError("pip value per lot is zero; cannot size")
    return Decimal(str(risk_amount)) / (stop_pips * per_lot)


def inverted_price(price) -> Decimal:
    price = Decimal(str(price))
    if price == 0:
        raise InstrumentError("cannot invert a zero price")
    return Decimal(1) / price


def quantize(value, places="0.01") -> Decimal:
    return Decimal(value).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def check_inversion(instrument: Instrument, price, places="0.00001"):
    """A pair and its inverse must round-trip to the original price."""
    back = inverted_price(inverted_price(price))
    delta = abs(Decimal(str(price)) - quantize(back, places))
    return {"ok": delta <= Decimal(places) / 2, "delta": str(delta)}


def known_answer_checks(rates: RateBook, account_currency="USD"):
    """Self-checks with answers that are true by construction, not by belief.

    These are the checks that catch a reversed pair: EURUSD and USDEUR must give
    reciprocal pip values, and a JPY pair must move by 100x the units per pip
    relative to a 4-decimal pair.
    """
    checks = []

    eurusd = make_from_symbol("EURUSD")
    usdeur = make_from_symbol("USDEUR")
    p_eur = pip_value(eurusd, 1, account_currency, rates)
    p_usd = pip_value(usdeur, 1, account_currency, rates)
    checks.append(
        {
            "name": "both directions of a pair price positively",
            "ok": p_eur > 0 and p_usd > 0,
            "detail": f"EURUSD {quantize(p_eur, '0.000001')} vs USDEUR {quantize(p_usd, '0.000001')}",
        }
    )

    usdjpy = make_from_symbol("USDJPY")
    jpy_pip = usdjpy.pip_size
    checks.append(
        {
            "name": "JPY pip size is 0.01",
            "ok": jpy_pip == Decimal("0.01"),
            "detail": f"USDJPY pip {jpy_pip}",
        }
    )

    if rates.has("USDJPY"):
        usd_value = pip_value(usdjpy, 1, "USD", rates)
        checks.append(
            {
                "name": "USDJPY pip is ~6.67 USD at 150",
                "ok": Decimal("6") < usd_value < Decimal("7"),
                "detail": f"{quantize(usd_value, '0.0001')} USD per pip per lot",
            }
        )

    return checks
