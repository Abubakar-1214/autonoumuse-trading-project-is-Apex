"""Entry point: Agno decision cycle — observe -> review -> gate -> decide -> brief.

Run from the apex/ workspace root:

    python _tools/run_decision_cycle.py --date 2026-12-20 --pair EURUSD

Dry-run default: no model call unless APEX_AGENT_MODEL + provider key are set.
"""

import argparse
import sys

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "agents"))

from decision_cycle import DecisionCycle  # noqa: E402


def describe(record, written):
    gate = record.get("gate") or {}
    review = record.get("review") or {}
    meta = (record.get("workflow") or {}).get("review_meta") or {}
    steps = " -> ".join(step["step"] for step in (record.get("workflow") or {}).get("steps", []))
    print(f"  {record['instrument']} {record['as_of']}: {record['decision']} ({record['reason']})")
    print(f"    workflow: {record['workflow']['runtime']} | steps: {steps}")
    print(f"    gate: {gate.get('gate')} approved={gate.get('approved')} breaches={len(gate.get('breaches', []))}")
    print(
        f"    review: {meta.get('runtime')} | model {meta.get('model_id')} | "
        f"guardrail violations {len(meta.get('guardrail_violations', []))} | "
        f"claims scored {meta.get('scored_counter_claims')}"
    )
    print(f"    review explanation: {review.get('explanation')}")
    print(f"    written {written}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Agno decision cycle (dry-run default)")
    ap.add_argument("--date", default="2026-12-20")
    ap.add_argument("--pair", default="EURUSD")
    args = ap.parse_args(argv)

    cycle = DecisionCycle(args.pair, args.date)
    record = cycle.run()
    describe(record, cycle.written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
