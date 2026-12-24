"""Entry point: strategy hypothesis registry aur mechanism-first discovery.

Run from the apex/ workspace root:

    python _tools/run_hypothesis_registry.py --date 2026-12-24

Layer 02-06 ke records (as_of tak) se pre-registered hypotheses banata hai,
duplicate check karta hai, aur registry/<hypothesis_id>.json + registry/index.json
likhta hai. Existing records ka claim immutable rehta hai.
"""

import argparse
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from hypothesis_registry import (  # noqa: E402
    HypothesisSpec,
    build_registry,
    update_status,
)
from records import HYPOTHESIS_INDEX, HYPOTHESIS_RECORD, stamp, validate  # noqa: E402


def describe(result):
    index = result["index"]
    print(
        f"  registry: {index['total']} hypotheses | counts {index['counts']} | "
        f"new {len(result['created'])} | duplicates {len(result['duplicates'])}"
    )
    for family, cell in sorted(index["families"].items()):
        print(f"    family {family:16s} total {cell['total']:2d} | {cell['by_status']}")
    for item in index["hypotheses"]:
        print(
            f"    {item['id']:58s} {item['status']:9s} v{item['version']} "
            f"{'ready' if item['data_ready'] else 'missing-data'}"
        )
    for source in index["source_status"]:
        print(
            f"    source {source['source']:42s} record {source['record']} "
            f"candidates {source['candidates']} | {source['note']}"
        )
    for dup in index["duplicates"]:
        print(f"    duplicate {dup['key']} -> {dup['duplicate_of']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Strategy hypothesis registry")
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument(
        "--set-status",
        action="append",
        default=[],
        metavar="ID=STATUS:REASON",
        help="apply one status transition before rebuilding the index",
    )
    args = ap.parse_args(argv)

    spec = HypothesisSpec()
    registry = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"

    for change in args.set_status:
        key, _, rest = change.partition("=")
        status, _, reason = rest.partition(":")
        if not key or not status or not reason:
            ap.error("--set-status expects ID=STATUS:REASON")
        updated = update_status(APEX, key, status, reason, args.date, spec=spec)
        print(f"  status {key}: -> {updated['status']} (v{updated['version']}) — {reason}")

    result = build_registry(APEX, args.date, spec)
    validate(stamp(result["index"], HYPOTHESIS_INDEX))
    describe(result)
    print(f"        written {registry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
