"""Entry point: strategy validation protocol — walk-forward, baselines, multiple testing.

Run from the apex/ workspace root:

    python _tools/run_validation.py --date 2026-12-20

Hypotheses 07.01 registry se aate hain (`07_strategy/01_hypothesis_registry/registry/`);
agar registry abhi disk par nahi to built-in pre-registered family (3 rules x 2
instruments x 3 horizons) chalti hai aur record mein `tests_family_source: builtin_default`
likha jata hai. `--hypotheses <file.json>` se apni list bhi di ja sakti hai.
"""

import argparse
import json
import sys
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from records import VALIDATION_REPORT, publish_one  # noqa: E402
from research_protocol import (  # noqa: E402
    ValidationSpec,
    cost_overrides_from_model,
    default_family,
    load_registry,
    validate_family,
)

FIXTURES = APEX / "tests" / "fixtures"
PAIRS = {"EURUSD": "mt5_eurusd_d1_long", "XAUUSD": "mt5_xauusd_d1"}
REGISTRY = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"
COST_DIR = APEX / "07_strategy" / "06_cost_model" / "cost"


def bars(fixture):
    return json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")).get("bars", [])


def load_hypotheses(path, allow_registry=True):
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("hypotheses") or data.get("records") or [data]
        return list(data), "supplied_file"
    if allow_registry:
        found, source = load_registry(REGISTRY)
        if found:
            return found, source
    return default_family(), "builtin_default"


def describe(record):
    if not record.get("available"):
        print(f"  {record['hypothesis_id']:42s} {record['verdict']:11s} — {record.get('reason')}")
        return
    metrics = record["metrics"]
    testing = record["multiple_testing"]
    stability = record["stability"]
    print(
        f"  {record['hypothesis_id']:42s} {record['verdict']:9s} | "
        f"n={metrics['n']:4d} eff={metrics['effective_n']:6.1f} | "
        f"net {metrics['mean_net_pct']:+.4f}% hit {metrics['hit_rate_net']:.3f} | "
        f"sr_ann {metrics['net_sharpe_annualised']:+.3f} | "
        f"p_raw {testing['raw_p'] if testing['raw_p'] is not None else float('nan'):.4f} "
        f"p_corr {testing['corrected_p'] if testing['corrected_p'] is not None else float('nan'):.4f} | "
        f"same_side {stability.get('same_side')}"
    )
    if record["verdict"] != "validated":
        print(f"      {record.get('reason', '')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Strategy validation protocol")
    ap.add_argument("--date", default="2026-12-20")
    ap.add_argument("--hypotheses", default=None, help="JSON file: list of hypothesis records")
    ap.add_argument("--no-registry", action="store_true", help="ignore 07.01 registry, use built-in family")
    args = ap.parse_args(argv)

    bars_by_instrument = {pair: bars(fixture) for pair, fixture in PAIRS.items()}
    hypotheses, source = load_hypotheses(args.hypotheses, allow_registry=not args.no_registry)

    cost_overrides = {}
    for instrument in bars_by_instrument:
        override = cost_overrides_from_model(COST_DIR, instrument, args.date)
        if override is not None:
            cost_overrides[instrument] = override

    spec = ValidationSpec()
    records = validate_family(
        hypotheses,
        bars_by_instrument,
        args.date,
        spec,
        cost_bps_by_instrument=cost_overrides or None,
        family_source=source,
    )

    counts = {}
    for record in records:
        counts[record["verdict"]] = counts.get(record["verdict"], 0) + 1
        out = (
            APEX
            / "07_strategy"
            / "02_research_protocol"
            / "validation"
            / record["hypothesis_id"]
            / f"{args.date}.json"
        )
        publish_one(record, VALIDATION_REPORT, out)

    print(
        f"tests_family={len(records)} source={source} | cost_source="
        f"{'cost_model' if cost_overrides else 'bar_spread'} | "
        + " ".join(f"{key}={counts.get(key, 0)}" for key in ("validated", "rejected", "thin", "unavailable"))
    )
    for record in records:
        describe(record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
