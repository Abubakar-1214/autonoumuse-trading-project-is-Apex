"""Entry point: validate every landed object for one day.

Run from the apex/ workspace root:

    python _tools/run_quality.py --date 2026-12-12
    python _tools/run_quality.py --date 2026-12-12 --ruleset 01_integrity/02_quality_validation/rulesets/macro_daily_v1.json

Reads the Layer 00 object index, so only objects that actually landed get a
verdict. Nothing is repaired; a failure becomes a quarantine record.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "01_integrity" / "02_quality_validation"))

from quality import QualityValidator, VerdictWriter, load_ruleset, ruleset_for_domain
from parsers import parse_raw


def validate_day(date, landing_root, index_dir, ruleset_path, out_root):
    """One day, every landed object. The ruleset follows the record's domain."""
    default_validator = QualityValidator(load_ruleset(ruleset_path))
    ruleset_dir = Path(ruleset_path).parent
    validator_cache = {}
    writer = VerdictWriter(out_root)

    def validator_for(domain):
        key = (domain or "macro").lower()
        if key not in validator_cache:
            try:
                _, doc = ruleset_for_domain(key, ruleset_dir)
                validator_cache[key] = QualityValidator(doc)
            except FileNotFoundError:
                validator_cache[key] = default_validator
        return validator_cache[key]

    index_file = index_dir / f"{date}.jsonl"
    if not index_file.exists():
        return {"date": date, "indexed": 0, "error": f"no index at {index_file}"}

    lines = [
        json.loads(line)
        for line in index_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    results = []
    for meta in lines:
        obj_path = landing_root / meta["path"]
        if not obj_path.exists():
            results.append(
                {
                    "record_id": meta["event_id"],
                    "source_id": meta["source_id"],
                    "verdict": "missing_object",
                    "path": str(obj_path),
                }
            )
            continue

        payload = parse_raw(obj_path.read_bytes(), meta)
        meta = dict(meta)
        meta["instrument_id"] = (
            payload.get("series_id")
            or payload.get("instrument_id")
            or meta.get("instrument_id")
        )
        validator = validator_for(meta.get("data_domain"))
        verdict = validator.validate(meta, payload)
        writer.write(verdict, meta)
        results.append(verdict)

    counts = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1

    return {
        "date": date,
        "indexed": len(lines),
        "ruleset": default_validator.name,
        "rulesets_used": sorted({r["ruleset"] for r in results}),
        "counts": counts,
        "verdicts": results,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run quality validation over landed objects")
    ap.add_argument("--date", required=True, help="index day, yyyy-mm-dd")
    ap.add_argument("--landing-root", type=Path, default=None)
    ap.add_argument("--index-dir", type=Path, default=None)
    ap.add_argument("--ruleset", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    landing_root = args.landing_root or APEX / "00_acquisition" / "04_raw_landing"
    index_dir = args.index_dir or landing_root / "index"
    out_root = args.out or APEX / "01_integrity" / "02_quality_validation"
    ruleset = args.ruleset or (
        APEX
        / "01_integrity"
        / "02_quality_validation"
        / "rulesets"
        / "macro_daily_v1.json"
    )

    report = validate_day(args.date, landing_root, index_dir, ruleset, out_root)
    print(json.dumps(report, indent=2, default=str))
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    sys.exit(main())
