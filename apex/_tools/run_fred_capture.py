"""Entry point: capture US macro series from FRED into fixtures.

Run from the apex/ workspace root:

    python _tools/run_fred_capture.py

Uses the Layer 00 FRED connector for parsing and provenance, with a longer
observation window than the connector's default so year-on-year rates can be
computed. Nothing is written unless the provider answered.
"""

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

from fred import FredConnector  # noqa: E402

BASE_URL = "https://api.stlouisfed.org/fred/series/observations"
SERIES = {
    "cpi": ("CPIAUCSL", "2023-01-01"),
    "unrate": ("UNRATE", "2023-01-01"),
    "gdp": ("GDPC1", "2019-01-01"),
}


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "apex/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def capture(name, series_id, start, api_key, out_dir):
    params = {
        "series_id": series_id,
        "file_type": "json",
        "api_key": api_key,
        "observation_start": start,
    }
    url = BASE_URL + "?" + urllib.parse.urlencode(params)
    connector = FredConnector(series_id, api_key=api_key)
    raw = get(url)
    parsed = connector.parse(raw)
    observations = [
        {"date": o["date"], "value": o["value"]}
        for o in parsed["observations"]
        if o["value"] is not None
    ]
    doc = {
        "series_id": series_id,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "fred.rest.v1 live HTTP",
        "observation_start": start,
        "observations": observations,
    }
    target = out_dir / f"fred_{name}.json"
    target.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return target, len(observations), observations[-1]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Capture US macro series from FRED")
    ap.add_argument("--out", type=Path, default=APEX / "tests" / "fixtures")
    ap.add_argument("--only", default=None, help="capture one series: cpi, unrate or gdp")
    ap.add_argument("--start", default=None, help="override observation_start, e.g. 2015-01-01")
    args = ap.parse_args(argv)

    api_key = (os.environ.get("FRED_API_KEY") or "").strip()
    if not api_key:
        raise SystemExit("FRED_API_KEY is not set")

    selected = {
        name: (series_id, args.start or start)
        for name, (series_id, start) in SERIES.items()
        if args.only in (None, name)
    }
    for name, (series_id, start) in selected.items():
        target, count, last = capture(name, series_id, start, api_key, args.out)
        print(f"{series_id}: {count} observations, latest {last['date']} = {last['value']}")
        print(f"  written {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
