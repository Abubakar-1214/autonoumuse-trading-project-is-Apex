"""CLI: run one layer's Agno layer agent (dry-run default).

Usage (from apex/):

    python agents/run_layer_agent.py --layer 06 --date 2026-12-20
    python agents/run_layer_agent.py --layer 09 --date 2026-12-29
    python agents/run_layer_agent.py --list

Dry-run is the default: no model or key needed, no network call. A live Agno run
needs `APEX_AGENT_MODEL` + a provider key (`OPENAI_API_KEY`; optional
`APEX_AGENT_BASE_URL` for an OpenAI-compatible endpoint) and the `openai` package.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parent
APEX_ROOT = AGENTS_DIR.parent
for _rel in ("_shared", "agents"):
    _path = str(APEX_ROOT / _rel)
    if _path not in sys.path:
        sys.path.insert(0, _path)

from layer_agent import LayerAgent  # noqa: E402
from layer_specs import PAIRS, all_specs, spec_for  # noqa: E402


def describe(record: dict, written: Path | None) -> None:
    print(f"layer {record['layer']} ({record['layer_slug']}) @ {record['as_of']}")
    print(f"  status  : {record['status']}")
    print(f"  verdict : {record['verdict']}")
    print(f"  headline: {record['headline']}")
    for component in record["components"]:
        print(f"  [{component['status']:7s}] {component['tool']} ({len(component['records'])} record(s))")
        for error in component["errors"]:
            print(f"            error: {error}")
    print(f"  findings: {len(record['findings'])} | blockers: {len(record['blockers'])}")
    guardrails = record["guardrails"]
    for check in guardrails["checks"]:
        state = "pass" if check["passed"] else "FAIL"
        print(f"  guardrail [{state}] {check['name']}")
    for violation in guardrails["violations"]:
        print(f"  violation: {violation}")
    runtime = record["runtime"]
    print(
        f"  runtime : {runtime['mode']} (agent called {len(runtime['agent_called_tools'])} tool(s), "
        f"engine completed {len(runtime['engine_completed_tools'])})"
    )
    if runtime.get("fallback_reason"):
        print(f"  fallback: {runtime['fallback_reason']}")
    if written is not None:
        print(f"  written : {written}")
    elif guardrails["all_passed"]:
        print("  (no-write: layer report not written)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run one APEX layer's Agno layer agent")
    parser.add_argument("--layer", default=None, help="layer id 00-10 (e.g. 06, 09)")
    parser.add_argument("--date", default=None, help="as-of date YYYY-MM-DD")
    parser.add_argument("--pair", default=None, help="single pair scope (default: EURUSD and XAUUSD)")
    parser.add_argument("--model", default=None, help="live model id override (needs provider key)")
    parser.add_argument("--refresh", action="store_true", help="run each component's deterministic tool instead of reusing existing records")
    parser.add_argument("--no-write", action="store_true", help="skip writing the layer report (component tools still write their records)")
    parser.add_argument("--list", action="store_true", help="list every layer spec and pilot status")
    args = parser.parse_args(argv)

    if args.list:
        for spec in all_specs():
            state = "pilot" if spec.pilot else "spec-only"
            print(f"{spec.layer} {spec.slug:18s} {state:9s} tools={len(spec.tools)} context={spec.context}")
        return 0

    if not args.layer or not args.date:
        parser.print_usage()
        print("ERROR: --layer and --date are required (or use --list)")
        return 2

    try:
        spec = spec_for(args.layer)
    except KeyError as error:
        print(f"ERROR: {error}")
        return 2

    if spec.verdict_rule is None:
        print(
            f"layer {spec.layer} ({spec.slug}) is a registered spec only — its verdict builder "
            "is not implemented yet; layers 06 and 09 are the pilots"
        )
        return 2

    pairs = (args.pair,) if args.pair else PAIRS
    agent = LayerAgent(spec, args.date, pairs=pairs, model_id=args.model, refresh=args.refresh)
    try:
        record = agent.run(write=not args.no_write)
    except Exception as error:
        print(f"ERROR: {type(error).__name__}: {error}")
        return 1

    describe(record, agent.written)
    return 0 if record["guardrails"]["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
