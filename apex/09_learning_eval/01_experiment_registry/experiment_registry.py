"""Experiment registry + research memory (09.01).

Contract: apex/09_learning_eval/01_experiment_registry/CONTEXT.md

Pure Python, stdlib only, zero LLM, deterministic. The registry is the memory
every later Layer 09 component reads: what experiment was tried, on which data
snapshot, with which code and config digest, and what the upstream evaluation
recorded. Four rules never bend:

    immutable         an existing record file is never edited or rewritten; a
                      correction is a new record carrying `supersedes`
    deterministic id  experiment_id = exp-<sha256(hypothesis|instrument|
                      horizon|data_hash|config_digest)[:16]>; same input -> same
                      id -> duplicate skip; an id collision with different
                      content raises RegistryError (nothing overwritten)
    copy, not invent  result_summary copies the upstream record's verdict,
                      metrics and checks; missing data stays `unavailable`,
                      outcome stays null — no number is recomputed or invented
    pre-snapshot      an episode's pre_snapshot is frozen with a digest;
                      outcome and post_review are separate records that can
                      never rewrite the rationale (the digest is checked)

Layer 09 has no gate authority: this module records evidence and memory. It
never promotes, approves or changes a strategy, limit, or live behaviour.

Today on disk: 33 validation records (0 validated, 8 rejected, 10 thin, 15
unavailable) and 2 no_trade decision records (0 fills, 0 trades) — so the
registry honestly holds 33 validation experiments and 2 open episodes with
outcome null.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from records import (
    EXPERIMENT_INDEX,
    EXPERIMENT_RECORD,
    MEMORY_EPISODE,
    MEMORY_OUTCOME,
    MEMORY_POST_REVIEW,
    stamp,
    validate,
)

EXPERIMENT_KINDS = ("validation", "backtest", "eval", "manual")
EXPERIMENT_STATUSES = ("recorded", "unavailable", "no_experiments")
EPISODE_STATUSES = ("open", "closed", "reviewed")

BARS_FIXTURES = {
    "EURUSD": "tests/fixtures/mt5_eurusd_d1_long.json",
    "XAUUSD": "tests/fixtures/mt5_xauusd_d1.json",
}

DEFAULT_CODE_MODULES = (
    "_shared/records.py",
    "07_strategy/01_hypothesis_registry/hypothesis_registry.py",
    "07_strategy/02_research_protocol/research_protocol.py",
)

# record refs that may link a fill or trade back to a decision
REFERENCE_KEYS = ("decision_id", "decision_ref", "intent_ref", "intent_id")

LIMITS = {
    "immutable_records": "an existing experiment/episode/outcome/review file is never edited; a correction is a new record with supersedes",
    "deterministic_id": "same input -> same experiment_id / episode_id; a duplicate is skipped, a differing id collision is refused",
    "copy_not_recompute": "result_summary copies the upstream validation record (verdict, metrics, checks); nothing is recomputed",
    "honest_missing": "missing data stays unavailable and outcome stays null; no number is invented",
    "pre_snapshot_frozen": "episode pre_snapshot is frozen with a sha256 digest; outcome and post_review are separate records and cannot rewrite it",
    "no_look_ahead": "created_as_of comes from the source record; sources dated after --date are ignored; no wall clock is read",
    "no_gate_authority": "the registry remembers experiments and decisions only; it never promotes, approves or changes live behaviour",
    "code_version_best_effort": "there is no git repo: code_version is the sha256 of the relevant module files (null + reason when a module is missing)",
}


class RegistryError(RuntimeError):
    """Raised when a registry record cannot be trusted or would break immutability."""


@dataclass(frozen=True)
class RegistrySpec:
    kinds: tuple = EXPERIMENT_KINDS
    experiment_statuses: tuple = EXPERIMENT_STATUSES
    episode_statuses: tuple = EPISODE_STATUSES
    bars_fixtures: dict = None
    dir_experiments: str = "experiments"
    dir_episodes: str = "episodes"

    def to_dict(self):
        return {
            "kinds": list(self.kinds),
            "experiment_statuses": list(self.experiment_statuses),
            "episode_statuses": list(self.episode_statuses),
            "bars_fixtures": dict(self.bars_fixtures or BARS_FIXTURES),
            "dir_experiments": self.dir_experiments,
            "dir_episodes": self.dir_episodes,
            "schemas": [
                EXPERIMENT_RECORD,
                MEMORY_EPISODE,
                MEMORY_OUTCOME,
                MEMORY_POST_REVIEW,
                EXPERIMENT_INDEX,
            ],
        }


# --------------------------------------------------------------------- helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def short_digest(value, length=16):
    text = value if isinstance(value, str) else canonical_json(value)
    return sha256_hex(text)[:length]


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rel_path(root, path):
    root = Path(root).resolve()
    target = Path(path).resolve()
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        return target.as_posix()


def _inc(bucket, key):
    key = "<none>" if key is None else key
    bucket[key] = bucket.get(key, 0) + 1


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------ snapshots/version


def _bar_time(bar):
    if isinstance(bar, dict):
        value = bar.get("time") or bar.get("ts") or bar.get("date")
    else:
        value = bar
    return str(value)[:10] if value is not None else None


def bars_snapshot(root, instrument):
    """Data snapshot of the daily-bar fixture for an instrument (hash of file bytes)."""
    rel = BARS_FIXTURES.get(str(instrument).upper()) if instrument else None
    empty = {
        "path": rel,
        "hash": None,
        "rows": None,
        "first": None,
        "last": None,
        "available": False,
    }
    if rel is None:
        empty["reason"] = f"no bar fixture mapped for instrument {instrument!r}"
        return empty
    path = Path(root) / rel
    if not path.exists():
        empty["reason"] = f"bar fixture not found: {rel}"
        return empty
    parsed = _read_json(path)
    bars = parsed.get("bars") if isinstance(parsed, dict) else parsed
    if not isinstance(bars, list) or not bars:
        empty["reason"] = f"bar fixture has no bars: {rel}"
        return empty
    return {
        "path": rel,
        "hash": file_digest(path),
        "rows": len(bars),
        "first": _bar_time(bars[0]),
        "last": _bar_time(bars[-1]),
        "available": True,
        "reason": None,
    }


def normalise_snapshot(snapshot, *, instrument=None, root=None):
    """Fill missing snapshot keys so the experiment record always has the same shape."""
    snap = snapshot if isinstance(snapshot, dict) else {}
    out = {
        "path": snap.get("path"),
        "hash": snap.get("hash"),
        "rows": snap.get("rows"),
        "first": snap.get("first"),
        "last": snap.get("last"),
        "available": bool(snap.get("available", snap.get("hash") is not None)),
        "reason": snap.get("reason"),
    }
    if not out["available"] and not out["path"] and root is not None and instrument:
        fallback = bars_snapshot(root, instrument)
        if fallback.get("available"):
            out = fallback
    return out


def code_version(root, modules=None):
    """Best-effort code version: sha256 per module file + one digest over them."""
    modules = tuple(modules) if modules is not None else DEFAULT_CODE_MODULES
    root = Path(root)
    entries = []
    for rel in sorted(modules):
        path = root / rel
        if path.exists() and path.is_file():
            entries.append({"path": rel, "sha256": file_digest(path), "available": True})
        else:
            entries.append({"path": rel, "sha256": None, "available": False})
    present = [entry for entry in entries if entry["available"]]
    blob = "\n".join(f"{entry['path']}:{entry['sha256']}" for entry in present)
    return {
        "modules": entries,
        "digest": sha256_hex(blob) if present else None,
        "available": bool(present),
        "reason": None if present else "no code module found",
    }


def digest_of(value):
    """Record content digest — sha256 over canonical JSON."""
    return sha256_hex(canonical_json(value))


# ------------------------------------------------------------------- identities


def make_experiment_id(hypothesis_id, instrument, horizon, data_hash, config_digest, supersedes=None):
    parts = [hypothesis_id, instrument, horizon, data_hash, config_digest]
    key = "|".join("" if part is None else str(part) for part in parts)
    if supersedes:
        key = key + "|" + str(supersedes)
    return "exp-" + short_digest(key)


def make_decision_id(instrument, as_of):
    return "dec-" + short_digest(f"{instrument}|{as_of}")


def make_episode_id(decision_id_value, pre_snapshot_digest):
    return "ep-" + short_digest(f"{decision_id_value}|{pre_snapshot_digest}")


# ----------------------------------------------------------- experiment builders


def validation_config(record, hypothesis=None):
    """The variant-defining config of a validation experiment (copied, not invented)."""
    hypothesis = hypothesis if isinstance(hypothesis, dict) else {}
    embedded = record.get("hypothesis") if isinstance(record.get("hypothesis"), dict) else {}
    mechanism = hypothesis.get("mechanism") if isinstance(hypothesis.get("mechanism"), dict) else {}
    return {
        "rule": mechanism.get("key") or embedded.get("rule"),
        "direction": hypothesis.get("direction") or embedded.get("direction"),
        "family": hypothesis.get("family"),
        "claim_digest": hypothesis.get("claim_digest"),
        "spec": record.get("spec"),
    }


def variant_label(config):
    rule = config.get("rule") or "unknown"
    direction = config.get("direction")
    return f"{rule}:{direction}" if direction else rule


def build_validation_experiment(
    record,
    *,
    root,
    source_path,
    hypothesis=None,
    hypothesis_path=None,
    cost_path=None,
    bars=None,
    code_ver=None,
):
    """Validation report (07.02) -> immutable experiment record. Copies upstream numbers."""
    if not isinstance(record, dict):
        raise RegistryError("validation record is not an object")
    hypothesis_id = record.get("hypothesis_id")
    instrument = record.get("instrument")
    horizon = record.get("horizon")
    created_as_of = record.get("as_of")
    if not hypothesis_id or not instrument or not horizon or not created_as_of:
        raise RegistryError("validation record missing hypothesis_id/instrument/horizon/as_of")

    root = Path(root)
    config = validation_config(record, hypothesis)
    config_digest = digest_of(config)
    snap = normalise_snapshot(bars, instrument=instrument, root=root) if bars is None else normalise_snapshot(bars)
    supersedes = record.get("supersedes")
    exp_id = make_experiment_id(
        hypothesis_id, instrument, horizon, snap.get("hash"), config_digest, supersedes=supersedes
    )
    code_ver = code_ver if code_ver is not None else code_version(root)

    source_rel = rel_path(root, source_path) if source_path else None
    source_digest = digest_of(record)
    hypothesis_ref = {
        "id": hypothesis_id,
        "path": rel_path(root, hypothesis_path) if hypothesis_path else None,
        "digest": file_digest(hypothesis_path) if hypothesis_path and Path(hypothesis_path).exists() else None,
        "claim_digest": (hypothesis or {}).get("claim_digest") if isinstance(hypothesis, dict) else None,
    }

    evidence = [{"role": "validation", "path": source_rel, "digest": source_digest}]
    if hypothesis_ref["path"]:
        evidence.append({"role": "hypothesis", "path": hypothesis_ref["path"], "digest": hypothesis_ref["digest"]})
    if snap.get("available") and snap.get("path"):
        evidence.append({"role": "data", "path": snap["path"], "digest": snap.get("hash")})
    if cost_path and Path(cost_path).exists():
        evidence.append({"role": "cost", "path": rel_path(root, cost_path), "digest": file_digest(cost_path)})

    verdict = record.get("verdict")
    available = bool(record.get("available"))
    outcome = {
        "verdict": verdict,
        "available": available,
        "validated": verdict == "validated",
        "reason": record.get("reason"),
    }
    result_summary = {
        "verdict": verdict,
        "available": available,
        "reason": record.get("reason"),
        "metrics": record.get("metrics"),
        "checks": record.get("checks"),
        "multiple_testing": record.get("multiple_testing"),
    }
    payload = {
        "experiment_id": exp_id,
        "kind": "validation",
        "hypothesis_id": hypothesis_id,
        "hypothesis_ref": hypothesis_ref,
        "variant": variant_label(config),
        "instrument": instrument,
        "horizon": horizon,
        "created_as_of": str(created_as_of),
        "data_snapshot": snap,
        "code_version": code_ver,
        "config": config,
        "config_digest": config_digest,
        "seed": None,
        "result_summary": result_summary,
        "outcome": outcome,
        "evaluation_record": {
            "path": source_rel,
            "schema": record.get("schema"),
            "digest": source_digest,
            "date": str(created_as_of),
        },
        "evidence": evidence,
        "artifacts": [],
        "reproduce": f"python _tools/run_validation.py --date {created_as_of}",
        "status": "recorded" if available else "unavailable",
        "reason": record.get("reason"),
        "supersedes": supersedes,
    }
    return validate(stamp(payload, EXPERIMENT_RECORD))


def build_feed_experiment(item, *, root, code_ver=None):
    """Explicit `--experiments` feed item (backtest / eval / manual / validation) -> record."""
    if not isinstance(item, dict):
        raise RegistryError("feed experiment is not an object")
    root = Path(root)
    kind = item.get("kind") or "manual"
    if kind not in EXPERIMENT_KINDS:
        raise RegistryError(f"unknown experiment kind {kind!r}; allowed {EXPERIMENT_KINDS}")
    created_as_of = item.get("created_as_of")
    if not created_as_of:
        raise RegistryError("feed experiment missing created_as_of")
    hypothesis_id = item.get("hypothesis_id")
    instrument = item.get("instrument")
    horizon = item.get("horizon")
    config = item.get("config") if item.get("config") is not None else {}
    if not isinstance(config, dict):
        raise RegistryError("feed experiment config must be an object")
    config_digest = digest_of(config)

    if isinstance(item.get("data_snapshot"), dict):
        snap = normalise_snapshot(item["data_snapshot"])
    elif instrument:
        snap = bars_snapshot(root, instrument)
    else:
        snap = normalise_snapshot({})

    supersedes = item.get("supersedes")
    exp_id = make_experiment_id(
        hypothesis_id, instrument, horizon, snap.get("hash"), config_digest, supersedes=supersedes
    )
    code_ver = code_ver if code_ver is not None else code_version(root)

    result_summary = item.get("result_summary")
    if not isinstance(result_summary, dict):
        result_summary = {"available": False, "reason": "no result_summary supplied in feed"}
    outcome = item.get("outcome")
    if outcome is not None and not isinstance(outcome, dict):
        raise RegistryError("feed experiment outcome must be an object or null")
    evidence = item.get("evidence")
    if evidence is None:
        evidence = []
    if not isinstance(evidence, list):
        raise RegistryError("feed experiment evidence must be a list")

    status = item.get("status") or "recorded"
    if status not in EXPERIMENT_STATUSES:
        raise RegistryError(f"unknown experiment status {status!r}; allowed {EXPERIMENT_STATUSES}")

    evaluation_record = item.get("evaluation_record") or item.get("source_record")
    if isinstance(evaluation_record, dict) and "digest" not in evaluation_record:
        evaluation_record = dict(evaluation_record)
        evaluation_record["digest"] = digest_of(evaluation_record)

    payload = {
        "experiment_id": exp_id,
        "kind": kind,
        "hypothesis_id": hypothesis_id,
        "hypothesis_ref": item.get("hypothesis_ref"),
        "variant": item.get("variant") or "default",
        "instrument": instrument,
        "horizon": horizon,
        "created_as_of": str(created_as_of),
        "data_snapshot": snap,
        "code_version": code_ver,
        "config": config,
        "config_digest": config_digest,
        "seed": item.get("seed"),
        "result_summary": result_summary,
        "outcome": outcome,
        "evaluation_record": evaluation_record,
        "evidence": evidence,
        "artifacts": list(item.get("artifacts") or []),
        "reproduce": item.get("reproduce"),
        "status": status,
        "reason": item.get("reason"),
        "supersedes": supersedes,
    }
    return validate(stamp(payload, EXPERIMENT_RECORD))


# -------------------------------------------------------------- episode builders


def pre_snapshot_from_decision(record):
    snapshot = {key: value for key, value in record.items() if key not in ("schema", "schema_version")}
    return snapshot


def build_episode(record, *, root, source_path, outcome=None):
    """07.10 decision record -> immutable episode with frozen pre-trade snapshot."""
    if not isinstance(record, dict):
        raise RegistryError("decision record is not an object")
    instrument = record.get("instrument")
    as_of = record.get("as_of")
    if not instrument or not as_of:
        raise RegistryError("decision record missing instrument/as_of")
    root = Path(root)
    pre_snapshot = pre_snapshot_from_decision(record)
    pre_digest = digest_of(pre_snapshot)
    decision_id_value = make_decision_id(instrument, as_of)
    eid = make_episode_id(decision_id_value, pre_digest)
    payload = {
        "episode_id": eid,
        "decision_id": decision_id_value,
        "instrument": instrument,
        "as_of": str(as_of),
        "pre_snapshot": pre_snapshot,
        "pre_snapshot_digest": pre_digest,
        "outcome": outcome if isinstance(outcome, dict) else None,
        "post_review": None,
        "status": "closed" if isinstance(outcome, dict) else "open",
        "created_as_of": str(as_of),
        "source_record": {
            "path": rel_path(root, source_path) if source_path else None,
            "schema": record.get("schema"),
            "digest": digest_of(record),
        },
        "supersedes": None,
    }
    return validate(stamp(payload, MEMORY_EPISODE))


def build_outcome(episode, outcome, *, observed_at=None, source_record=None):
    """Separate immutable outcome record — never mutates the episode's pre_snapshot."""
    if not isinstance(episode, dict) or not episode.get("episode_id") or not episode.get("pre_snapshot_digest"):
        raise RegistryError("episode record missing episode_id/pre_snapshot_digest")
    if not isinstance(outcome, dict) or not outcome:
        raise RegistryError("outcome must be a non-empty object")
    observed = observed_at or episode.get("as_of")
    if not observed:
        raise RegistryError("outcome needs observed_at")
    outcome_id = "out-" + short_digest(
        f"{episode['episode_id']}|{observed}|{digest_of(outcome)}"
    )
    payload = {
        "outcome_id": outcome_id,
        "episode_id": episode["episode_id"],
        "pre_snapshot_digest": episode["pre_snapshot_digest"],
        "observed_at": str(observed),
        "outcome": outcome,
        "source_record": source_record,
        "supersedes": None,
    }
    return validate(stamp(payload, MEMORY_OUTCOME))


def build_review(episode, post_review, *, reviewed_at, reviewer):
    """Separate immutable post-review record — never mutates the episode's pre_snapshot."""
    if not isinstance(episode, dict) or not episode.get("episode_id") or not episode.get("pre_snapshot_digest"):
        raise RegistryError("episode record missing episode_id/pre_snapshot_digest")
    if not isinstance(post_review, dict) or not post_review:
        raise RegistryError("post_review must be a non-empty object")
    if not reviewed_at or not reviewer:
        raise RegistryError("post_review needs reviewed_at and reviewer")
    review_id = "rev-" + short_digest(f"{episode['episode_id']}|{reviewed_at}|{reviewer}")
    payload = {
        "review_id": review_id,
        "episode_id": episode["episode_id"],
        "pre_snapshot_digest": episode["pre_snapshot_digest"],
        "reviewed_at": str(reviewed_at),
        "reviewer": str(reviewer),
        "post_review": post_review,
        "supersedes": None,
    }
    return validate(stamp(payload, MEMORY_POST_REVIEW))


# ---------------------------------------------------------------- path helpers


def record_path(folder, record_id_value):
    return Path(folder) / f"{record_id_value}.json"


def outcome_path(episodes_dir, episode_id_value):
    return Path(episodes_dir) / f"{episode_id_value}.outcome.json"


def review_path(episodes_dir, episode_id_value):
    return Path(episodes_dir) / f"{episode_id_value}.review.json"


# ------------------------------------------------------------ immutable writes


def same_experiment_content(existing, record):
    """Duplicate test: every field equal except the best-effort `code_version` stamp.

    The module hashes move whenever shared code is edited; the defining content of
    an experiment (config, data hash, source digest, result, verdict) must be
    identical for the same experiment_id to count as a duplicate.
    """
    left = {key: value for key, value in existing.items() if key != "code_version"}
    right = {key: value for key, value in record.items() if key != "code_version"}
    return left == right


def write_immutable(path, record):
    """Create-only write. Returns 'written' or 'duplicate'; conflict raises RegistryError."""
    path = Path(path)
    validate(record)
    if path.exists():
        existing = _read_json(path)
        if existing is None:
            raise RegistryError(f"existing record is unreadable: {path.name}")
        if existing == record or same_experiment_content(existing, record):
            return "duplicate"
        raise RegistryError(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, indent=2, ensure_ascii=False)
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(data)
    except FileExistsError:
        return write_immutable(path, record)
    return "written"


def record_experiment(experiments_dir, record):
    return write_immutable(record_path(experiments_dir, record["experiment_id"]), record)


def record_episode(episodes_dir, record):
    return write_immutable(record_path(episodes_dir, record["episode_id"]), record)


def attach_outcome(episodes_dir, episode, outcome, *, observed_at=None, source_record=None):
    record = build_outcome(episode, outcome, observed_at=observed_at, source_record=source_record)
    status = write_immutable(outcome_path(episodes_dir, episode["episode_id"]), record)
    return record, status


def attach_review(episodes_dir, episode, post_review, *, reviewed_at, reviewer):
    record = build_review(episode, post_review, reviewed_at=reviewed_at, reviewer=reviewer)
    status = write_immutable(review_path(episodes_dir, episode["episode_id"]), record)
    return record, status


def check_conflicts(folder, records, id_key):
    """Pre-flight: every record is new or an exact duplicate — no id collision with different content."""
    problems = []
    for record in records:
        path = record_path(folder, record[id_key])
        if path.exists():
            existing = _read_json(path)
            if existing is None:
                problems.append(f"{path.name}: existing record unreadable")
            elif existing != record and not same_experiment_content(existing, record):
                problems.append(f"{path.name}: immutable record exists with different content")
    return problems


# ---------------------------------------------------------------------- readers


def _is_attachment(path):
    return path.name.endswith(".outcome.json") or path.name.endswith(".review.json")


def _load_records(folder, schema, *, skip_attachments=True):
    folder = Path(folder)
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        if path.name == "index.json":
            continue
        if skip_attachments and _is_attachment(path):
            continue
        record = _read_json(path)
        if not isinstance(record, dict):
            raise RegistryError(f"registry record unreadable: {path.name}")
        if record.get("schema") != schema:
            raise RegistryError(f"registry record {path.name} has schema {record.get('schema')!r}, expected {schema!r}")
        records.append(record)
    return records


def load_experiments(experiments_dir):
    return _load_records(experiments_dir, EXPERIMENT_RECORD)


def load_episodes(episodes_dir):
    return _load_records(episodes_dir, MEMORY_EPISODE)


def resolve_episode(episodes_dir, episode_id_value):
    """Episode + its outcome/review attachments; the frozen pre_snapshot digest is verified."""
    episodes_dir = Path(episodes_dir)
    base = _read_json(record_path(episodes_dir, episode_id_value))
    if not isinstance(base, dict):
        raise RegistryError(f"episode not found: {episode_id_value}")
    view = dict(base)
    digest = base.get("pre_snapshot_digest")

    outcome_file = outcome_path(episodes_dir, episode_id_value)
    if outcome_file.exists():
        outcome_record = _read_json(outcome_file)
        if not isinstance(outcome_record, dict):
            raise RegistryError(f"outcome record unreadable: {outcome_file.name}")
        if outcome_record.get("pre_snapshot_digest") != digest:
            raise RegistryError(f"outcome for {episode_id_value} does not match the frozen pre_snapshot digest")
        view["outcome"] = outcome_record.get("outcome")
        view["outcome_record"] = {
            "outcome_id": outcome_record.get("outcome_id"),
            "observed_at": outcome_record.get("observed_at"),
        }

    review_file = review_path(episodes_dir, episode_id_value)
    if review_file.exists():
        review_record = _read_json(review_file)
        if not isinstance(review_record, dict):
            raise RegistryError(f"post_review record unreadable: {review_file.name}")
        if review_record.get("pre_snapshot_digest") != digest:
            raise RegistryError(f"post_review for {episode_id_value} does not match the frozen pre_snapshot digest")
        view["post_review"] = review_record.get("post_review")
        view["review_record"] = {
            "review_id": review_record.get("review_id"),
            "reviewed_at": review_record.get("reviewed_at"),
            "reviewer": review_record.get("reviewer"),
        }

    if review_file.exists():
        view["status"] = "reviewed"
    elif view.get("outcome") is not None:
        view["status"] = "closed"
    else:
        view["status"] = "open"
    return view


# ------------------------------------------------------------------------ index


def _latest(items, date_key, id_key):
    if not items:
        return None
    best = max(items, key=lambda item: (str(item.get(date_key) or ""), str(item.get(id_key) or "")))
    return {id_key: best.get(id_key), "created_as_of" if date_key == "created_as_of" else "as_of": best.get(date_key)}


def build_index(experiments_dir, episodes_dir, as_of):
    experiments = load_experiments(experiments_dir)
    episodes = load_episodes(episodes_dir)

    by_kind, by_status, by_instrument, by_horizon, by_verdict = {}, {}, {}, {}, {}
    exp_rows = []
    missing_exp = 0
    for record in experiments:
        outcome = record.get("outcome") if isinstance(record.get("outcome"), dict) else {}
        verdict = outcome.get("verdict")
        exp_rows.append(
            {
                "experiment_id": record.get("experiment_id"),
                "kind": record.get("kind"),
                "hypothesis_id": record.get("hypothesis_id"),
                "variant": record.get("variant"),
                "instrument": record.get("instrument"),
                "horizon": record.get("horizon"),
                "status": record.get("status"),
                "verdict": verdict,
                "created_as_of": record.get("created_as_of"),
                "data_hash": (record.get("data_snapshot") or {}).get("hash"),
                "config_digest": record.get("config_digest"),
            }
        )
        _inc(by_kind, record.get("kind"))
        _inc(by_status, record.get("status"))
        _inc(by_instrument, record.get("instrument"))
        _inc(by_horizon, record.get("horizon"))
        _inc(by_verdict, verdict)
        if not outcome.get("available", False):
            missing_exp += 1

    ep_rows = []
    ep_by_status, ep_by_instrument, ep_by_decision = {}, {}, {}
    missing_ep = 0
    for episode in episodes:
        eid = episode.get("episode_id")
        outcome_file = outcome_path(episodes_dir, eid)
        review_file = review_path(episodes_dir, eid)
        has_outcome = outcome_file.exists() or episode.get("outcome") is not None
        has_review = review_file.exists()
        status = "reviewed" if has_review else ("closed" if has_outcome else "open")
        ep_rows.append(
            {
                "episode_id": eid,
                "decision_id": episode.get("decision_id"),
                "instrument": episode.get("instrument"),
                "as_of": episode.get("as_of"),
                "status": status,
                "decision": (episode.get("pre_snapshot") or {}).get("decision"),
                "pre_snapshot_digest": episode.get("pre_snapshot_digest"),
                "outcome_attached": bool(has_outcome),
                "review_attached": bool(has_review),
            }
        )
        _inc(ep_by_status, status)
        _inc(ep_by_instrument, episode.get("instrument"))
        _inc(ep_by_decision, (episode.get("pre_snapshot") or {}).get("decision"))
        if not has_outcome:
            missing_ep += 1

    index = {
        "as_of": str(as_of),
        "status": "recorded" if experiments else "no_experiments",
        "total_experiments": len(experiments),
        "total_episodes": len(episodes),
        "counts": {
            "by_kind": by_kind,
            "by_status": by_status,
            "by_instrument": by_instrument,
            "by_horizon": by_horizon,
            "by_verdict": by_verdict,
            "episodes_by_status": ep_by_status,
            "episodes_by_instrument": ep_by_instrument,
            "episodes_by_decision": ep_by_decision,
        },
        "missing_outcome": {"experiments": missing_exp, "episodes": missing_ep, "total": missing_exp + missing_ep},
        "latest": {
            "experiment": _latest(experiments, "created_as_of", "experiment_id"),
            "episode": _latest(episodes, "as_of", "episode_id"),
        },
        "experiments": exp_rows,
        "episodes": ep_rows,
        "limits": LIMITS,
    }
    return validate(stamp(index, EXPERIMENT_INDEX))


def write_index(experiments_dir, index_record):
    path = Path(experiments_dir) / "index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    validate(index_record)
    path.write_text(json.dumps(index_record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


# ----------------------------------------------------- outcome discovery helpers


def decision_refs(decision_record):
    """Reference ids a fill or trade may carry to link back to this decision."""
    refs = set()
    instrument = decision_record.get("instrument")
    as_of = decision_record.get("as_of")
    if instrument and as_of:
        refs.add(make_decision_id(instrument, as_of))
    for key in ("decision_id", "decision_ref", "id"):
        if decision_record.get(key):
            refs.add(str(decision_record[key]))
    for intent in decision_record.get("intents") or []:
        if isinstance(intent, dict):
            for key in ("intent_id", "intent_ref", "id"):
                if intent.get(key):
                    refs.add(str(intent[key]))
        elif isinstance(intent, str):
            refs.add(intent)
    return refs


def _matches_refs(record, refs):
    if not isinstance(record, dict):
        return False
    for key in REFERENCE_KEYS:
        value = record.get(key)
        if value in refs:
            return True
        if isinstance(value, dict):
            for inner in value.values():
                if str(inner) in refs:
                    return True
    return False


def find_outcome(root, decision_record):
    """Linked fills/trades for a decision as an outcome dict, or None when none exist.

    Only records that explicitly carry the decision / intent reference are linked —
    noting is inferred from dates. Today there are 0 fills and 0 trades, so None.
    """
    refs = decision_refs(decision_record)
    if not refs:
        return None
    root = Path(root)
    fill_refs = []
    trade_refs = []
    fills_dir = root / "08_risk_execution" / "05_fill_tracking" / "fills"
    if fills_dir.exists():
        for path in sorted(fills_dir.glob("*.jsonl")):
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    fill = json.loads(line)
                except ValueError:
                    continue
                if _matches_refs(fill, refs):
                    fill_refs.append(fill.get("fill_id") or fill.get("deal_id") or rel_path(root, path))
    trades_dir = root / "08_risk_execution" / "06_trade_lifecycle" / "trades"
    if trades_dir.exists():
        for path in sorted(trades_dir.glob("*.json")):
            trade = _read_json(path)
            if _matches_refs(trade, refs):
                trade_refs.append(trade.get("trade_id") or path.stem)
    if not fill_refs and not trade_refs:
        return None
    return {
        "status": "closed" if trade_refs else "filled",
        "fill_refs": fill_refs,
        "trade_refs": trade_refs,
        "pnl": None,
        "slippage_bps": None,
        "note": "linked fills/trades only — pnl/slippage are read by 09.07 track record, not invented here",
    }
