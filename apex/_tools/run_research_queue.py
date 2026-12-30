"""Entry point: 09.10 research question queue — prioritised open questions.

Run from the apex/ workspace root:

    python _tools/run_research_queue.py --date 2026-12-29
    python _tools/run_research_queue.py --date 2026-12-29 --questions path/to/questions.json
    python _tools/run_research_queue.py --date 2026-12-29 --out-dir some/tmp/dir --no-write

Reads (all optional; an absent source contributes zero questions):
  07.02 validation     07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json (latest <= --date)
  07.01 hypotheses     07_strategy/01_hypothesis_registry/registry/<hypothesis_id>.json (blocked ones)
  06.09 calibration    06_forecasting/09_calibration/forecast/<pair>/<date>.json (skill <= 0)
  06.10 abstention     06_forecasting/10_abstention/uncertainty/<pair>/<date>.json (decision no_trade)
  09.01 experiments    09_learning_eval/01_experiment_registry/experiments/index.json (duplicate / novelty check)
  09.04 drift alerts   09_learning_eval/04_drift_detection/alerts/<date>.jsonl
  09.05 decay reports  09_learning_eval/05_decay_monitor/decay/<date>.json
  09.08 mistakes       09_learning_eval/08_cost_mistake_ledger/mistakes/<yyyy-mm>.jsonl
  09.09 claims         09_learning_eval/09_knowledge_base/claims/<claim_id>.json (ungraded only)
  manual feed          --questions <json> (array or JSONL of manual questions)
  existing questions   questions/*.json, questions/resolutions/*.json (immutable; idempotent resume)

Writes:
  09_learning_eval/10_research_question_queue/questions/<question_id>.json     (apex.research.question/v1)
  09_learning_eval/10_research_question_queue/questions/resolutions/<id>.json  (apex.research.resolution/v1)
  09_learning_eval/10_research_question_queue/queue/<date>.json                (apex.research.queue/v1)

Exit codes: 0 ok; 1 source/registry broken (conflict, unreadable record) — nothing
written; 2 unusable input (bad --questions feed) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from research_question_queue import (  # noqa: E402
    QueueError,
    QueueSpec,
    build_manual_question,
    build_queue,
    check_conflicts,
    load_questions,
    load_resolutions,
    load_state,
    questions_from_state,
    reconcile_answers,
    write_question,
    write_queue,
    write_resolution,
)

COMPONENT = APEX / "09_learning_eval" / "10_research_question_queue"


def load_feed(path):
    if not path:
        return [], None
    source = Path(path)
    if not source.exists():
        return None, f"--questions feed not found: {source}"
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"--questions feed unreadable: {exc}"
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
        return None, f"--questions feed unreadable: {exc}"
    return items, None


def describe(written_count, duplicate_count, resolution_count, skipped, queue, queue_path, dry_run):
    counts = queue["by_source"]
    print(
        f"research question queue | as_of {queue['as_of']} | status {queue['status']} | "
        f"open {queue['open_count']} | total {queue['total']}"
    )
    print(
        f"  question(s) written +{written_count} | {duplicate_count} duplicate(s) skipped | "
        f"resolutions +{resolution_count} | queue {'(dry run)' if dry_run else queue_path}"
    )
    if counts:
        print("  by source: " + " ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    if queue.get("by_status"):
        print("  by status: " + " ".join(f"{key}={value}" for key, value in sorted(queue["by_status"].items())))
    if skipped:
        print(f"  skipped: {len(skipped)} unavailable validation record(s) — hypothesis blocked (covered by blocked_hypothesis)")
    if not queue["total"]:
        print("  queue_empty: koi upstream source question nahi deta — koi question invent nahi hua")
    for entry in queue["top"]:
        target = " ".join(piece for piece in (entry.get("instrument"), entry.get("horizon")) if piece)
        print(
            f"  {entry['rank']:>2}. [{entry['score']:.4f}] {entry['source']}"
            f"{(' | ' + target) if target else ''} — {entry['question']}"
        )
    print(f"  queue_hash: {queue['queue_hash']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="09.10 research question queue — prioritised open questions")
    ap.add_argument("--date", default=_date.today().isoformat(), help="queue date; sources after it are ignored")
    ap.add_argument("--out-dir", default=None, help="override the component folder (questions/ + queue/)")
    ap.add_argument("--questions", default=None, help="JSON/JSONL feed of manual questions")
    ap.add_argument("--top", type=int, default=10, help="how many ranked questions the day queue lists")
    ap.add_argument("--no-write", action="store_true", help="print the queue without writing anything")
    args = ap.parse_args(argv)

    day = args.date
    if args.top < 1:
        print("ERROR: --top must be at least 1 — nothing written")
        return 2
    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    questions_dir = out_dir / "questions"
    queue_dir = out_dir / "queue"

    spec = QueueSpec(top_n=args.top)
    state = load_state(APEX, day)
    if state["problems"]:
        for problem in state["problems"]:
            print(f"ERROR: {problem}")
        print("nothing written")
        return 1

    questions, skipped = questions_from_state(state, day, APEX, spec)

    items, feed_problem = load_feed(args.questions)
    if feed_problem:
        print(f"ERROR: {feed_problem} — nothing written")
        return 2
    feed_ref = Path(args.questions).name if args.questions else "manual"
    for item in items:
        try:
            questions.append(build_manual_question(item, feed_ref, day, spec))
        except QueueError as exc:
            print(f"ERROR: manual question: {exc} — nothing written")
            return 2

    unique, seen = [], set()
    for question in questions:
        if question["question_id"] in seen:
            continue
        seen.add(question["question_id"])
        unique.append(question)
    unique.sort(key=lambda record: record["question_id"])

    existing = load_questions(questions_dir)
    existing_resolutions = load_resolutions(questions_dir)

    conflicts = check_conflicts(existing, unique, "question")
    all_questions = list(existing)
    existing_ids = {record["question_id"] for record in existing}
    for record in unique:
        if record["question_id"] not in existing_ids:
            all_questions.append(record)
    all_resolutions = list(existing_resolutions)
    resolved_ids = {record["question_id"] for record in all_resolutions}
    for record in reconcile_answers(all_questions, state, day, APEX):
        if record["question_id"] in resolved_ids:
            conflicts.extend(
                check_conflicts(
                    [item for item in existing_resolutions if item["question_id"] == record["question_id"]],
                    [record],
                    "resolution",
                )
            )
            continue
        all_resolutions.append(record)
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict}")
        print("nothing written — questions are immutable (existing records are never overwritten)")
        return 1

    all_questions.sort(key=lambda record: record["question_id"])
    all_resolutions.sort(key=lambda record: record["question_id"])
    existing_resolution_ids = {record["question_id"] for record in existing_resolutions}
    new_resolutions_list = [
        record for record in all_resolutions if record["question_id"] not in existing_resolution_ids
    ]

    written, duplicates = 0, 0
    new_resolutions = 0
    if not args.no_write:
        for record in unique:
            try:
                status = write_question(questions_dir, record)
            except QueueError as exc:
                print(f"ERROR: {exc} — nothing further written")
                return 1
            if status == "written":
                written += 1
            else:
                duplicates += 1
        for record in new_resolutions_list:
            try:
                status = write_resolution(questions_dir, record)
            except QueueError as exc:
                print(f"ERROR: {exc} — nothing further written")
                return 1
            if status == "written":
                new_resolutions += 1
    else:
        written = len([record for record in unique if record["question_id"] not in existing_ids])
        duplicates = len(unique) - written
        new_resolutions = len(new_resolutions_list)

    queue = build_queue(all_questions, all_resolutions, day, spec)
    queue_path = None
    if not args.no_write:
        queue_path = write_queue(queue_dir, queue)

    describe(written, duplicates, new_resolutions, skipped, queue, queue_path, args.no_write)
    return 0


if __name__ == "__main__":
    sys.exit(main())
