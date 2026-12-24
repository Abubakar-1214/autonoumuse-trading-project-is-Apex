"""Entry point: quote resilience from a live tick capture.

Run from the apex/ workspace root:

    python _tools/run_resilience.py --fixture tests/fixtures/mt5_ticks_live.json

Writes one record per symbol to resilience/<date>.jsonl, each carrying the fact
that order-book depth is not available from this broker.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import RESILIENCE_REPORT, publish, stamp  # noqa: E402
from resilience import ResilienceSpec, run  # noqa: E402

BROKER_SPECS = (
    APEX / "01_integrity" / "07_instrument_intel" / "instruments" / "brokers" / "exness.json"
)


def point_map(broker_file=BROKER_SPECS):
    doc = json.loads(Path(broker_file).read_text(encoding="utf-8"))
    return {entry["broker_symbol"]: float(entry["point"]) for entry in doc["symbols"].values()}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Quote resilience from ticks")
    ap.add_argument("--fixture", type=Path, required=True)
    ap.add_argument("--widen-factor", type=float, default=ResilienceSpec.widen_factor)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    doc = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    spec = ResilienceSpec(widen_factor=args.widen_factor)
    report = run(doc["ticks"], list(doc["ticks"]), point_map(), spec)

    day = str(doc.get("captured_at", ""))[:10] or "unknown"
    out_root = args.out or APEX / "02_microstructure" / "06_depth_resilience" / "resilience"
    records = [dict(row, depth_available=report["depth_available"]) for row in report["symbols"]]
    target = publish([stamp(r, RESILIENCE_REPORT) for r in records], out_root / f"{day}.jsonl")

    print(
        f"depth_available={report['depth_available']} measured={report['measured_symbols']} "
        f"untested={report['untested_symbols']}"
    )
    for row in report["symbols"]:
        print(
            f"  {row['symbol']}: {row['verdict']} score={row['resilience_score']} "
            f"ticks={row['ticks']} episodes={row['episodes']} max_gap_ms={row['gaps']['max_ms']}"
        )
    print(f"written: {target}  ({datetime.now().astimezone().isoformat(timespec='seconds')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
