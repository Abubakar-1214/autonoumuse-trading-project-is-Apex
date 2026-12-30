#!/usr/bin/env python3
"""Public evaluator entrypoint for the APEX 08.06 trade-lifecycle task.

Usage:
    python evaluations/trade_rules/run.py \
        --variant-dir <dir with trade_rules.py and variant.json> \
        --mode <canary|complete> \
        --output-dir <unique results dir>
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import engine  # noqa: E402


def _load_candidate(variant_dir: Path):
    path = variant_dir / "trade_rules.py"
    if not path.exists():
        raise SystemExit("trade_rules.py not found in %s" % variant_dir)
    spec = importlib.util.spec_from_file_location("apex_trade_rules_candidate", str(path))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    if not hasattr(module, "run"):
        raise SystemExit("trade_rules.py must define run(events, broker)")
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
    module = _load_candidate(variant_dir)
    meta = _load_meta(variant_dir)

    summary = engine.evaluate_candidate(module.run, meta, mode=args.mode)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / "evaluation_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(engine.format_compact(summary), sort_keys=True))
    print("wrote %s" % summary_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
