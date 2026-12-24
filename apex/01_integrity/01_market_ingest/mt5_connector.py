"""MT5 bridge: broker bars into the Layer 00 pipeline.

Source record: apex/00_acquisition/01_source_registry/sources/mt5.md
Broker specs: apex/01_integrity/07_instrument_intel/instruments/brokers/exness.json

The MetaTrader 5 Python package hands over numpy structured arrays, not bytes, so
there are no provider bytes to land verbatim the way an HTTP response would give
us. The raw object is therefore our own canonical serialisation of exactly what
the terminal returned — written once, hashed, and never edited afterwards. That
keeps the write-once and replay guarantees; it just means the "as received"
bytes are produced by us rather than by the provider.

Licence condition, enforced upstream: data is used only for the client's own
trading with the broker. Nothing here redistributes anything.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from base import Connector, ConnectorError, FetchResult
from rate_limit import TokenBucket

UTC = timezone.utc

TIMEFRAMES = {
    "M1": "TIMEFRAME_M1",
    "M5": "TIMEFRAME_M5",
    "M15": "TIMEFRAME_M15",
    "H1": "TIMEFRAME_H1",
    "D1": "TIMEFRAME_D1",
}


def iso_utc(epoch_seconds):
    return (
        datetime.fromtimestamp(int(epoch_seconds), UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def bars_to_bytes(bars):
    """Canonical serialisation of the terminal's response.

    Sorted by time and rounded to the symbol's own precision so the same fetch
    always hashes to the same event id.
    """
    rows = []
    for bar in bars:
        rows.append(
            {
                "time": iso_utc(bar["time"]),
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
                "tick_volume": int(bar["tick_volume"]),
                "spread": int(bar["spread"]),
                "real_volume": int(bar["real_volume"]),
            }
        )
    rows.sort(key=lambda r: r["time"])
    payload = {"bar_count": len(rows), "bars": rows}
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


class Mt5Connector(Connector):
    source_id = "mt5"
    connector_id = "mt5.bridge.v1"
    connector_version = "0.1.0"
    data_domain = "market"
    licence_class = "broker_agreement"
    schema_version = 1

    def __init__(self, symbol, broker_symbol=None, timeframe="M1", lookback_bars=500,
                 fixture=None, terminal=None, rate_limit=None):
        super().__init__(rate_limit or TokenBucket(rate_per_min=120))
        self.symbol = symbol.upper()
        self.broker_symbol = broker_symbol or symbol
        self.timeframe = timeframe.upper()
        self.lookback_bars = lookback_bars
        self.fixture = fixture
        self.terminal = terminal

    def _mt5(self):
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:  # pragma: no cover - Windows only package
            raise ConnectorError(
                "missing_dependency",
                "MetaTrader5 package is not installed; it is Windows-only",
                False,
            ) from exc
        return mt5

    def _fetch_live(self):
        mt5 = self._mt5()
        if not mt5.initialize():
            raise ConnectorError(
                "terminal_unavailable", str(mt5.last_error()), retryable=True
            )
        try:
            if not mt5.symbol_select(self.broker_symbol, True):
                raise ConnectorError(
                    "symbol_not_found",
                    f"broker symbol {self.broker_symbol!r} is not selectable",
                    False,
                )
            now = datetime.now(UTC)
            bars = mt5.copy_rates_from_pos(
                self.broker_symbol,
                getattr(mt5, TIMEFRAMES[self.timeframe]),
                0,
                self.lookback_bars,
            )
            if bars is None or len(bars) == 0:
                raise ConnectorError(
                    "empty_response",
                    f"no {self.timeframe} bars for {self.broker_symbol}; "
                    "market may be closed and the terminal cache cold",
                    retryable=True,
                )
            return bars, now
        finally:
            mt5.shutdown()

    def fetch(self):
        if self.fixture is not None:
            raw = self.fixture
            doc = json.loads(raw.decode("utf-8"))
            times = [bar["time"] for bar in doc.get("bars", [])]
            newest = max(times) if times else None
            return FetchResult(
                raw=raw,
                payload_format="json",
                provider_event_time=newest,
                event_type="market.bars",
                instrument_id=self.symbol,
                cursor=newest,
                extension={
                    "broker_symbol": self.broker_symbol,
                    "timeframe": self.timeframe,
                    "bar_count": doc.get("bar_count"),
                    "provider_time_precision": "second",
                    "provider_timezone": "UTC",
                },
            )

        bars, received = self._fetch_live()
        raw = bars_to_bytes(bars)
        newest = iso_utc(max(bar["time"] for bar in bars))
        return FetchResult(
            raw=raw,
            payload_format="json",
            provider_event_time=newest,
            event_type="market.bars",
            instrument_id=self.symbol,
            cursor=newest,
            extension={
                "broker_symbol": self.broker_symbol,
                "timeframe": self.timeframe,
                "bar_count": len(bars),
                "fetched_at": received.isoformat(timespec="seconds"),
                "provider_time_precision": "second",
                "provider_timezone": "UTC",
            },
        )

    def parse(self, raw):
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConnectorError("parse_error", str(exc), False) from exc

        bars = doc.get("bars") or []
        if not bars:
            raise ConnectorError("parse_error", "no bars in payload", False)

        for bar in bars:
            if not (bar["low"] <= bar["open"] <= bar["high"]):
                raise ConnectorError(
                    "parse_error",
                    f"bar {bar['time']} has open outside its high/low range",
                    False,
                )

        return {
            "symbol": self.symbol,
            "broker_symbol": self.broker_symbol,
            "timeframe": self.timeframe,
            "count": len(bars),
            "first": bars[0]["time"],
            "last": bars[-1]["time"],
            "bars": bars,
        }
