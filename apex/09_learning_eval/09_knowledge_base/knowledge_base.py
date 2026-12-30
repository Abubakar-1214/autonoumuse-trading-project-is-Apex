"""09.09 — Knowledge base / research memory: append-only, cited, graded claims.

The knowledge base is the durable research memory of APEX. A *claim* says what
is known, as of when, from which sources, and with what evidence grade. It never
decides anything and never changes a gate's behaviour; it hands retrieval
context to other layers/agents.

Four rules never bend:

    evidence grade   a claim can be a `fact` only with an on-disk record source
                     (`observed`) or a validation record whose verdict is
                     `validated` (`validated`). Research notes and docs cap at
                     `literature`, and a literature claim can never be a fact.
                     No valid source -> `ungraded` + `hypothesis`.
    immutable        an existing claim file is never edited or rewritten; a
                     correction is a new claim carrying `supersedes`.
    cited            every source link carries the path, sha256 digest and kind,
                     and is checked against the corpus on the same run.
    contradictions   two claims on the same topic/entity with opposite stance
                     are linked and a contradiction record is kept open; a
                     contradiction is never silently resolved.

Today on disk: 33 validation records (0 validated, 8 rejected, 10 thin, 15
unavailable), calibration for EURUSD/XAUUSD, cost models for EURUSD/XAUUSD,
hypothesis registry (33, 0 validated), empty strategy library, 33 experiment
records + 2 episodes, and the research notes under ../notion_research/ and
../docs/. So the real run produces `observed` facts about that state plus
`literature` claims; there is no `validated` claim.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from datetime import date as _date
from datetime import datetime, timezone
from pathlib import Path

from records import (
    KNOWLEDGE_CLAIM,
    KNOWLEDGE_CONTRADICTION,
    KNOWLEDGE_ENTITY,
    KNOWLEDGE_INDEX,
    stamp,
    validate,
)

GRADES = ("validated", "observed", "literature", "hypothesis", "ungraded")
GRADE_RANK = {"validated": 4, "observed": 3, "literature": 2, "hypothesis": 1, "ungraded": 0}
STATUSES = ("fact", "hypothesis", "contradicted", "rejected")
ENTITY_KINDS = (
    "currency",
    "instrument",
    "event",
    "mechanism",
    "model",
    "strategy",
    "source",
    "finding",
)
STANCES = ("affirm", "deny")
SOURCE_KINDS = ("record", "validation", "literature", "data", "unverified", "missing")

LAYER_PREFIXES = (
    "00_acquisition",
    "01_integrity",
    "02_microstructure",
    "03_macro",
    "04_rates",
    "05_positioning",
    "06_forecasting",
    "07_strategy",
    "08_risk_execution",
    "09_learning_eval",
    "agents",
)

STANDARD_LIMITS = {
    "advisory_only": "knowledge base gives retrieval context; it is not a trading gate and makes no decision",
    "evidence_rule": "fact needs an on-disk record (observed) or a validated validation record; research notes cap at literature + hypothesis",
    "immutable": "claim files are append-only; corrections are new claims carrying supersedes",
    "as_of": "a claim is valid as of valid_as_of; retrieval must filter valid_as_of <= as_of",
}

VALIDATION_DIR = ("07_strategy", "02_research_protocol", "validation")
HYPOTHESIS_INDEX = ("07_strategy", "01_hypothesis_registry", "registry", "index.json")
LIBRARY_INDEX = ("07_strategy", "04_strategy_library", "library", "index.json")
COST_DIR = ("07_strategy", "06_cost_model", "cost")
CALIBRATION_DIR = ("06_forecasting", "09_calibration", "forecast")
EXPERIMENT_INDEX = ("09_learning_eval", "01_experiment_registry", "experiments", "index.json")

# Literature claims are read from the research notes; each entry is anchored to
# the note it comes from. A missing note simply yields no claim (never a guess).
LITERATURE_CATALOGUE = (
    {
        "statement": (
            "Knowledge graph and research memory stores relationships between "
            "currencies, events, mechanisms, models, strategies, sources and findings."
        ),
        "entities": [("finding", "knowledge_graph")],
        "source": "notion_research/layer09.md",
        "topic": "knowledge_graph_scope",
    },
    {
        "statement": (
            "Unsupported claims must not become facts in the knowledge base; the "
            "controls are evidence grade, source links and contradiction tracking."
        ),
        "entities": [("finding", "evidence_control")],
        "source": "notion_research/layer09.md",
        "topic": "evidence_control",
    },
    {
        "statement": "Live self-modification without approval and testing is not allowed in the learning layer.",
        "entities": [("finding", "no_silent_self_modification")],
        "source": "notion_research/layer09.md",
        "topic": "no_silent_self_modification",
    },
    {
        "statement": (
            "Layer 09 uses Agno Knowledge + search_knowledge for research notes, "
            "the indicator catalogue and playbooks."
        ),
        "entities": [("finding", "research_retrieval")],
        "source": "docs/agno-layer-research.md",
        "topic": "research_retrieval",
    },
    {
        "statement": (
            "Signal research protocol is hypothesis -> test -> significance -> out-of-sample; "
            "backtest standards are walk-forward, purged CV and deflated Sharpe."
        ),
        "entities": [("finding", "research_protocol_standard")],
        "source": "docs/notion-research-map.md",
        "topic": "research_protocol_standard",
    },
)


class KnowledgeError(RuntimeError):
    """Raised when the knowledge base refuses an input, record or write."""


# --------------------------------------------------------------- small helpers


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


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
    target = Path(path)
    if not target.is_absolute():
        target = root / target
    target = target.resolve()
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        return Path(os.path.relpath(target, root)).as_posix()


def read_json(path):
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def file_date(path):
    try:
        return datetime.fromtimestamp(Path(path).stat().st_mtime, timezone.utc).date().isoformat()
    except OSError:
        return None


def default_as_of():
    return _date.today().isoformat()


def today_iso():
    return _date.today().isoformat()


def latest_dated(folder, as_of):
    folder = Path(folder)
    if not folder.exists():
        return None, None
    dated = [(path.stem, path) for path in sorted(folder.glob("*.json")) if path.stem <= str(as_of)]
    if not dated:
        return None, None
    return dated[-1]


def normalise_statement(statement):
    return " ".join(str(statement).split()).strip().lower()


def tokenize(text):
    return [token for token in re.split(r"[^a-z0-9]+", str(text).lower()) if token]


# ------------------------------------------------------------------- identities


def make_entity_id(kind, name):
    return "ent-" + short_digest(f"{kind}|{str(name).strip().lower()}")


def normalise_entity(item):
    if isinstance(item, (tuple, list)) and len(item) == 2:
        kind, name = item[0], item[1]
    elif isinstance(item, dict):
        kind = item.get("kind") or "finding"
        name = item.get("name")
    else:
        text = str(item)
        if ":" in text:
            head, tail = text.split(":", 1)
            if head in ENTITY_KINDS:
                kind, name = head, tail
            else:
                kind, name = "finding", text
        else:
            kind, name = "finding", text
    if kind not in ENTITY_KINDS:
        raise KnowledgeError(f"unknown entity kind {kind!r}")
    if name is None or not str(name).strip():
        raise KnowledgeError("entity name is required")
    name = str(name).strip()
    return {"entity_id": make_entity_id(kind, name), "kind": kind, "name": name}


def make_claim_id(statement, entity_ids):
    key = normalise_statement(statement) + "|" + "|".join(sorted(entity_ids))
    return "clm-" + short_digest(key)


def make_contradiction_id(claim_a, claim_b, topic):
    first, second = sorted((claim_a, claim_b))
    return "ctr-" + short_digest(f"{first}|{second}|{topic}")


# --------------------------------------------------------------------- sources


def classify_source(rel):
    clean = rel.replace("\\", "/")
    if clean.startswith("../"):
        clean = clean[3:]
    if clean.startswith("notion_research/") or (clean.startswith("docs/") and clean.endswith(".md")):
        return "literature"
    if "02_research_protocol/validation/" in clean:
        return "validation"
    if clean.startswith("tests/fixtures/"):
        return "data"
    if any(clean.startswith(prefix + "/") for prefix in LAYER_PREFIXES):
        return "record"
    return "unverified"


def resolve_path(root, path):
    root = Path(root)
    raw = Path(path)
    if raw.is_absolute():
        return raw if raw.exists() else None
    for base in (root, root.parent):
        target = base / raw
        if target.exists():
            return target
    return None


def build_source(root, path, kind=None):
    root = Path(root)
    absolute = resolve_path(root, path)
    if absolute is not None:
        rel = rel_path(root, absolute)
        return {
            "path": rel,
            "digest": file_digest(absolute),
            "kind": kind or classify_source(rel),
            "exists": True,
        }
    raw = Path(path)
    if raw.is_absolute():
        rel = raw.as_posix()
    else:
        rel = Path(os.path.relpath(root.resolve() / raw, root.resolve())).as_posix()
    return {"path": rel, "digest": None, "kind": kind or "missing", "exists": False}


def grade_sources(root, sources):
    """Best evidence grade the sources can support. No valid source -> ungraded."""
    root = Path(root)
    best = "ungraded"
    for source in sources:
        if not source.get("exists"):
            continue
        kind = source.get("kind")
        if kind == "literature":
            cap = "literature"
        elif kind == "validation":
            record = read_json(root / source["path"])
            verdict = record.get("verdict") if isinstance(record, dict) else None
            cap = "validated" if verdict == "validated" else "observed"
        elif kind in ("record", "data"):
            cap = "observed"
        else:
            cap = "ungraded"
        if GRADE_RANK[cap] > GRADE_RANK[best]:
            best = cap
    return best


def clamp_status(grade, requested):
    if requested == "rejected":
        return "rejected"
    if grade in ("observed", "validated"):
        return requested if requested in ("fact", "hypothesis") else "fact"
    return "hypothesis"


def build_claim(
    statement,
    entities,
    sources,
    valid_as_of,
    *,
    root,
    evidence_grade=None,
    status=None,
    topic=None,
    stance=None,
    supersedes=None,
    limits=None,
    metrics=None,
):
    if not isinstance(statement, str) or not statement.strip():
        raise KnowledgeError("claim statement is required")
    if not entities:
        raise KnowledgeError("claim needs at least one entity")
    refs = []
    seen = set()
    for item in entities:
        ref = normalise_entity(item)
        if ref["entity_id"] not in seen:
            seen.add(ref["entity_id"])
            refs.append(ref)
    refs.sort(key=lambda ref: ref["entity_id"])
    if stance is not None and stance not in STANCES:
        raise KnowledgeError(f"unknown stance {stance!r}")
    if not valid_as_of:
        raise KnowledgeError("claim needs valid_as_of")
    sources = list(sources or [])
    cap = grade_sources(root, sources)
    requested = evidence_grade or cap
    if requested not in GRADES:
        raise KnowledgeError(f"unknown evidence grade {requested!r}")
    grade = requested if GRADE_RANK[requested] <= GRADE_RANK[cap] else cap
    claim_status = clamp_status(grade, status)

    merged_limits = dict(STANDARD_LIMITS)
    if isinstance(limits, dict):
        merged_limits.update(limits)
    elif limits:
        merged_limits["note"] = str(limits)
    if grade != requested:
        merged_limits["grade_clamped"] = f"requested {requested}, source cap {cap} -> {grade}"
    if status is not None and claim_status != status:
        merged_limits["status_clamped"] = f"requested {status} not allowed for grade {grade} -> {claim_status}"

    entity_ids = [ref["entity_id"] for ref in refs]
    payload = {
        "claim_id": make_claim_id(statement, entity_ids),
        "statement": statement.strip(),
        "entities": entity_ids,
        "entity_refs": refs,
        "topic": topic,
        "stance": stance,
        "evidence_grade": grade,
        "status": claim_status,
        "sources": sources,
        "valid_as_of": str(valid_as_of),
        "supersedes": supersedes,
        "superseded_by": None,
        "contradictions": [],
        "metrics": metrics or {},
        "limits": merged_limits,
    }
    return validate(stamp(payload, KNOWLEDGE_CLAIM))


# ------------------------------------------------------------- derived claims


def build_validation_claim(root, as_of, problems=None):
    root = Path(root)
    directory = root.joinpath(*VALIDATION_DIR)
    if not directory.exists():
        return None
    paths, records = [], []
    for hyp_dir in sorted(path for path in directory.iterdir() if path.is_dir()):
        _, path = latest_dated(hyp_dir, as_of)
        if path is None:
            continue
        record = read_json(path)
        if not isinstance(record, dict):
            if problems is not None:
                problems.append(f"validation record unreadable: {rel_path(root, path)}")
            continue
        paths.append(path)
        records.append(record)
    if not records:
        return None
    counts = Counter(str(record.get("verdict") or "unknown") for record in records)
    total = len(records)
    latest = max(str(record.get("as_of") or "") for record in records)
    parts = [
        f"{counts.get('validated', 0)} validated",
        f"{counts.get('rejected', 0)} rejected",
        f"{counts.get('thin', 0)} thin",
        f"{counts.get('unavailable', 0)} unavailable",
    ]
    for key in sorted(counts):
        if key not in ("validated", "rejected", "thin", "unavailable"):
            parts.append(f"{counts[key]} {key}")
    statement = f"As of {latest}, {total} hypothesis validation records exist: {', '.join(parts)}."
    instruments = sorted({record.get("instrument") for record in records if record.get("instrument")})
    entities = [("finding", "validation_state")] + [("instrument", instrument) for instrument in instruments]
    sources = [build_source(root, path, kind="validation") for path in paths]
    metrics = {
        "total": total,
        "validated": counts.get("validated", 0),
        "rejected": counts.get("rejected", 0),
        "thin": counts.get("thin", 0),
        "unavailable": counts.get("unavailable", 0),
        "by_verdict": dict(sorted(counts.items())),
    }
    return build_claim(
        statement,
        entities,
        sources,
        latest,
        root=root,
        status="fact",
        topic="validation_state",
        stance="affirm",
        metrics=metrics,
    )


def build_hypothesis_registry_claim(root, as_of):
    root = Path(root)
    index = read_json(root.joinpath(*HYPOTHESIS_INDEX))
    if not isinstance(index, dict):
        return None
    date = str(index.get("as_of") or "")
    if date and date > str(as_of):
        return None
    total = index.get("total")
    if total is None:
        return None
    counts = index.get("counts") or {}
    order = ("proposed", "testing", "validated", "rejected", "retired", "blocked")
    parts = ", ".join(f"{counts.get(key, 0)} {key}" for key in order)
    statement = f"As of {date}, the hypothesis registry holds {total} hypotheses: {parts}."
    source = build_source(root, root.joinpath(*HYPOTHESIS_INDEX), kind="record")
    return build_claim(
        statement,
        [("finding", "hypothesis_registry_state")],
        [source],
        date,
        root=root,
        status="fact",
        topic="hypothesis_registry_state",
        stance="affirm",
        metrics={"total": total, "counts": dict(sorted(counts.items()))},
    )


def build_strategy_library_claim(root, as_of):
    root = Path(root)
    index = read_json(root.joinpath(*LIBRARY_INDEX))
    if not isinstance(index, dict):
        return None
    date = str(index.get("as_of") or "")
    if date and date > str(as_of):
        return None
    total = index.get("total", 0)
    state = index.get("library_state") or "unknown"
    statement = f"As of {date}, the strategy library is {state}: {total} strategy specs."
    source = build_source(root, root.joinpath(*LIBRARY_INDEX), kind="record")
    return build_claim(
        statement,
        [("finding", "strategy_library_state")],
        [source],
        date,
        root=root,
        status="fact",
        topic="strategy_library_state",
        stance="affirm",
        metrics={"total": total, "library_state": state},
    )


def ordered_horizons(record):
    spec = record.get("spec") or {}
    horizons = spec.get("horizons") or {}
    if isinstance(horizons, dict) and horizons:
        def sort_key(item):
            value = item[1]
            return (value if isinstance(value, (int, float)) else 0, item[0])

        return [key for key, _ in sorted(horizons.items(), key=sort_key)]
    return sorted((record.get("horizons") or {}).keys())


def build_calibration_claim(root, pair_dir, as_of, problems=None):
    root = Path(root)
    _, path = latest_dated(pair_dir, as_of)
    if path is None:
        return None
    record = read_json(path)
    if not isinstance(record, dict):
        if problems is not None:
            problems.append(f"calibration record unreadable: {rel_path(root, path)}")
        return None
    if not record.get("available"):
        return None
    pair = record.get("pair") or pair_dir.name
    date = str(record.get("as_of") or path.stem)
    horizons = record.get("horizons") or {}
    skills, metrics = [], {}
    for key in ordered_horizons(record):
        cell = horizons.get(key) or {}
        calibration = cell.get("calibration") or {}
        brier = calibration.get("brier") or {}
        value = brier.get("skill_vs_random_walk")
        if value is None:
            continue
        skills.append(f"{value} ({key})")
        metrics[key] = {
            "skill_vs_random_walk": value,
            "brier_model": brier.get("model"),
            "brier_random_walk": brier.get("random_walk"),
        }
    if not skills:
        return None
    statement = f"As of {date}, {pair} calibration Brier skill vs random walk is {', '.join(skills)}."
    source = build_source(root, path, kind="record")
    return build_claim(
        statement,
        [("instrument", pair), ("finding", "calibration_skill")],
        [source],
        date,
        root=root,
        status="fact",
        topic=f"calibration_skill:{pair}",
        stance="affirm",
        metrics={"horizons": metrics},
    )


def build_calibration_claims(root, as_of, problems=None):
    base = Path(root).joinpath(*CALIBRATION_DIR)
    claims = []
    if not base.exists():
        return claims
    for pair_dir in sorted(path for path in base.iterdir() if path.is_dir()):
        claim = build_calibration_claim(root, pair_dir, as_of, problems)
        if claim is not None:
            claims.append(claim)
    return claims


def build_cost_claim(root, instrument_dir, as_of, problems=None):
    root = Path(root)
    _, path = latest_dated(instrument_dir, as_of)
    if path is None:
        return None
    record = read_json(path)
    if not isinstance(record, dict):
        if problems is not None:
            problems.append(f"cost record unreadable: {rel_path(root, path)}")
        return None
    if not record.get("available"):
        return None
    instrument = record.get("instrument") or instrument_dir.name
    date = str(record.get("as_of") or path.stem)
    base = record.get("base") or {}
    round_trip = base.get("round_trip_ex_carry_bps")
    min_edge = base.get("min_edge_ex_carry_bps")
    if round_trip is None or min_edge is None:
        return None
    statement = (
        f"As of {date}, {instrument} modeled round-trip cost excluding carry is {round_trip} bps "
        f"(min edge {min_edge} bps; spread {base.get('spread_bps')} bps, "
        f"slippage {base.get('slippage_bps')} bps, commission {base.get('commission_bps')} bps)."
    )
    source = build_source(root, path, kind="record")
    metrics = {
        "round_trip_ex_carry_bps": round_trip,
        "min_edge_ex_carry_bps": min_edge,
        "spread_bps": base.get("spread_bps"),
        "slippage_bps": base.get("slippage_bps"),
        "commission_bps": base.get("commission_bps"),
        "estimated": record.get("estimated"),
        "thin_evidence": record.get("thin_evidence"),
    }
    return build_claim(
        statement,
        [("instrument", instrument), ("finding", "cost_model")],
        [source],
        date,
        root=root,
        status="fact",
        topic=f"cost_model:{instrument}",
        stance="affirm",
        metrics=metrics,
    )


def build_cost_claims(root, as_of, problems=None):
    base = Path(root).joinpath(*COST_DIR)
    claims = []
    if not base.exists():
        return claims
    for instrument_dir in sorted(path for path in base.iterdir() if path.is_dir()):
        claim = build_cost_claim(root, instrument_dir, as_of, problems)
        if claim is not None:
            claims.append(claim)
    return claims


def build_experiment_state_claim(root, as_of):
    root = Path(root)
    index = read_json(root.joinpath(*EXPERIMENT_INDEX))
    if not isinstance(index, dict):
        return None
    date = str(index.get("as_of") or "")
    if date and date > str(as_of):
        return None
    total_experiments = index.get("total_experiments")
    total_episodes = index.get("total_episodes")
    if total_experiments is None or total_episodes is None:
        return None
    missing = index.get("missing_outcome") or {}
    statement = (
        f"As of {date}, the experiment registry holds {total_experiments} experiments and "
        f"{total_episodes} episodes; {missing.get('total', 0)} records have no recorded outcome."
    )
    source = build_source(root, root.joinpath(*EXPERIMENT_INDEX), kind="record")
    counts = index.get("counts") or {}
    return build_claim(
        statement,
        [("finding", "experiment_registry_state")],
        [source],
        date,
        root=root,
        status="fact",
        topic="experiment_registry_state",
        stance="affirm",
        metrics={
            "total_experiments": total_experiments,
            "total_episodes": total_episodes,
            "missing_outcome": missing.get("total", 0),
            "by_kind": counts.get("by_kind") or {},
            "by_status": counts.get("by_status") or {},
        },
    )


def build_literature_claims(root, as_of):
    root = Path(root)
    claims = []
    for item in LITERATURE_CATALOGUE:
        absolute = resolve_path(root, item["source"])
        if absolute is None:
            continue
        source = build_source(root, absolute, kind="literature")
        note_date = file_date(absolute) or str(as_of)
        if note_date > str(as_of):
            continue
        limits = {
            "source_date": "valid_as_of is the source file's modification date (the note carries no publication date)",
        }
        claims.append(
            build_claim(
                item["statement"],
                item["entities"],
                [source],
                note_date,
                root=root,
                evidence_grade="literature",
                status="hypothesis",
                topic=item["topic"],
                stance="affirm",
                limits=limits,
            )
        )
    return claims


def build_derived_claims(root, as_of, problems=None):
    problems = problems if problems is not None else []
    claims = []
    claim = build_validation_claim(root, as_of, problems)
    if claim is not None:
        claims.append(claim)
    for builder in (
        build_hypothesis_registry_claim,
        build_strategy_library_claim,
        build_experiment_state_claim,
    ):
        claim = builder(root, as_of)
        if claim is not None:
            claims.append(claim)
    claims.extend(build_calibration_claims(root, as_of, problems))
    claims.extend(build_cost_claims(root, as_of, problems))
    return claims


# --------------------------------------------------------------------- manual feed


def parse_claim_feed(path):
    path = Path(path)
    if not path.exists():
        raise KnowledgeError(f"claim feed not found: {path}")
    text = path.read_text(encoding="utf-8")
    stripped = text.strip()
    if not stripped:
        raise KnowledgeError("claim feed is empty")
    if stripped.startswith("["):
        try:
            data = json.loads(stripped)
        except ValueError as exc:
            raise KnowledgeError(f"claim feed is not valid JSON: {exc}")
        if not isinstance(data, list):
            raise KnowledgeError("claim feed must be a list or JSONL")
        return data
    items = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except ValueError as exc:
            raise KnowledgeError(f"claim feed line {lineno}: invalid JSON: {exc}")
    return items


def build_feed_claims(items, root, as_of):
    if not isinstance(items, list):
        raise KnowledgeError("claim feed must be a list")
    claims = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise KnowledgeError(f"claim feed item {index}: not an object")
        statement = item.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            raise KnowledgeError(f"claim feed item {index}: statement required")
        entities = item.get("entities")
        if not isinstance(entities, list) or not entities:
            raise KnowledgeError(f"claim feed item {index}: entities required")
        raw_sources = item.get("sources") or []
        if not isinstance(raw_sources, list):
            raise KnowledgeError(f"claim feed item {index}: sources must be a list")
        sources = []
        for raw in raw_sources:
            if isinstance(raw, dict):
                if not raw.get("path"):
                    raise KnowledgeError(f"claim feed item {index}: source path required")
                sources.append(build_source(root, raw["path"], kind=raw.get("kind")))
            elif isinstance(raw, str):
                sources.append(build_source(root, raw))
            else:
                raise KnowledgeError(f"claim feed item {index}: source must be a path or object")
        valid_as_of = item.get("valid_as_of") or str(as_of)
        try:
            claim = build_claim(
                statement,
                entities,
                sources,
                valid_as_of,
                root=root,
                evidence_grade=item.get("evidence_grade"),
                status=item.get("status"),
                topic=item.get("topic"),
                stance=item.get("stance"),
                supersedes=item.get("supersedes"),
                limits=item.get("limits"),
                metrics=item.get("metrics"),
            )
        except KnowledgeError as exc:
            raise KnowledgeError(f"claim feed item {index}: {exc}")
        claims.append(claim)
    return claims


# ----------------------------------------------------------------- contradictions


def detect_contradictions(claims):
    """Same topic + shared entity (or topic only when no entity) + opposite stance."""
    by_topic = {}
    for claim in claims:
        topic = claim.get("topic")
        if topic:
            by_topic.setdefault(topic, []).append(claim)
    contradictions = []
    seen = set()
    for topic, group in sorted(by_topic.items()):
        ordered = sorted(group, key=lambda claim: claim["claim_id"])
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                first, second = ordered[i], ordered[j]
                if first["claim_id"] == second["claim_id"]:
                    continue
                if first.get("stance") not in STANCES or second.get("stance") not in STANCES:
                    continue
                if first.get("stance") == second.get("stance"):
                    continue
                entities_a = set(first.get("entities") or [])
                entities_b = set(second.get("entities") or [])
                shared = sorted(entities_a & entities_b)
                if not shared and (entities_a or entities_b):
                    continue
                cid = make_contradiction_id(first["claim_id"], second["claim_id"], topic)
                if cid in seen:
                    continue
                seen.add(cid)
                payload = {
                    "contradiction_id": cid,
                    "entity": shared[0] if shared else None,
                    "topic": topic,
                    "claim_a": first["claim_id"],
                    "claim_b": second["claim_id"],
                    "claim_a_grade": first.get("evidence_grade"),
                    "claim_b_grade": second.get("evidence_grade"),
                    "claim_a_status": first.get("status"),
                    "claim_b_status": second.get("status"),
                    "status": "open",
                    "resolution": None,
                    "opened_as_of": max(
                        str(first.get("valid_as_of") or ""),
                        str(second.get("valid_as_of") or ""),
                    ),
                    "limits": {
                        "never_silent": "a contradiction stays open until a new claim supersedes one side or a human records a resolution",
                    },
                }
                contradictions.append(validate(stamp(payload, KNOWLEDGE_CONTRADICTION)))
    return contradictions


def contradiction_links(contradictions):
    links = {}
    for con in contradictions:
        for key in ("claim_a", "claim_b"):
            links.setdefault(con[key], set()).add(con["contradiction_id"])
    return {key: sorted(value) for key, value in links.items()}


# ------------------------------------------------------------- entities / index


def build_entities(claims):
    meta = {}
    claims_by_entity = {}
    via = {}
    for claim in claims:
        refs = claim.get("entity_refs") or []
        ref_map = {ref["entity_id"]: ref for ref in refs}
        for entity_id, ref in ref_map.items():
            meta.setdefault(entity_id, {"kind": ref.get("kind"), "name": ref.get("name")})
            claims_by_entity.setdefault(entity_id, set()).add(claim["claim_id"])
        ids = sorted(ref_map)
        for a in ids:
            for b in ids:
                if a == b:
                    continue
                via.setdefault((a, b), set()).add(claim["claim_id"])
    entities = []
    for entity_id in sorted(meta):
        related = []
        for (a, b), claim_ids in sorted(via.items()):
            if a != entity_id:
                continue
            related.append(
                {
                    "entity_id": b,
                    "kind": meta[b]["kind"],
                    "name": meta[b]["name"],
                    "via": sorted(claim_ids),
                }
            )
        payload = {
            "entity_id": entity_id,
            "kind": meta[entity_id]["kind"],
            "name": meta[entity_id]["name"],
            "claims": sorted(claims_by_entity.get(entity_id, [])),
            "related": related,
        }
        entities.append(validate(stamp(payload, KNOWLEDGE_ENTITY)))
    return entities


def build_index(as_of, claims, entities, contradictions):
    by_grade = Counter(claim.get("evidence_grade") for claim in claims)
    by_status = Counter(claim.get("status") for claim in claims)
    open_contradictions = [con for con in contradictions if con.get("status") == "open"]
    links = contradiction_links(contradictions)
    superseded_by = {}
    for claim in claims:
        if claim.get("supersedes"):
            superseded_by[claim["supersedes"]] = claim["claim_id"]
    entity_names = {entity["entity_id"]: entity["name"] for entity in entities}
    claim_rows = []
    for claim in sorted(claims, key=lambda item: item["claim_id"]):
        claim_rows.append(
            {
                "claim_id": claim["claim_id"],
                "statement": claim["statement"],
                "evidence_grade": claim.get("evidence_grade"),
                "status": claim.get("status"),
                "valid_as_of": claim.get("valid_as_of"),
                "topic": claim.get("topic"),
                "entities": sorted(entity_names.get(eid, eid) for eid in (claim.get("entities") or [])),
                "source_count": len(claim.get("sources") or []),
                "supersedes": claim.get("supersedes"),
                "superseded_by": superseded_by.get(claim["claim_id"]),
                "contradictions": links.get(claim["claim_id"], []),
            }
        )
    counts = {
        "claims": len(claims),
        "by_grade": dict(sorted(by_grade.items())),
        "by_status": dict(sorted(by_status.items())),
        "entities": len(entities),
        "sources": sum(len(claim.get("sources") or []) for claim in claims),
        "contradictions": {
            "open": len(open_contradictions),
            "resolved": len(contradictions) - len(open_contradictions),
        },
    }
    payload = {
        "as_of": str(as_of),
        "status": "indexed" if claims else "empty",
        "counts": counts,
        "claims": claim_rows,
        "entities": [
            {
                "entity_id": entity["entity_id"],
                "kind": entity["kind"],
                "name": entity["name"],
                "claims": len(entity["claims"]),
                "related": len(entity["related"]),
            }
            for entity in entities
        ],
        "contradictions": [
            {
                "contradiction_id": con["contradiction_id"],
                "topic": con.get("topic"),
                "claim_a": con["claim_a"],
                "claim_b": con["claim_b"],
                "status": con["status"],
                "opened_as_of": con.get("opened_as_of"),
            }
            for con in sorted(contradictions, key=lambda item: item["contradiction_id"])
        ],
    }
    return validate(stamp(payload, KNOWLEDGE_INDEX))


# ---------------------------------------------------------------------- storage


def same_claim_content(existing, record):
    left = {key: value for key, value in existing.items() if key != "contradictions"}
    right = {key: value for key, value in record.items() if key != "contradictions"}
    return left == right


def write_immutable(path, record, *, compare=None):
    path = Path(path)
    validate(record)
    if path.exists():
        existing = read_json(path)
        if existing is None:
            raise KnowledgeError(f"existing record is unreadable: {path.name}")
        same = compare(existing, record) if compare else existing == record
        if same:
            return "duplicate"
        raise KnowledgeError(
            f"immutable record {path.name} already exists with different content — nothing overwritten"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, indent=2, ensure_ascii=False)
    try:
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(data)
    except FileExistsError:
        return write_immutable(path, record, compare=compare)
    return "written"


def _load_records(folder, schema, label):
    folder = Path(folder)
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob("*.json")):
        record = read_json(path)
        if not isinstance(record, dict):
            raise KnowledgeError(f"{label} record unreadable: {path.name}")
        if record.get("schema") != schema:
            raise KnowledgeError(
                f"{label} record {path.name} has schema {record.get('schema')!r}, expected {schema!r}"
            )
        records.append(record)
    return records


def load_claims(claims_dir):
    return _load_records(claims_dir, KNOWLEDGE_CLAIM, "claim")


def load_entities(entities_dir):
    return _load_records(entities_dir, KNOWLEDGE_ENTITY, "entity")


def load_contradictions(contradictions_dir):
    return _load_records(contradictions_dir, KNOWLEDGE_CONTRADICTION, "contradiction")


def check_claim_conflicts(claims_dir, claims):
    problems = []
    for claim in claims:
        path = Path(claims_dir) / f"{claim['claim_id']}.json"
        if path.exists():
            existing = read_json(path)
            if existing is None:
                problems.append(f"{path.name}: existing claim unreadable")
            elif not same_claim_content(existing, claim):
                problems.append(f"{path.name}: immutable claim exists with different content")
    return problems


def record_claim(claims_dir, claim):
    path = Path(claims_dir) / f"{claim['claim_id']}.json"
    return write_immutable(path, claim, compare=same_claim_content)


def record_contradiction(contradictions_dir, contradiction):
    path = Path(contradictions_dir) / f"{contradiction['contradiction_id']}.json"
    return write_immutable(path, contradiction)


def write_entities(entities_dir, entities):
    entities_dir = Path(entities_dir)
    entities_dir.mkdir(parents=True, exist_ok=True)
    keep = set()
    for entity in entities:
        path = entities_dir / f"{entity['entity_id']}.json"
        keep.add(path.name)
        path.write_text(json.dumps(entity, indent=2, ensure_ascii=False), encoding="utf-8")
    for stale in entities_dir.glob("*.json"):
        if stale.name not in keep:
            stale.unlink()
    return len(entities)


def write_index(kb_dir, index):
    target = Path(kb_dir) / "index.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


# -------------------------------------------------------------------- retrieval


def retrieve(claims, query, *, as_of=None, entities=None, contradiction_links_map=None, grade=None, status=None):
    q_tokens = tokenize(query)
    if not q_tokens:
        raise KnowledgeError("retrieval query is empty")
    name_by_id = {}
    for entity in entities or []:
        name_by_id[entity.get("entity_id")] = entity.get("name", "")
    links_map = contradiction_links_map or {}
    matches = []
    for claim in claims:
        if as_of is not None and str(claim.get("valid_as_of") or "") > str(as_of):
            continue
        if grade and claim.get("evidence_grade") != grade:
            continue
        if status and claim.get("status") != status:
            continue
        names = [ref.get("name") or "" for ref in claim.get("entity_refs") or []]
        for entity_id in claim.get("entities") or []:
            if name_by_id.get(entity_id):
                names.append(name_by_id[entity_id])
        hay = " ".join([claim.get("statement", ""), claim.get("topic") or ""] + names).lower()
        hay_tokens = set(tokenize(hay))
        if not all(token in hay_tokens or token in hay for token in q_tokens):
            continue
        score = sum(1 for token in q_tokens if token in hay_tokens)
        if str(query).strip().lower() in hay:
            score += 2
        matches.append((score, claim))
    matches.sort(key=lambda item: (-item[0], item[1]["claim_id"]))
    results = []
    for score, claim in matches:
        contradictions = set(claim.get("contradictions") or [])
        contradictions.update(links_map.get(claim["claim_id"], []))
        results.append(
            {
                "claim_id": claim["claim_id"],
                "statement": claim["statement"],
                "evidence_grade": claim["evidence_grade"],
                "status": claim["status"],
                "valid_as_of": claim["valid_as_of"],
                "topic": claim.get("topic"),
                "entities": [ref.get("name") for ref in claim.get("entity_refs") or []],
                "sources": claim.get("sources") or [],
                "contradictions": sorted(contradictions),
                "score": score,
            }
        )
    return {"query": query, "as_of": as_of, "count": len(results), "results": results}


def retrieve_store(kb_dir, query, *, as_of=None, grade=None, status=None):
    kb_dir = Path(kb_dir)
    claims = load_claims(kb_dir / "claims")
    entities = load_entities(kb_dir / "entities")
    contradictions = load_contradictions(kb_dir / "contradictions")
    return retrieve(
        claims,
        query,
        as_of=as_of,
        entities=entities,
        contradiction_links_map=contradiction_links(contradictions),
        grade=grade,
        status=status,
    )
