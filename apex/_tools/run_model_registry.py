"""Entry point: 10.01 model & strategy registry with lineage.

Run from the apex/ workspace root:

    python _tools/run_model_registry.py --date 2026-12-30
    python _tools/run_model_registry.py --date 2026-12-30 --registry path/to/entries.json
    python _tools/run_model_registry.py --date 2026-12-30 --out-dir some/tmp/dir

Reads (all optional; as_of <= --date):
  09.06 candidates     09_learning_eval/06_retraining_queue/candidates/<candidate_id>.json
  09.06 promotions     09_learning_eval/06_retraining_queue/promotions/<promotion_id>.json
  09.06 queue          09_learning_eval/06_retraining_queue/queue/<date>.json
  07.04 library        07_strategy/04_strategy_library/library/index.json + <strategy_id>.json
  09.01 experiments    09_learning_eval/01_experiment_registry/experiments/<experiment_id>.json
  09.02 eval runs      09_learning_eval/02_evaluation_harness/evals/<date>.json
  08.10 audit ledger   08_risk_execution/10_audit/audit/2026-12.jsonl
  manual feed          --registry <json> (array / object / JSONL of entry inputs)
  existing entries     registry/entries/<entry_id>.json (idempotent resume; never overwritten)

Writes (default component folder 10_governance/01_model_registry):
  registry/entries/<entry_id>.json   apex.registry.entry/v1  (create-only immutable)
  registry/index.json                apex.registry.index/v1  (day report)

Exit codes: 0 ok; 1 conflicting/unreadable source or record — nothing written;
2 unusable input (bad --date / bad --registry feed) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from model_registry import (  # noqa: E402
    RegistryError,
    build_entry,
    build_index,
    check_conflicts,
    load_entries,
    load_sources,
    parse_day,
    parse_day_str,
    record_entry,
    write_index,
)

COMPONENT = APEX / "10_governance" / "01_model_registry"


def load_feed(path):
    if not path:
        return [], None
    source = Path(path)
    if not source.exists():
        return None, f"--registry feed not found: {source}"
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"--registry feed unreadable: {exc}"
    stripped = text.strip()
    if not stripped:
        return [], None
    try:
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            items = parsed if isinstance(parsed, list) else [parsed]
        elif stripped.startswith("{"):
            try:
                items = [json.loads(stripped)]
            except ValueError:
                items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
        else:
            items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        return None, f"--registry feed unreadable: {exc}"
    return items, None


def describe(index, written, duplicates, registry_dir, index_path):
    counts = index["counts"]
    print(
        f"model registry | as_of {index['as_of']} | status {index['status']} | "
        f"entries {index['traceability']['total']} | allowlisted {counts['allowlisted']}"
    )
    print(
        f"  counts: models={counts['models']} strategies={counts['strategies']} "
        f"configs={counts['configs']} allowlisted={counts['allowlisted']} | "
        f"+{len(written)} written | {duplicates} duplicate(s) skipped"
    )
    champions = index["champions"]
    if champions:
        print("  champions: " + ", ".join(f"{key}={row['entry_id']}" for key, row in sorted(champions.items())))
    else:
        print("  champions: none")
    trace = index["traceability"]
    coverage = "null" if trace["version_hash_coverage"] is None else trace["version_hash_coverage"]
    print(
        f"  traceability: total={trace['total']} with_hash={trace['with_hash']} "
        f"with_training_window={trace['with_training_window']} with_eval_ref={trace['with_eval_ref']} "
        f"coverage={coverage}"
    )
    print(f"  reason: {index['reason']}")
    for entry in written:
        print(
            f"  [{entry['entry_id']}] {entry['kind']} {entry['name']}@{entry['version']} "
            f"-> {entry['status']} ({entry['reason'] or 'allowlisted'})"
        )
    print(f"  registry: {registry_dir}")
    print(f"  index: {index_path}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="10.01 model & strategy registry — allowlist, lineage, champions")
    ap.add_argument("--date", default=_date.today().isoformat(), help="as-of date")
    ap.add_argument("--registry", default=None, help="JSON/JSONL feed of entry inputs")
    ap.add_argument("--out-dir", default=None, help="override the component folder (writes registry/ inside)")
    args = ap.parse_args(argv)

    day = parse_day_str(args.date)
    if day is None:
        print(f"ERROR: invalid --date {args.date!r} — nothing written")
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    registry_dir = out_dir / "registry"
    entries_dir = registry_dir / "entries"

    try:
        state = load_sources(APEX, day)
    except RegistryError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    try:
        existing = load_entries(entries_dir)
    except RegistryError as exc:
        print(f"ERROR: {exc} — nothing written")
        return 1

    feed, feed_problem = load_feed(args.registry)
    if feed_problem:
        print(f"ERROR: {feed_problem} — nothing written")
        return 2

    built = []
    for item in feed:
        try:
            built.append(build_entry(item, root=APEX, state=state, as_of=day))
        except RegistryError as exc:
            print(f"ERROR: registry feed: {exc} — nothing written")
            return 2

    by_id = {}
    for record in built:
        existing_in_feed = by_id.get(record["entry_id"])
        if existing_in_feed is None:
            by_id[record["entry_id"]] = record
        elif existing_in_feed != record:
            print(f"ERROR: conflicting feed entries for {record['entry_id']} — nothing written")
            return 1

    new_records = sorted(by_id.values(), key=lambda record: record["entry_id"])
    conflicts = check_conflicts(entries_dir, new_records)
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict}")
        print("nothing written — registry is immutable (existing entries are never overwritten)")
        return 1

    written, duplicates = [], 0
    for record in new_records:
        try:
            status = record_entry(entries_dir, record)
        except RegistryError as exc:
            print(f"ERROR: {exc} — nothing further written")
            return 1
        if status == "written":
            written.append(record)
        else:
            duplicates += 1

    try:
        index = build_index(entries_dir, day, promotions=state["promotions"])
        index_path = write_index(registry_dir, index)
    except RegistryError as exc:
        print(f"ERROR: registry index failed — {exc}")
        return 1

    describe(index, written, duplicates, registry_dir, index_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
