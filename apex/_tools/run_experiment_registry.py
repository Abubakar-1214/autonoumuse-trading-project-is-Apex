"""Entry point: 09.01 experiment registry + research memory.

Run from the apex/ workspace root:

    python _tools/run_experiment_registry.py --date 2026-12-29
    python _tools/run_experiment_registry.py --date 2026-12-29 --experiments path/to/experiments.json
    python _tools/run_experiment_registry.py --date 2026-12-29 --out-dir some/tmp/dir

Reads:
  07.02 validation  07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json  (latest <= --date)
  07.01 hypothesis  07_strategy/01_hypothesis_registry/registry/<hypothesis_id>.json
  07.06 cost model  07_strategy/06_cost_model/cost/<instrument>/<date>.json  (evidence link)
  07.10 decisions   07_strategy/10_decision_gate/decision/<instrument>/<date>.json  (all dates <= --date)
  08.05 fills       08_risk_execution/05_fill_tracking/fills/<date>.jsonl  (outcome link — none today)
  08.06 trades      08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json  (outcome link — none today)
  bars fixtures     tests/fixtures/mt5_eurusd_d1_long.json, tests/fixtures/mt5_xauusd_d1.json
  explicit feed     --experiments <json> (array or JSONL of experiment inputs)
  existing records  experiments/*.json, episodes/*.json (idempotent resume; never overwritten)

Writes:
  09_learning_eval/01_experiment_registry/experiments/<experiment_id>.json  (apex.experiment.record/v1)
  09_learning_eval/01_experiment_registry/experiments/index.json            (apex.experiment.index/v1)
  09_learning_eval/01_experiment_registry/episodes/<episode_id>.json        (apex.memory.episode/v1)

Exit codes: 0 ok; 1 registry/source broken (conflict, unreadable record) — nothing
overwritten; 2 unusable input (bad --experiments feed) — nothing written.
"""

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

import apexpath

APEX = apexpath.bootstrap()

sys.path.insert(0, str(APEX / "_shared"))

from experiment_registry import (  # noqa: E402
    RegistryError,
    build_episode,
    build_feed_experiment,
    build_index,
    build_validation_experiment,
    check_conflicts,
    code_version,
    find_outcome,
    load_experiments,
    record_episode,
    record_experiment,
    write_index,
)

COMPONENT = APEX / "09_learning_eval" / "01_experiment_registry"
VALIDATION_DIR = APEX / "07_strategy" / "02_research_protocol" / "validation"
HYPOTHESIS_DIR = APEX / "07_strategy" / "01_hypothesis_registry" / "registry"
DECISION_DIR = APEX / "07_strategy" / "10_decision_gate" / "decision"
COST_DIR = APEX / "07_strategy" / "06_cost_model" / "cost"


def read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_dated(folder, day):
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = [(path.stem, path) for path in sorted(folder.glob("*.json")) if path.stem <= day]
    if not dated:
        return None, None
    return dated[-1]


def collect_validation_experiments(day, root, code_ver):
    experiments = []
    problems = []
    if not VALIDATION_DIR.exists():
        return experiments, problems
    for hyp_dir in sorted(path for path in VALIDATION_DIR.iterdir() if path.is_dir()):
        _, path = latest_dated(hyp_dir, day)
        if path is None:
            continue
        record = read_json(path)
        if not isinstance(record, dict):
            problems.append(f"validation record unreadable: {hyp_dir.name}/{path.name}")
            continue
        hypothesis_id = record.get("hypothesis_id") or hyp_dir.name
        hypothesis_path = HYPOTHESIS_DIR / f"{hypothesis_id}.json"
        hypothesis = read_json(hypothesis_path) if hypothesis_path.exists() else None
        instrument = record.get("instrument")
        cost_path = latest_dated(COST_DIR / str(instrument), day)[1] if instrument else None
        try:
            experiment = build_validation_experiment(
                record,
                root=root,
                source_path=path,
                hypothesis=hypothesis if isinstance(hypothesis, dict) else None,
                hypothesis_path=hypothesis_path if isinstance(hypothesis, dict) else None,
                cost_path=cost_path,
                code_ver=code_ver,
            )
        except RegistryError as exc:
            problems.append(f"validation record {hyp_dir.name}/{path.name}: {exc}")
            continue
        experiments.append(experiment)
    return experiments, problems


def collect_episodes(day, root):
    episodes = []
    problems = []
    if not DECISION_DIR.exists():
        return episodes, problems
    for instrument_dir in sorted(path for path in DECISION_DIR.iterdir() if path.is_dir()):
        for path in sorted(instrument_dir.glob("*.json")):
            if path.stem > day:
                continue
            record = read_json(path)
            if not isinstance(record, dict):
                problems.append(f"decision record unreadable: {instrument_dir.name}/{path.name}")
                continue
            outcome = find_outcome(root, record)
            try:
                episode = build_episode(record, root=root, source_path=path, outcome=outcome)
            except RegistryError as exc:
                problems.append(f"decision record {instrument_dir.name}/{path.name}: {exc}")
                continue
            episodes.append(episode)
    return episodes, problems


def load_feed(path):
    if not path:
        return [], None
    folder = Path(path)
    if not folder.exists():
        return None, f"--experiments feed not found: {folder}"
    try:
        text = folder.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"--experiments feed unreadable: {exc}"
    stripped = text.strip()
    if not stripped:
        return [], None
    try:
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            items = parsed if isinstance(parsed, list) else [parsed]
        else:
            items = [json.loads(line) for line in stripped.splitlines() if line.strip()]
    except ValueError as exc:
        return None, f"--experiments feed unreadable: {exc}"
    return items, None


def describe_written(written_exps, written_eps, exp_dup, ep_dup, index, index_path):
    print(
        f"experiment registry: +{len(written_exps)} experiment(s) written | {exp_dup} duplicate(s) skipped | "
        f"+{len(written_eps)} episode(s) written | {ep_dup} duplicate(s) skipped"
    )
    print(f"  on disk: {index['total_experiments']} experiment(s), {index['total_episodes']} episode(s)")
    for record in written_exps:
        outcome = record.get("outcome") or {}
        print(
            f"  [{record['experiment_id']}] {record['kind']} {record.get('instrument')} {record.get('horizon')} "
            f"{record.get('variant')} -> {outcome.get('verdict')} ({record.get('status')})"
        )
    for record in written_eps:
        decision = (record.get("pre_snapshot") or {}).get("decision")
        print(
            f"  [{record['episode_id']}] {record.get('instrument')} {record.get('as_of')} "
            f"decision {decision} outcome {'attached' if record.get('outcome') else 'null'} ({record.get('status')})"
        )
    counts = index["counts"]

    def fmt(bucket):
        return " ".join(f"{key}={value}" for key, value in sorted(bucket.items())) or "none"

    print(f"  kinds: {fmt(counts['by_kind'])}")
    print(f"  verdicts: {fmt(counts['by_verdict'])}")
    print(f"  statuses: {fmt(counts['by_status'])}")
    print(f"  episodes: {fmt(counts['episodes_by_status'])} | by decision: {fmt(counts['episodes_by_decision'])}")
    print(
        f"  missing outcome: experiments {index['missing_outcome']['experiments']} | "
        f"episodes {index['missing_outcome']['episodes']} | total {index['missing_outcome']['total']}"
    )
    print(f"  index: {index_path}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="09.01 experiment registry — immutable experiment + episode memory")
    ap.add_argument("--date", default=_date.today().isoformat(), help="data date for dated lookups")
    ap.add_argument("--out-dir", default=None, help="override the registry folder (experiments/ + episodes/)")
    ap.add_argument("--experiments", default=None, help="JSON/JSONL feed of extra experiment records")
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir) if args.out_dir else COMPONENT
    exp_dir = out_dir / "experiments"
    ep_dir = out_dir / "episodes"
    root = APEX

    code_ver = code_version(root)
    experiments, problems = collect_validation_experiments(args.date, root, code_ver)
    feed, feed_problem = load_feed(args.experiments)
    if feed_problem:
        print(f"ERROR: {feed_problem} — nothing written")
        return 2
    for item in feed:
        try:
            experiments.append(build_feed_experiment(item, root=root, code_ver=code_ver))
        except RegistryError as exc:
            problems.append(f"feed experiment: {exc}")
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}")
        print("nothing written")
        return 1

    seen = set()
    unique_experiments = []
    for record in experiments:
        if record["experiment_id"] in seen:
            continue
        seen.add(record["experiment_id"])
        unique_experiments.append(record)
    unique_experiments.sort(key=lambda record: record["experiment_id"])

    episodes, episode_problems = collect_episodes(args.date, root)
    if episode_problems:
        for problem in episode_problems:
            print(f"ERROR: {problem}")
        print("nothing written")
        return 1
    episodes.sort(key=lambda record: record["episode_id"])

    conflicts = check_conflicts(exp_dir, unique_experiments, "experiment_id")
    conflicts += check_conflicts(ep_dir, episodes, "episode_id")
    if conflicts:
        for conflict in conflicts:
            print(f"ERROR: {conflict}")
        print("nothing written — registry is immutable (existing records are never overwritten)")
        return 1

    written_exps, exp_dup = [], 0
    for record in unique_experiments:
        try:
            status = record_experiment(exp_dir, record)
        except RegistryError as exc:
            print(f"ERROR: {exc} — nothing further written")
            return 1
        if status == "written":
            written_exps.append(record)
        else:
            exp_dup += 1
    written_eps, ep_dup = [], 0
    for record in episodes:
        try:
            status = record_episode(ep_dir, record)
        except RegistryError as exc:
            print(f"ERROR: {exc} — nothing further written")
            return 1
        if status == "written":
            written_eps.append(record)
        else:
            ep_dup += 1

    try:
        index = build_index(exp_dir, ep_dir, args.date)
        index_path = write_index(exp_dir, index)
        load_experiments(exp_dir)
    except RegistryError as exc:
        print(f"ERROR: registry index failed — {exc}")
        return 1

    describe_written(written_exps, written_eps, exp_dup, ep_dup, index, index_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
