"""Entry point: 09.09 knowledge base / research memory.

Run from the apex/ workspace root:

    python _tools/run_knowledge_base.py --date 2026-12-29
    python _tools/run_knowledge_base.py --date 2026-12-29 --out-dir some/tmp/dir
    python _tools/run_knowledge_base.py --date 2026-12-29 --claims path/to/claims.json
    python _tools/run_knowledge_base.py --date 2026-12-29 --query "calibration" --as-of 2026-12-20

Reads:
  07.02 validation    07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json (latest <= --date)
  07.01 hypothesis    07_strategy/01_hypothesis_registry/registry/index.json
  07.04 library       07_strategy/04_strategy_library/library/index.json
  07.06 cost model    07_strategy/06_cost_model/cost/<instrument>/<date>.json (latest <= --date)
  06.09 calibration   06_forecasting/09_calibration/forecast/<pair>/<date>.json (latest <= --date)
  09.01 experiments   09_learning_eval/01_experiment_registry/experiments/index.json
  research notes      ../notion_research/layer09.md, ../docs/agno-layer-research.md,
                      ../docs/notion-research-map.md  (literature claims, max grade literature)
  explicit feed       --claims <json|jsonl> (array or JSONL of claim inputs)
  existing records    claims/*.json, contradictions/*.json (idempotent resume; never overwritten)

Writes:
  09_learning_eval/09_knowledge_base/claims/<claim_id>.json                  (apex.knowledge.claim/v1)
  09_learning_eval/09_knowledge_base/contradictions/<contradiction_id>.json  (apex.knowledge.contradiction/v1)
  09_learning_eval/09_knowledge_base/entities/<entity_id>.json               (apex.knowledge.entity/v1)
  09_learning_eval/09_knowledge_base/index.json                              (apex.knowledge.index/v1)

Exit codes: 0 ok; 1 source/registry broken or immutable conflict — nothing written;
2 unusable input (bad --claims feed, unknown supersedes) — nothing written.
"""

import argparse
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from knowledge_base import (  # noqa: E402
    KnowledgeError,
    build_derived_claims,
    build_entities,
    build_feed_claims,
    build_index,
    build_literature_claims,
    check_claim_conflicts,
    contradiction_links,
    detect_contradictions,
    load_claims,
    load_contradictions,
    parse_claim_feed,
    record_claim,
    record_contradiction,
    retrieve_store,
    same_claim_content,
    write_entities,
    write_index,
)
from records import validate  # noqa: E402

COMPONENT = APEX / "09_learning_eval" / "09_knowledge_base"


def main(argv=None):
    parser = argparse.ArgumentParser(description="09.09 knowledge base / research memory")
    parser.add_argument("--date", default=_date.today().isoformat(), help="knowledge snapshot date (YYYY-MM-DD)")
    parser.add_argument("--out-dir", default=None, help="output directory (default: component folder)")
    parser.add_argument("--claims", default=None, help="manual claim feed (JSON array or JSONL)")
    parser.add_argument("--query", default=None, help="retrieve matching claims after the run")
    parser.add_argument("--as-of", dest="as_of", default=None, help="retrieval as-of date (default: --date)")
    parser.add_argument("--grade", default=None, help="retrieval filter by evidence grade")
    parser.add_argument("--status", default=None, help="retrieval filter by claim status")
    args = parser.parse_args(argv)

    day = str(args.date)
    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    claims_dir = out_dir / "claims"
    entities_dir = out_dir / "entities"
    contradictions_dir = out_dir / "contradictions"

    try:
        feed_items = parse_claim_feed(args.claims) if args.claims else []
    except KnowledgeError as exc:
        print(f"error: {exc}")
        return 2

    problems = []
    derived = build_derived_claims(APEX, day, problems)
    literature = build_literature_claims(APEX, day)
    try:
        feed = build_feed_claims(feed_items, APEX, day)
    except KnowledgeError as exc:
        print(f"error: {exc}")
        return 2

    candidates = []
    by_id = {}
    for claim in derived + literature + feed:
        existing = by_id.get(claim["claim_id"])
        if existing is not None:
            if not same_claim_content(existing, claim):
                problems.append(f"claim id collision with differing content: {claim['claim_id']}")
            continue
        by_id[claim["claim_id"]] = claim
        candidates.append(claim)

    if problems:
        print("error: knowledge base sources broken — nothing written:")
        for problem in problems:
            print("  " + problem)
        return 1

    try:
        existing_claims = load_claims(claims_dir)
        existing_contradictions = load_contradictions(contradictions_dir)
    except KnowledgeError as exc:
        print(f"error: {exc}")
        return 1

    known_ids = {claim["claim_id"] for claim in existing_claims} | set(by_id)
    for claim in candidates:
        supersedes = claim.get("supersedes")
        if supersedes and supersedes not in known_ids:
            print(f"error: claim {claim['claim_id']} supersedes unknown claim {supersedes}")
            return 2

    all_claims = existing_claims + candidates
    contradictions = detect_contradictions(all_claims)
    links = contradiction_links(contradictions)
    for claim in candidates:
        claim["contradictions"] = links.get(claim["claim_id"], [])
        validate(claim)

    conflicts = check_claim_conflicts(claims_dir, candidates)
    if conflicts:
        print("error: immutable claim conflicts — nothing written:")
        for conflict in conflicts:
            print("  " + conflict)
        return 1

    claims_written = claims_skipped = 0
    for claim in sorted(candidates, key=lambda item: item["claim_id"]):
        outcome = record_claim(claims_dir, claim)
        if outcome == "written":
            claims_written += 1
        else:
            claims_skipped += 1

    known_contradictions = {con["contradiction_id"] for con in existing_contradictions}
    con_written = con_skipped = 0
    for contradiction in contradictions:
        if contradiction["contradiction_id"] in known_contradictions:
            con_skipped += 1
            continue
        outcome = record_contradiction(contradictions_dir, contradiction)
        if outcome == "written":
            con_written += 1
        else:
            con_skipped += 1

    all_claims = load_claims(claims_dir)
    entities = build_entities(all_claims)
    write_entities(entities_dir, entities)
    all_contradictions = load_contradictions(contradictions_dir)
    index = build_index(day, all_claims, entities, all_contradictions)
    write_index(out_dir, index)

    counts = index["counts"]
    print(f"knowledge base | as_of {day} | out {out_dir}")
    print(f"claims: +{claims_written} written | {claims_skipped} duplicate(s) skipped")
    print(f"contradictions: +{con_written} written | {con_skipped} duplicate(s) skipped")
    print(
        f"  total: {counts['claims']} claim(s) | {counts['entities']} entities | "
        f"open contradictions: {counts['contradictions']['open']}"
    )
    print("  grades: " + " ".join(f"{key}={value}" for key, value in counts["by_grade"].items()))
    print("  statuses: " + " ".join(f"{key}={value}" for key, value in counts["by_status"].items()))

    if args.query:
        try:
            result = retrieve_store(
                out_dir,
                args.query,
                as_of=args.as_of or day,
                grade=args.grade,
                status=args.status,
            )
        except KnowledgeError as exc:
            print(f"error: {exc}")
            return 2
        print(f"retrieve: '{result['query']}' as_of {result['as_of']} | {result['count']} match(es)")
        for row in result["results"]:
            print(
                f"  {row['claim_id']} [{row['evidence_grade']}/{row['status']}] "
                f"as_of {row['valid_as_of']} | {row['statement']}"
            )
            print(f"    sources: {len(row['sources'])} | contradictions: {len(row['contradictions'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
