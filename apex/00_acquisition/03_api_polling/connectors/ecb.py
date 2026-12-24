"""ECB connector: SDMX-CSV reference rates.

Source record: apex/00_acquisition/01_source_registry/sources/ecb.md
Licence: CC BY 4.0, attribution required.

The ECB reference rate is not a tick. It is a daily fixing, published once:
a rate struck at 14:15 CET and released around 16:00 CET. That gap is the
whole reason this feed is useful for point-in-time work — the rate describes
14:15 but cannot be known before 16:00, and treating those as the same instant
is how a backtest ends up ahead of the market.
"""

from __future__ import annotations

import csv
import io
import ssl
import urllib.error
import urllib.request

from base import Connector, ConnectorError, FetchResult
from rate_limit import TokenBucket

BASE_URL = "https://data-api.ecb.europa.eu/service/data"


def ssl_context():
    """System trust store is incomplete on some Windows Python builds."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def urllib_get(url, timeout=30.0):
    req = urllib.request.Request(url, headers={"User-Agent": "apex-dac/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ConnectorError("not_found", str(exc), False) from exc
        if exc.code == 429:
            raise ConnectorError("rate_limited", str(exc), True) from exc
        if 500 <= exc.code < 600:
            raise ConnectorError("provider_error", str(exc), True) from exc
        raise ConnectorError("http_error", str(exc), False) from exc
    except urllib.error.URLError as exc:
        raise ConnectorError("network", str(exc), True) from exc


class EcbConnector(Connector):
    source_id = "ecb"
    connector_id = "ecb.sdmx.v1"
    connector_version = "0.1.0"
    data_domain = "fx"
    licence_class = "cc_by"
    schema_version = 1

    def __init__(self, series_key="EXR/D.USD.EUR.SP00.A", instrument="EURUSD",
                 last_n=30, http_get=None, fixture=None, rate_limit=None):
        super().__init__(rate_limit or TokenBucket(rate_per_min=30))
        self.series_key = series_key
        cell = series_key.split("/")
        self.frequency = cell[1] if len(cell) > 1 else "D"
        self.instrument = instrument
        self.last_n = last_n
        self.http_get = http_get or urllib_get
        self.fixture = fixture

    def build_url(self):
        return (
            f"{BASE_URL}/{self.series_key}"
            f"?lastNObservations={self.last_n}&format=csvdata"
        )

    def fetch(self):
        if self.fixture is not None:
            raw = self.fixture
        else:
            raw = self.http_get(self.build_url())

        parsed = self.parse(raw)
        obs = parsed["observations"]
        newest = max((o["date"] for o in obs if o.get("date")), default=None)

        return FetchResult(
            raw=raw,
            payload_format="csv",
            provider_event_time=newest,
            event_type="fx.reference_rate",
            instrument_id=self.instrument,
            cursor=newest,
            extension={
                "series_key": self.series_key,
                "observation_count": len(obs),
                "fixing_time_local": "14:15",
                "fixing_timezone": "Europe/Berlin",
                "provider_time_precision": "date",
            },
        )

    def parse(self, raw):
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ConnectorError("parse_error", str(exc), False) from exc

        reader = csv.DictReader(io.StringIO(text))
        observations = []
        for row in reader:
            period = (row.get("TIME_PERIOD") or "").strip()
            value_text = (row.get("OBS_VALUE") or "").strip()
            if not period or not value_text:
                continue
            try:
                value = float(value_text)
            except ValueError:
                continue
            observations.append(
                {
                    "date": period,
                    "value": value,
                    "status": (row.get("OBS_STATUS") or "").strip() or None,
                }
            )

        if not observations:
            raise ConnectorError(
                "parse_error", "no observations in the SDMX response", False
            )

        observations.sort(key=lambda o: o["date"])
        return {
            "series_key": self.series_key,
            "instrument": self.instrument,
            "count": len(observations),
            "observations": observations,
        }
