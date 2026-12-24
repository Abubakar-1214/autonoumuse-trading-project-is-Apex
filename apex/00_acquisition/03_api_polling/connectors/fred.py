"""FRED connector: poll one series' observations from the St. Louis Fed REST API.

Source record: apex/00_acquisition/01_source_registry/sources/fred.md
Licence: public domain. Rate limit: 120 requests/min.

The HTTP call is injected so this runs against a fixture with no key and no
network. Nothing here writes to disk; the base class owns landing order.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from base import Connector, ConnectorError, FetchResult
from rate_limit import TokenBucket

BASE_URL = "https://api.stlouisfed.org/fred/series/observations"


def urllib_get(url, timeout=30.0):
    """Default fetcher. Raises ConnectorError with a classified kind."""
    req = urllib.request.Request(url, headers={"User-Agent": "apex-dac/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise ConnectorError("rate_limited", str(exc), True) from exc
        if 500 <= exc.code < 600:
            raise ConnectorError("provider_error", str(exc), True) from exc
        if exc.code in (401, 403):
            raise ConnectorError("auth_failed", str(exc), False) from exc
        if exc.code == 404:
            raise ConnectorError("not_found", str(exc), False) from exc
        raise ConnectorError("http_error", str(exc), False) from exc
    except urllib.error.URLError as exc:
        raise ConnectorError("network", str(exc), True) from exc


class FredConnector(Connector):
    source_id = "fred"
    connector_id = "fred.rest.v1"
    connector_version = "0.1.0"
    data_domain = "macro"
    licence_class = "public_domain"
    schema_version = 1

    def __init__(self, series_id, api_key=None, http_get=None, fixture=None,
                 rate_limit=None):
        super().__init__(rate_limit or TokenBucket(rate_per_min=120))
        self.series_id = series_id
        # A trailing newline pasted into an env var is a 33rd character, and FRED
        # rejects anything that is not exactly 32. Strip before it becomes a 400.
        self.api_key = (api_key or os.environ.get("FRED_API_KEY") or "").strip()
        self.http_get = http_get or urllib_get
        self.fixture = fixture
        self.last_url = None

    def build_url(self):
        params = [
            ("series_id", self.series_id),
            ("file_type", "json"),
            ("api_key", self.api_key or ""),
        ]
        return BASE_URL + "?" + urllib.parse.urlencode(params)

    def fetch(self):
        if self.fixture is not None:
            raw = self.fixture
        else:
            if not self.api_key:
                raise ConnectorError(
                    "missing_credentials",
                    "FRED_API_KEY is not set; refusing to call the provider",
                    False,
                )
            self.last_url = self.build_url()
            raw = self.http_get(self.last_url)

        parsed = self.parse(raw)
        obs = parsed.get("observations") or []
        newest = max((o["date"] for o in obs if o.get("date")), default=None)
        return FetchResult(
            raw=raw,
            payload_format="json",
            provider_event_time=newest,
            event_type="macro.series_observations",
            instrument_id=self.series_id,
            cursor=newest,
            extension={
                "series_id": self.series_id,
                "observation_count": len(obs),
                "provider_time_precision": "date",
                "provider_timezone": "America/Chicago",
            },
        )

    def parse(self, raw):
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ConnectorError("parse_error", str(exc), False) from exc
        if "error_message" in doc:
            raise ConnectorError("provider_error", doc["error_message"], False)
        obs = []
        for row in doc.get("observations", []):
            value = row.get("value")
            if value in (".", "", None):
                value = None
            else:
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    value = None
            obs.append(
                {
                    "date": row.get("date"),
                    "value": value,
                    "realtime_start": row.get("realtime_start"),
                    "realtime_end": row.get("realtime_end"),
                }
            )
        return {
            "series_id": doc.get("series_id") or self.series_id,
            "count": len(obs),
            "observations": obs,
        }
