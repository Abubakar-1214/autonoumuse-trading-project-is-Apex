"""Entry point: 09.06 retraining queue and continual learning gate.

Run from the apex/ workspace root:

    python _tools/run_retraining_queue.py --date 2026-12-29
    python _tools/run_retraining_queue.py --date 2026-12-29 --candidate path/to/candidate.json
    python _tools/run_retraining_queue.py --date 2026-12-29 --approval path/to/approval.json
    python _tools/run_retraining_queue.py --date 2026-12-29 --threshold 0.0 --no-write

Reads (all optional; an absent source contributes zero triggers):
  09.04 drift alerts    09_learning_eval/04_drift_detection/alerts/<date>.jsonl
  09.05 decay reports   09_learning_eval/05_decay_monitor/decay/<date>.json
  09.10 research queue  09_learning_eval/10_research_question_queue/questions/<question_id>.json
  07.04 strategy library 07_strategy/04_strategy_library/library/index.json
  09.03 replays         09_learning_eval/03_backtest_replay/replays/<replay_id>.json
  09.02 eval runs       09_learning_eval/02_evaluation_harness/evals/<date>.json
  Layer 10 registry     10_governance/model_registry/index.json (absent today)
  manual candidate feed --candidate <json>
  human approval        approvals/<candidate_id>.json + --approval <json>

Writes (default output dir 09_learning_eval/06_retraining_queue):
  candidates/<candidate_id>.json   apex.retrain.candidate/v1
  promotions/<promotion_id>.json   apex.retrain.promotion/v1
  queue/<date>.json                apex.retrain.queue/v1

Exit codes: 0 ok; 1 source/registry conflict or unreadable record — nothing written;
2 unusable input (bad --date / --threshold / --candidate / --approval) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from retraining_queue import (  # noqa: E402
    RetrainError,
    RetrainingSpec,
    build_candidate,
    build_queue,
    check_conflicts,
    collect_triggers,
    evaluate_promotion,
    load_approvals,
    load_candidates,
    load_promotions,
    load_state,
    manual_trigger_from_request,
    validate_approval,
    validate_manual_request,
    write_candidate,
    write_promotion,
    write_queue,
)

COMPONENT = APEX / "09_learning_eval" / "06_retraining_queue"


def load_feed(path, label):
    if not path:
        return [], None
    source = Path(path)
    if not source.exists():
        return None, f"{label} feed not found: {source}"
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"{label} feed unreadable: {exc}"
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
        return None, f"{label} feed unreadable: {exc}"
    return items, None


def request_from_trigger(trigger):
    return {
        "kind": trigger.get("kind") or "strategy",
        "instrument": trigger.get("instrument"),
        "config": {"trigger_type": trigger.get("type"), "source_ref": trigger.get("source_ref")},
    }


def effective_candidate(candidate, promotions_by_candidate):
    promotion = promotions_by_candidate.get(candidate.get("candidate_id"))
    if not promotion:
        return candidate
    status = promotion.get("status")
    mapped = "approved" if status == "promoted" else ("rejected" if status == "rejected" else "blocked")
    clone = dict(candidate)
    clone["status"] = mapped
    clone["reason"] = promotion.get("reason")
    return clone


def describe(queue, written, duplicates, promotions_written, promotions_duplicates, queue_path, dry_run):
    counts = queue["counts"]
    print(
        f"retraining queue | as_of {queue['as_of']} | status {queue['status']} | "
        f"triggers {counts['triggers']} | candidates {counts['candidates']}"
    )
    print(
        f"  candidate(s) written +{written} | {duplicates} duplicate(s) skipped | "
        f"promotion(s) +{promotions_written} | {promotions_duplicates} duplicate(s) | "
        f"queue {'(dry run)' if dry_run else queue_path}"
    )
    if counts.get("by_trigger_type"):
        print("  by trigger type: " + " ".join(f"{key}={value}" for key, value in sorted(counts["by_trigger_type"].items())))
    if counts.get("by_status"):
        print("  by candidate status: " + " ".join(f"{key}={value}" for key, value in sorted(counts["by_status"].items())))
    if not counts["candidates"]:
        print(f"  queue_empty: {queue['reason']}")
    for entry in queue["candidates"]:
        print(
            f"  - {entry['candidate_id']} | {entry['kind']} {entry.get('instrument') or 'n/a'} | "
            f"status {entry['status']} | champion {entry.get('champion_version') or 'null'} | "
            f"delta {entry.get('champion_delta')} | shadow_ok {entry['shadow_ok']} | reason {entry.get('reason')}"
        )
    print(f"  queue_id: {queue['queue_id']} | queue_hash: {queue['queue_hash']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="09.06 retraining queue and continual learning gate")
    ap.add_argument("--date", default=_date.today().isoformat(), help="queue date; sources after it are ignored")
    ap.add_argument("--candidate", default=None, help="JSON/JSONL feed of manual candidate requests")
    ap.add_argument("--approval", default=None, help="JSON approval record (candidate_id, approved_by human, approved_at, decision)")
    ap.add_argument("--threshold", type=float, default=0.0, help="minimum champion_delta strictly above this to pass")
    ap.add_argument("--out-dir", default=None, help="override the component folder (queue/ candidates/ promotions/ approvals/)")
    ap.add_argument("--no-write", action="store_true", help="print the result without writing anything")
    args = ap.parse_args(argv)

    try:
        day = _date.fromisoformat(str(args.date)[:10]).isoformat()
    except ValueError:
        print(f"unusable input: bad --date {args.date!r} (expected YYYY-MM-DD) — nothing written")
        return 2
    if args.threshold < 0 or args.threshold != args.threshold:
        print("unusable input: --threshold must be a number >= 0 — nothing written")
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    candidates_dir = out_dir / "candidates"
    promotions_dir = out_dir / "promotions"
    queue_dir = out_dir / "queue"
    approvals_dir = out_dir / "approvals"
    spec = RetrainingSpec(threshold=args.threshold)

    state = load_state(APEX, day)
    if state["problems"]:
        for problem in state["problems"]:
            print(f"ERROR: {problem}")
        print("nothing written")
        return 1

    triggers = collect_triggers(state, day, APEX)
    pairs = [(trigger, request_from_trigger(trigger)) for trigger in triggers]

    items, feed_problem = load_feed(args.candidate, "--candidate")
    if feed_problem:
        print(f"ERROR: {feed_problem} — nothing written")
        return 2
    feed_ref = Path(args.candidate).name if args.candidate else "manual"
    for item in items:
        try:
            validate_manual_request(item)
            trigger = manual_trigger_from_request(item, feed_ref, day)
        except RetrainError as exc:
            print(f"ERROR: manual candidate: {exc} — nothing written")
            return 2
        pairs.append((trigger, item))

    deduped_pairs, seen_triggers = [], set()
    for trigger, request in pairs:
        if trigger["trigger_id"] in seen_triggers:
            continue
        seen_triggers.add(trigger["trigger_id"])
        deduped_pairs.append((trigger, request))

    built_candidates = []
    for trigger, request in deduped_pairs:
        try:
            built_candidates.append(build_candidate(request, trigger, state, day, APEX, spec))
        except RetrainError as exc:
            print(f"ERROR: candidate: {exc} — nothing written")
            return 2

    approvals = load_approvals(approvals_dir)
    for candidate_id, record in list(approvals.items()):
        try:
            approvals[candidate_id] = validate_approval(record, day)
        except RetrainError as exc:
            print(f"ERROR: stored approval {candidate_id}: {exc} — nothing written")
            return 1
    approval_items, approval_problem = load_feed(args.approval, "--approval")
    if approval_problem:
        print(f"ERROR: {approval_problem} — nothing written")
        return 2
    for item in approval_items:
        try:
            approval = validate_approval(item, day)
        except RetrainError as exc:
            print(f"ERROR: approval: {exc} — nothing written")
            return 2
        existing = approvals.get(approval["candidate_id"])
        if existing is not None and existing != approval:
            print(f"ERROR: approval for {approval['candidate_id']} differs from the stored approval record — nothing written")
            return 1
        approvals[approval["candidate_id"]] = approval

    existing_candidates = [
        record
        for record in load_candidates(candidates_dir)
        if str(record.get("created_as_of") or "")[:10] <= day
    ]
    existing_promotions = [
        record
        for record in load_promotions(promotions_dir)
        if str(record.get("created_as_of") or "")[:10] <= day
    ]

    all_candidates = list(existing_candidates)
    existing_candidate_ids = {record["candidate_id"] for record in existing_candidates}
    for candidate in built_candidates:
        if candidate["candidate_id"] not in existing_candidate_ids:
            all_candidates.append(candidate)
    all_candidates.sort(key=lambda record: record["candidate_id"])

    new_promotions = []
    promotions_by_candidate = {}
    for promotion in existing_promotions:
        promotions_by_candidate[promotion["candidate_id"]] = promotion
    for candidate in all_candidates:
        approval = approvals.get(candidate["candidate_id"])
        if approval is None:
            continue
        promotion, _updated = evaluate_promotion(candidate, approval, state, day, spec)
        if promotion is None:
            continue
        new_promotions.append(promotion)
        promotions_by_candidate[candidate["candidate_id"]] = promotion

    conflicts = check_conflicts(existing_candidates, built_candidates, "candidate")
    conflicts.extend(check_conflicts(existing_promotions, new_promotions, "promotion"))
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict}")
        print("nothing written — candidate and promotion records are immutable")
        return 1

    written, duplicates = 0, 0
    promotions_written, promotions_duplicates = 0, 0
    if not args.no_write:
        for record in built_candidates:
            try:
                status = write_candidate(candidates_dir, record)
            except RetrainError as exc:
                print(f"ERROR: {exc} — nothing further written")
                return 1
            if status == "written":
                written += 1
            else:
                duplicates += 1
        for record in new_promotions:
            try:
                status = write_promotion(promotions_dir, record)
            except RetrainError as exc:
                print(f"ERROR: {exc} — nothing further written")
                return 1
            if status == "written":
                promotions_written += 1
            else:
                promotions_duplicates += 1
    else:
        written = len([record for record in built_candidates if record["candidate_id"] not in existing_candidate_ids])
        duplicates = len(built_candidates) - written
        existing_promotion_ids = {record["promotion_id"] for record in existing_promotions}
        promotions_written = len([record for record in new_promotions if record["promotion_id"] not in existing_promotion_ids])
        promotions_duplicates = len(new_promotions) - promotions_written

    triggered_ids = {trigger["trigger_id"] for trigger in triggers}
    all_triggers = list(triggers)
    for candidate in all_candidates:
        trigger = candidate.get("trigger")
        if isinstance(trigger, dict) and trigger.get("trigger_id") not in triggered_ids:
            triggered_ids.add(trigger.get("trigger_id"))
            all_triggers.append(trigger)

    effective = [effective_candidate(candidate, promotions_by_candidate) for candidate in all_candidates]
    queue = build_queue(all_triggers, effective, day, spec)
    queue_path = None
    if not args.no_write:
        queue_path = write_queue(queue_dir, queue)

    describe(queue, written, duplicates, promotions_written, promotions_duplicates, queue_path, args.no_write)
    return 0


if __name__ == "__main__":
    sys.exit(main())
