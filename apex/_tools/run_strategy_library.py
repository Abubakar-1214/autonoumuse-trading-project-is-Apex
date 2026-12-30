"""Entry point: 07.04 strategy library — validated hypotheses se versioned specs.

Run from the apex/ workspace root:

    python _tools/run_strategy_library.py --date 2026-12-24

Aaj (2026-12-24) 07.02 ke 33 validation records mein 0 `validated` hain, is liye
library khali banti hai — index mein `reason` aur `how_to_add` ke saath. Jaise hi
koi hypothesis validated hoti hai aur uska cost record hota hai, wahi command
`library/<strategy_id>.json` likhti hai.
"""

import argparse
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from strategy_library import LibrarySpec, build_library  # noqa: E402

REGISTRY = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"
VALIDATION = APEX / "07_strategy" / "02_research_protocol" / "validation"
COST = APEX / "07_strategy" / "06_cost_model" / "cost"
LIBRARY = APEX / "07_strategy" / "04_strategy_library" / "library"


def describe(index):
    registered = index["registered"]
    validation = index["validation"]
    print(
        f"as_of={index['as_of']} | registered={registered['total']} "
        + " ".join(f"{k}={v}" for k, v in registered["by_status"].items() if v)
        + f" | validation={validation['records']} "
        + " ".join(f"{k}={v}" for k, v in validation["by_verdict"].items())
    )
    print(
        f"library: {index['total']} strategies | state={index['library_state']} | "
        + " ".join(f"{k}={v}" for k, v in index["counts"].items())
    )
    print(f"  reason: {index['reason']}")
    for record in index["strategies"]:
        print(
            f"  {record['id']} v{record['version']} [{record['state']}] "
            f"{record['instrument']} {record['horizon']} digest={record['spec_digest']}"
        )
    print("  how_to_add:")
    print(f"    gate: {index['how_to_add']['gate']}")
    for step in index["how_to_add"]["steps"]:
        print(f"    {step}")
    print(f"    library_path: {index['how_to_add']['library_path']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Versioned strategy library")
    ap.add_argument("--date", default="2026-12-24")
    ap.add_argument("--no-write", action="store_true", help="build index only, library files mat likho")
    args = ap.parse_args(argv)

    index, built = build_library(
        REGISTRY,
        VALIDATION,
        COST,
        LIBRARY,
        args.date,
        spec=LibrarySpec(),
        write=not args.no_write,
    )
    describe(index)
    if not args.no_write:
        print(f"written {LIBRARY / 'index.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
