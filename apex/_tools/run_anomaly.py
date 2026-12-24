"""Entry point: integrity alerts for one instrument's bars.

Run from the apex/ workspace root:

    python _tools/run_anomaly.py --instrument XAUUSD --fixture tests/fixtures/mt5_xauusd_m1.json

Writes one alert per line to alerts/<date>.jsonl and one evidence packet per
alert to evidence/<date>/<alert-id>.json, so nothing can ever be raised without
the window that justifies it.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from mt5_connector import Mt5Connector  # noqa: E402
from anomaly import Thresholds, run  # noqa: E402
from records import ANOMALY_ALERT, ANOMALY_EVIDENCE, publish, publish_one, stamp  # noqa: E402
from trading_calendar import open_sessions  # noqa: E402

BROKER_SPECS = (
    APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
)


def broker_entry(instrument, broker_file=BROKER_SPECS):
    doc = json.loads(Path(broker_file).read_text(encoding="utf-8"))
    entry = doc["symbols"].get(instrument.upper())
    if entry is None:
        raise SystemExit(f"no broker spec for {instrument!r} in {broker_file}")
    return entry


def bars_from_fixture(path, instrument, broker_symbol):
    raw = Path(path).read_bytes()
    connector = Mt5Connector(instrument, broker_symbol=broker_symbol, fixture=raw)
    return connector.parse(raw)["bars"]


def write_outputs(report, out_root):
    day = report["date"]
    alerts_dir = out_root / "alerts"
    evidence_dir = out_root / "evidence" / day
    alerts_dir.mkdir(parents=True, exist_ok=True)

    alerts_path = publish(
        [stamp(alert, ANOMALY_ALERT) for alert in report["alerts"]],
        alerts_dir / f"{day}.jsonl",
    )

    for alert_id, packet in report["evidence"].items():
        publish_one(packet, ANOMALY_EVIDENCE, evidence_dir / f"{alert_id}.json")
    return alerts_dir / f"{day}.jsonl", evidence_dir


def main(argv=None):
    ap = argparse.ArgumentParser(description="Integrity alerts for one instrument")
    ap.add_argument("--instrument", default="XAUUSD")
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--stale-bars", type=int, default=Thresholds.stale_bars)
    ap.add_argument("--spread-multiple", type=float, default=Thresholds.spread_multiple)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    entry = broker_entry(args.instrument)
    bars = bars_from_fixture(args.fixture, args.instrument, entry["broker_symbol"])

    thresholds = Thresholds(
        stale_bars=args.stale_bars,
        spread_multiple=args.spread_multiple,
    )
    report = run(bars, thresholds, open_sessions)

    out_root = args.out or APEX / "02_microstructure" / "10_integrity_anomaly"
    alerts_path, evidence_dir = write_outputs(report, out_root)

    printable = dict(report)
    printable["alerts"] = report["alerts"][:5]
    printable.pop("evidence", None)
    printable["outputs"] = {
        "alerts": str(alerts_path),
        "evidence_dir": str(evidence_dir),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    print(json.dumps(printable, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
