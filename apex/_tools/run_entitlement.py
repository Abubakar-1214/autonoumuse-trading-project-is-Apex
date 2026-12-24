"""Entry point: run the consumption gate over every grant and consumer.

Run from the apex/ workspace root:

    python _tools/run_entitlement.py
    python _tools/run_entitlement.py --today 2027-01-15
    python _tools/run_entitlement.py --check tradingview live_execution execution
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "10_entitlement_cost"))

from entitlement import (
    EntitlementRegistry,
    expiry_report,
    ledger_line,
    parse_simple_yaml,
    retention_candidates,
    spend_summary,
)
from sources import load_all


def load_actuals(path):
    if not path or not Path(path).exists():
        return []
    doc = parse_simple_yaml(Path(path).read_text(encoding="utf-8"))
    entries = doc.get("entries")
    return entries if isinstance(entries, list) else []


def landed_objects(index_dir):
    rows = []
    for path in sorted(Path(index_dir).glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                meta = json.loads(line)
                rows.append({"path": meta["path"], "received_at": meta["received_at"],
                             "source_id": meta["source_id"]})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description="Entitlement and cost governance")
    ap.add_argument("--today", default=None, help="yyyy-mm-dd, for expiry tests")
    ap.add_argument("--check", nargs=3, metavar=("SOURCE", "CONSUMER", "USE"))
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    out_root = args.out or APEX / "01_integrity" / "10_entitlement_cost"
    today = date.fromisoformat(args.today) if args.today else date.today()

    entitlements_path = (
        APEX / "00_acquisition" / "10_ops_control_plane" / "entitlements.yaml"
    )
    consumers_path = out_root / "consumers.yaml"

    registry = EntitlementRegistry.load(
        entitlements_path.read_text(encoding="utf-8"),
        load_all(),
        parse_simple_yaml(consumers_path.read_text(encoding="utf-8")),
    )

    report = {
        "today": today.isoformat(),
        "grants": {
            source_id: {
                "status": grant.status,
                "expires": grant.expires.isoformat() if grant.expires else None,
                "days_remaining": grant.days_until_expiry(today),
                "active": grant.is_active(today)[0],
            }
            for source_id, grant in registry.grants.items()
        },
        "expiry": expiry_report(registry, today),
        "matrix": registry.access_matrix(today=today),
        "spend": spend_summary(load_actuals(out_root / "cost" / "invoices.yaml")),
        "retention": {
            source_id: retention_candidates(
                landed_objects(APEX / "00_acquisition" / "04_raw_landing" / "index"),
                source,
                today,
            )
            for source_id, source in load_all().items()
        },
    }

    if args.check:
        source_id, consumer, use = args.check
        decision = registry.check(source_id, consumer, use, today)
        report["decision"] = decision.to_dict()
        ledger = out_root / "ledger" / f"{today.strftime('%Y-%m')}.jsonl"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(ledger, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ledger_line(decision), ensure_ascii=False) + "\n")

    denied = [row for row in report["matrix"] if not row["allowed"]]
    report["summary"] = {
        "decisions": len(report["matrix"]),
        "allowed": len(report["matrix"]) - len(denied),
        "denied": len(denied),
        "expiry_alerts": len(report["expiry"]["alerts"]),
    }

    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
