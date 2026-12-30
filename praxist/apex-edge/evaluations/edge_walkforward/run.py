#!/usr/bin/env python3
"""Public evaluator entrypoint for the APEX daily-edge task.

Usage:
    python evaluations/edge_walkforward/run.py \
        --variant-dir <dir with strategy.py and variant.json> \
        --mode <canary|complete> \
        --output-dir <unique results dir>

Writes `<output-dir>/evaluation_summary.json` and prints one compact JSON line.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

TASK_ROOT = Path(__file__).resolve().parents[2]
if str(TASK_ROOT) not in sys.path:
    sys.path.insert(0, str(TASK_ROOT))

from assets.harness import edge_engine as engine  # noqa: E402


def _load_strategy(variant_dir: Path):
    path = variant_dir / "strategy.py"
    if not path.exists():
        raise SystemExit("strategy.py not found in %s" % variant_dir)
    spec = importlib.util.spec_from_file_location("apex_candidate_strategy", str(path))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    if not hasattr(module, "positions"):
        raise SystemExit("strategy.py must define positions(bars, instrument, horizon)")
    return module


def _load_meta(variant_dir: Path):
    meta_path = variant_dir / "variant.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SystemExit("variant.json is not valid JSON: %s" % exc)
    if not meta.get("variant_id"):
        meta["variant_id"] = variant_dir.name
    return meta


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant-dir", required=True)
    parser.add_argument("--mode", choices=["canary", "complete"], default="complete")
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)

    variant_dir = Path(args.variant_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    module = _load_strategy(variant_dir)
    meta = _load_meta(variant_dir)

    try:
        summary = engine.evaluate_candidate(module.positions, meta, mode=args.mode)
    except engine.HarnessError as exc:
        raise SystemExit("harness error: %s" % exc)

    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "evaluation_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(engine.format_compact(summary), sort_keys=True))
    print("wrote %s" % summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
