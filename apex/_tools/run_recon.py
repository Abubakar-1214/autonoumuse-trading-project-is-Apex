"""Entry point: reconcile two feeds for one instrument.

Run from the apex/ workspace root:

    python _tools/run_recon.py --instrument EURUSD \\
        --left ecb:tests/fixtures/ecb_eurusd.csv \\
        --right mt5:tests/fixtures/mt5_bars.json

Each side is `source:path` where the path is a saved provider response. Reading
fixtures rather than live feeds is deliberate: reconciliation is a statement
about history, and a historical comparison should be reproducible.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "06_cross_feed_recon"))

from ecb import EcbConnector
from mt5_connector import Mt5Connector
from reconcile import (
    band_for,
    provenanced_note,
    reconcile,
    source_profile,
    sustained_divergence,
)


def daily_close(bars):
    """Last bar of each UTC day — the closest thing a bar feed has to a fixing."""
    by_day = {}
    for bar in bars:
        day = bar["time"][:10]
        if day not in by_day or bar["time"] > by_day[day]["time"]:
            by_day[day] = bar
    return [{"date": day, "value": row["close"]} for day, row in sorted(by_day.items())]


def load_side(spec):
    source_id, _, path_text = spec.partition(":")
    path = Path(path_text)
    if not path.is_absolute():
        path = APEX / path
    raw = path.read_bytes()

    if source_id == "ecb":
        parsed = EcbConnector(fixture=raw).parse(raw)
        return {"source_id": "ecb", "observations": parsed["observations"]}

    if source_id == "mt5":
        parsed = Mt5Connector("EURUSD", broker_symbol="EURUSDm", fixture=raw).parse(raw)
        return {"source_id": "mt5", "observations": daily_close(parsed["bars"])}

    raise SystemExit(f"unknown source {source_id!r}; expected ecb or mt5")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reconcile two feeds")
    ap.add_argument("--instrument", default="EURUSD")
    ap.add_argument("--left", required=True, help="source:path")
    ap.add_argument("--right", required=True, help="source:path")
    ap.add_argument("--band-bps", type=float, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    left = load_side(args.left)
    right = load_side(args.right)

    band = band_for(args.instrument)
    if args.band_bps is not None:
        from reconcile import Band

        band = Band(f"{args.instrument.lower()}_override", args.band_bps, "cli_override")

    report = reconcile(left, right, args.instrument, band)
    report["note"] = provenanced_note(report)
    report["sustained"] = sustained_divergence(report)
    report["profiles"] = source_profile([report])
    report["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")

    out_root = args.out or APEX / "01_integrity" / "06_cross_feed_recon"
    day = datetime.now().astimezone().strftime("%Y-%m-%d")
    target = out_root / "divergence" / f"{day}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")

    printable = dict(report)
    printable["rows"] = report["rows"][-10:]
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
