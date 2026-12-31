"""Agno runtime setup for APEX — storage, learning, knowledge, guardrails, evals.

Contract: apex/agents/AGNO_FEATURES.md

Agno 3.3.6 ka core (Agent / Team / Workflow) installed hai; is module woh sab
feature wiring deta hai jo dry-run mein bina kisi provider key ya missing
package ke chalta hai:

    * LocalLearningDb    JsonDb (sessions/runs) + JSON-file learnings table
    * learning_machine   LearningMachine — decision log, user profile, session
                         context, entity memory
    * knowledge_base     FileSystemKnowledge over 09.09 knowledge_base (read-only)
    * guardrails         PromptInjectionGuardrail pre-hook
    * evals              numeric-grounding CodeScorer, OutputScorer, PerformanceEval
    * agent_kwargs       Agent(...) kwargs with everything wired
    * feature_audit      what Agno 3.3.6 offers here and what needs a package/key

Dry-run safe: no network, no API keys, no secrets. Layer records stay the
source of truth; everything written here lives under agents/records/agno/.

CLI:
    python agents/agno_setup.py --status     feature audit as JSON
    python agents/agno_setup.py --init       create storage dir + empty tables
    python agents/agno_setup.py --selftest   decision-log round-trip
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

AGENTS_DIR = Path(__file__).resolve().parent
APEX_ROOT = AGENTS_DIR.parent
AGNO_RECORDS_DIR = AGENTS_DIR / "records" / "agno"
SESSIONS_DB = AGNO_RECORDS_DIR / "sessions.json"
LEARNINGS_DB = AGNO_RECORDS_DIR / "learnings.json"
KNOWLEDGE_DIR = APEX_ROOT / "09_learning_eval" / "09_knowledge_base"
DOCS_DIR = APEX_ROOT.parent / "docs"

NAMESPACE = "apex"
AGENT_ID = "apex.agents"

# Guardrail summary — copied into reports/docs so the rule travels with the code.
LIMITS = {
    "records_are_truth": "layer records disk par hi source of truth hain; agno db/learning kabhi fact nahi banti",
    "learning_advisory": "LearningMachine / memory sirf annotation hai — koi deterministic record ya gate nahi badalti",
    "knowledge_read_only": "knowledge base 09.09 claims (evidence-graded) read-only; naya claim 09.09 record se hi aata hai",
    "numbers_cited": "agent ke koi bhi number deterministic record se aane chahiye (layer_agent.apply_guardrails + numeric_grounding scorer)",
    "evals_advisory": "09.02 deterministic eval suite authoritative; Agno evals / judge sirf advisory",
    "dry_run": "koi key/model na ho to koi network call nahi; telemetry=False",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _agno_installed() -> bool:
    return importlib.util.find_spec("agno") is not None


def agno_version() -> str | None:
    if not _agno_installed():
        return None
    try:
        from importlib.metadata import version

        return version("agno")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# local storage — JsonDb sessions/runs + a JSON-file learnings table
# ---------------------------------------------------------------------------

if _agno_installed():
    from agno.db.json.json_db import JsonDb as _JsonDbBase
else:  # pragma: no cover - dry-run without agno
    _JsonDbBase = object  # type: ignore[assignment]


class LocalLearningDb(_JsonDbBase):  # type: ignore[misc, valid-type]
    """JsonDb (sessions / runs) plus the learning table JsonDb 3.3.6 leaves unimplemented.

    Agno 3.3.6 ships `JsonDb` and `InMemoryDb` whose learning methods raise
    NotImplementedError; the real implementations need sqlalchemy (SqliteDb /
    PostgresDb), which is not installed. This subclass keeps everything in two
    JSON files under agents/records/agno/ so LearningMachine works today:

        sessions.json   — JsonDb: sessions, runs (Agent / Workflow `db=`)
        learnings.json  — decision_log, user_profile, session_context, entity_memory

    Rows are plain dicts `{id, learning_type, content, user_id, agent_id,
    team_id, session_id, namespace, entity_id, entity_type, metadata,
    created_at, updated_at}` — the shape the agno learning stores read.
    """

    def __init__(self, db_path: Optional[str | os.PathLike] = None, learnings_path: Optional[str | os.PathLike] = None):
        db_path = Path(db_path) if db_path else SESSIONS_DB
        learnings_path = Path(learnings_path) if learnings_path else LEARNINGS_DB
        db_path.parent.mkdir(parents=True, exist_ok=True)
        learnings_path.parent.mkdir(parents=True, exist_ok=True)
        if _JsonDbBase is not object:
            super().__init__(db_path=str(db_path))
        else:  # pragma: no cover
            raise RuntimeError("agno is not installed")
        self._learnings_path = learnings_path
        self._learning_lock = threading.RLock()

    # -- storage helpers ---------------------------------------------------

    def _read_rows(self) -> list[dict]:
        if not self._learnings_path.exists():
            return []
        try:
            payload = json.loads(self._learnings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = payload.get("learnings") if isinstance(payload, dict) else payload
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def _write_rows(self, rows: list[dict]) -> None:
        tmp = self._learnings_path.with_suffix(self._learnings_path.suffix + ".tmp")
        payload = {"version": 1, "learnings": rows}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        os.replace(tmp, self._learnings_path)

    @staticmethod
    def _matches(row: dict, filters: dict[str, Any]) -> bool:
        for key, value in filters.items():
            if value is None:
                continue
            if row.get(key) != value:
                return False
        return True

    def _filtered(
        self,
        learning_type: Optional[str] = None,
        user_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        team_id: Optional[str] = None,
        session_id: Optional[str] = None,
        namespace: Optional[str] = None,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
    ) -> list[dict]:
        filters = {
            "learning_type": learning_type,
            "user_id": user_id,
            "agent_id": agent_id,
            "team_id": team_id,
            "session_id": session_id,
            "namespace": namespace,
            "entity_id": entity_id,
            "entity_type": entity_type,
        }
        rows = [row for row in self._read_rows() if self._matches(row, filters)]
        rows.sort(key=lambda row: str(row.get("updated_at") or ""), reverse=True)
        return rows

    # -- agno learning db API ---------------------------------------------

    def upsert_learning(
        self,
        id: str,
        learning_type: str,
        content: dict[str, Any],
        user_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        team_id: Optional[str] = None,
        session_id: Optional[str] = None,
        namespace: Optional[str] = None,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
        workflow_id: Optional[str] = None,
    ) -> None:
        now = _now_iso()
        with self._learning_lock:
            rows = self._read_rows()
            existing = next((row for row in rows if row.get("id") == id), None)
            payload = {
                "id": id,
                "learning_type": learning_type,
                "content": content,
                "user_id": user_id,
                "agent_id": agent_id,
                "team_id": team_id,
                "session_id": session_id,
                "namespace": namespace,
                "entity_id": entity_id,
                "entity_type": entity_type,
                "metadata": metadata,
                "workflow_id": workflow_id,
                "created_at": existing.get("created_at") if existing else now,
                "updated_at": now,
            }
            if existing is not None:
                rows[rows.index(existing)] = payload
            else:
                rows.append(payload)
            self._write_rows(rows)

    def get_learning(
        self,
        learning_type: str,
        user_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        team_id: Optional[str] = None,
        session_id: Optional[str] = None,
        namespace: Optional[str] = None,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        with self._learning_lock:
            rows = self._filtered(
                learning_type=learning_type,
                user_id=user_id,
                agent_id=agent_id,
                team_id=team_id,
                session_id=session_id,
                namespace=namespace,
                entity_id=entity_id,
                entity_type=entity_type,
            )
        return rows[0] if rows else None

    def get_learnings(
        self,
        learning_type: Optional[str] = None,
        user_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        team_id: Optional[str] = None,
        session_id: Optional[str] = None,
        namespace: Optional[str] = None,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        with self._learning_lock:
            rows = self._filtered(
                learning_type=learning_type,
                user_id=user_id,
                agent_id=agent_id,
                team_id=team_id,
                session_id=session_id,
                namespace=namespace,
                entity_id=entity_id,
                entity_type=entity_type,
            )
        return rows[:limit] if limit else rows

    def search_learnings(
        self,
        query: str,
        learning_type: Optional[str] = None,
        user_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        team_id: Optional[str] = None,
        workflow_id: Optional[str] = None,
        session_id: Optional[str] = None,
        namespace: Optional[str] = None,
        entity_id: Optional[str] = None,
        entity_type: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        needle = (query or "").strip().lower()
        rows = self._filtered(
            learning_type=learning_type,
            user_id=user_id,
            agent_id=agent_id,
            team_id=team_id,
            session_id=session_id,
            namespace=namespace,
            entity_id=entity_id,
            entity_type=entity_type,
        )
        if needle:
            rows = [row for row in rows if needle in json.dumps(row.get("content") or {}, default=str).lower()]
        return rows[:limit] if limit else rows

    def delete_learning(self, id: str) -> bool:
        with self._learning_lock:
            rows = self._read_rows()
            kept = [row for row in rows if row.get("id") != id]
            if len(kept) == len(rows):
                return False
            self._write_rows(kept)
            return True

    def delete_user_learnings(self, user_id: str, learning_type: Optional[str] = None) -> int:
        with self._learning_lock:
            rows = self._read_rows()
            kept = [
                row
                for row in rows
                if not (row.get("user_id") == user_id and (learning_type is None or row.get("learning_type") == learning_type))
            ]
            self._write_rows(kept)
            return len(rows) - len(kept)


def local_db(
    db_path: Optional[str | os.PathLike] = None,
    learnings_path: Optional[str | os.PathLike] = None,
) -> LocalLearningDb:
    """Session/runs JSON DB + JSON learnings table under agents/records/agno/."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    return LocalLearningDb(db_path=db_path, learnings_path=learnings_path)


# ---------------------------------------------------------------------------
# learning machine
# ---------------------------------------------------------------------------


def learning_machine(
    db: Any = None,
    *,
    namespace: str = NAMESPACE,
    decision_log: bool = True,
    user_profile: bool = True,
    session_context: bool = True,
    entity_memory: bool = True,
):
    """APEX LearningMachine — decision log + profile + session context + entity memory.

    `learned_knowledge` is left off: it needs a vector Knowledge base (embedder
    + vector db) which this environment does not have; 09.09 knowledge_base is
    the evidence-graded source instead.

    Decision log + entity memory run in AGENTIC mode (the agent calls the tools
    itself); nothing is extracted automatically in dry-run.
    """
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.learn import DecisionLogConfig, LearningMachine, LearningMode

    db = db if db is not None else local_db()
    return LearningMachine(
        db=db,
        namespace=namespace,
        decision_log=DecisionLogConfig(mode=LearningMode.AGENTIC) if decision_log else False,
        user_profile=user_profile,
        session_context=session_context,
        entity_memory=entity_memory,
    )


def record_decision(log, *, decision: str, reasoning: str, decision_type: str = "layer_report", context: str = "", session_id: str | None = None) -> str:
    """Write one DecisionLog row to the learning store; returns the decision id."""
    from agno.learn import DecisionLog

    store = log.decision_log_store
    if store is None:
        raise RuntimeError("learning machine has no decision_log store")
    decision_id = f"dec_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    store.save(
        DecisionLog(
            id=decision_id,
            decision=decision,
            reasoning=reasoning,
            decision_type=decision_type,
            context=context,
            agent_id=AGENT_ID,
            session_id=session_id,
        )
    )
    return decision_id


# ---------------------------------------------------------------------------
# knowledge — read-only FileSystemKnowledge (no embeddings needed)
# ---------------------------------------------------------------------------


def knowledge_base(path: Optional[str | os.PathLike] = None):
    """FileSystemKnowledge over 09.09 knowledge_base — grep/list/get, no embeddings."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.knowledge.filesystem import FileSystemKnowledge

    base = Path(path) if path else KNOWLEDGE_DIR
    if not base.is_dir():
        raise FileNotFoundError(f"knowledge base dir not found: {base}")
    return FileSystemKnowledge(
        base_dir=str(base),
        include_patterns=["*.json", "*.md"],
        exclude_patterns=["**/__pycache__/**"],
    )


def docs_knowledge(path: Optional[str | os.PathLike] = None):
    """FileSystemKnowledge over the workspace docs/ folder (research notes)."""
    base = Path(path) if path else DOCS_DIR
    if not base.is_dir():
        raise FileNotFoundError(f"docs dir not found: {base}")
    return knowledge_base(base)


# ---------------------------------------------------------------------------
# guardrails (Agno pre_hooks)
# ---------------------------------------------------------------------------


def guardrails() -> list:
    """Prompt-injection guardrail for every APEX agent input (pre_hooks)."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.guardrails import PromptInjectionGuardrail

    return [PromptInjectionGuardrail()]


# ---------------------------------------------------------------------------
# evals — deterministic scorers (09.02 stays authoritative)
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"-?\d+\.\d+|-?\d{3,}")


def claim_numbers(text: str) -> list[float]:
    """Numbers in agent prose that must be backed by a deterministic record."""
    return [float(match) for match in _NUMBER_RE.findall(text or "")]


def grounded_numbers(
    content: str | None,
    pool: list[float] | tuple[float, ...],
    *,
    rel_tol: float = 1e-6,
    abs_tol: float = 1e-9,
) -> list[float]:
    """Numbers in `content` that are not present in the deterministic `pool`."""
    available = [float(value) for value in pool]
    missing: list[float] = []
    for number in claim_numbers(str(content or "")):
        if not any(math.isclose(number, value, rel_tol=rel_tol, abs_tol=abs_tol) for value in available):
            missing.append(number)
    return missing


def numeric_grounding_scorer(name: str = "numeric_grounding"):
    """CodeScorer: 1.0 when every number in the run's output is in `expected` (the record pool)."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.scorer import CodeScorer

    def score(run, expected):
        content = getattr(run, "content", run)
        return 1.0 if not grounded_numbers(content, list(expected or [])) else 0.0

    return CodeScorer(score, name=name)


def eval_scorers() -> dict:
    """Deterministic Agno scorers wired to APEX's no-fabricated-numbers rule."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.scorer import OutputScorer

    return {
        "numeric_grounding": numeric_grounding_scorer(),
        "nonempty_output": OutputScorer(min_chars=1, name="nonempty_output"),
    }


def performance_eval(func: Callable, *, num_iterations: int = 1, name: str | None = None):
    """PerformanceEval over a deterministic function (no model needed)."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.eval.performance import PerformanceEval

    return PerformanceEval(
        func=func,
        measure_memory=False,
        warmup_runs=0,
        num_iterations=num_iterations,
        name=name,
        telemetry=False,
    )


# ---------------------------------------------------------------------------
# agent wiring
# ---------------------------------------------------------------------------


def agent_kwargs(
    name: str,
    instructions: list[str] | tuple[str, ...],
    *,
    output_schema: Any = None,
    tools: list[Callable] | None = None,
    db: Any = None,
    learning: bool = True,
    knowledge: bool = True,
    guardrails_on: bool = True,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """`Agent(**kwargs)` for an APEX agent with storage, learning, knowledge, guardrails wired.

    `model` is not set here — the caller passes the live model (dry-run never
    constructs one). `teaching` stays advisory: what LearningMachine stores is
    never a number source.
    """
    kwargs: dict[str, Any] = {
        "name": name,
        "instructions": list(instructions),
        "markdown": False,
        "telemetry": False,
    }
    if output_schema is not None:
        kwargs["output_schema"] = output_schema
    if tools:
        kwargs["tools"] = list(tools)
    if db is not None:
        kwargs["db"] = db
    if learning:
        if db is None:
            db = local_db()
            kwargs["db"] = db
        kwargs["learning"] = learning_machine(db=db)
    if knowledge:
        kwargs["knowledge"] = knowledge_base()
    if guardrails_on:
        kwargs["pre_hooks"] = guardrails()
    if extra:
        kwargs.update(extra)
    return kwargs


def build_agent(
    name: str,
    instructions: list[str] | tuple[str, ...],
    *,
    model: Any = None,
    output_schema: Any = None,
    tools: list[Callable] | None = None,
    db: Any = None,
    learning: bool = True,
    knowledge: bool = True,
    guardrails_on: bool = True,
    extra: dict[str, Any] | None = None,
):
    """Construct an Agno Agent wired by `agent_kwargs`. model=None gives a dry-run object."""
    if not _agno_installed():
        raise RuntimeError("agno is not installed — see apex/agents/AGNO_FEATURES.md")
    from agno.agent import Agent

    kwargs = agent_kwargs(
        name,
        instructions,
        output_schema=output_schema,
        tools=tools,
        db=db,
        learning=learning,
        knowledge=knowledge,
        guardrails_on=guardrails_on,
        extra=extra,
    )
    if model is not None:
        kwargs["model"] = model
    return Agent(**kwargs)


# ---------------------------------------------------------------------------
# feature audit — what Agno 3.3.6 offers here
# ---------------------------------------------------------------------------

FEATURES: tuple[dict[str, Any], ...] = (
    {"feature": "Agent", "module": "agno.agent", "requires": (), "note": "typed single agent (output_schema, tools, instructions)"},
    {"feature": "Team", "module": "agno.team", "requires": (), "note": "multi-role team; optional inside a layer"},
    {"feature": "Workflow", "module": "agno.workflow", "requires": (), "note": "Step / Parallel / Loop / Condition / Router backbone"},
    {"feature": "Structured output", "module": "agno.agent", "requires": (), "note": "output_schema=Pydantic model"},
    {"feature": "Tools / toolkits", "module": "agno.tools", "requires": (), "note": "python callables + toolkits"},
    {"feature": "Guardrails", "module": "agno.guardrails", "requires": (), "note": "PromptInjectionGuardrail, PIIDetectionGuardrail (pre_hooks)"},
    {"feature": "Hooks", "module": "agno.hooks", "requires": (), "note": "pre_hooks / post_hooks (capture_hook)"},
    {"feature": "HITL approvals", "module": "agno.approval", "requires": (), "note": "@approval decorator on tools"},
    {"feature": "Memory manager", "module": "agno.memory.manager", "requires": (), "note": "user memories; capture needs a model"},
    {"feature": "Session summaries", "module": "agno.session.summary", "requires": (), "note": "summarise session history"},
    {"feature": "Compaction", "module": "agno.compaction", "requires": (), "note": "long conversation compaction"},
    {"feature": "LearningMachine", "module": "agno.learn.machine", "requires": (), "note": "unified learning: decision log, profile, session context, entity memory"},
    {"feature": "Learning stores", "module": "agno.learn.stores", "requires": (), "note": "DecisionLogStore, UserProfileStore, SessionContextStore, EntityMemoryStore, UserMemoryStore, LearnedKnowledgeStore"},
    {"feature": "Reasoning", "module": "agno.reasoning", "requires": (), "note": "reasoning steps; needs a live model"},
    {"feature": "Skills", "module": "agno.skills", "requires": (), "note": "LocalSkills (SKILL.md folders)"},
    {"feature": "Knowledge (vector)", "module": "agno.knowledge.embedder.openai", "requires": ("openai",), "note": "Knowledge + embedder + vector_db"},
    {"feature": "Knowledge (filesystem)", "module": "agno.knowledge.filesystem", "requires": (), "note": "FileSystemKnowledge grep/list/get — no embeddings"},
    {"feature": "Scorers", "module": "agno.scorer", "requires": (), "note": "CodeScorer, OutputScorer, ToolCallScorer, CitationScorer, JudgeScorer"},
    {"feature": "PerformanceEval", "module": "agno.eval.performance", "requires": (), "note": "profiles a callable — runs without a model"},
    {"feature": "ReliabilityEval", "module": "agno.eval.reliability", "requires": (), "note": "expected tool-call checks on a run output"},
    {"feature": "AccuracyEval", "module": "agno.eval.agent_as_judge", "requires": (), "note": "LLM judge — needs a live model; advisory only"},
    {"feature": "EvalSuite", "module": "agno.eval.suite", "requires": (), "note": "cases + scorers + judge"},
    {"feature": "Storage (JSON)", "module": "agno.db.json.json_db", "requires": (), "note": "sessions/runs in JSON; learning stubs (extended by LocalLearningDb)"},
    {"feature": "Storage (SQLite)", "module": "agno.db.sqlite.sqlite", "requires": ("sqlalchemy",), "note": "persistent sessions + learnings"},
    {"feature": "Storage (Postgres)", "module": "agno.db.postgres.postgres", "requires": ("sqlalchemy",), "note": "production storage"},
    {"feature": "Scheduler", "module": "agno.scheduler.manager", "requires": ("croniter",), "note": "cron schedules over an HTTP endpoint"},
    {"feature": "AgentOS", "module": "agno.os", "requires": ("fastapi", "uvicorn"), "note": "REST API, approvals queue, MCP"},
    {"feature": "Tracing", "module": "agno.tracing", "requires": ("opentelemetry",), "note": "OpenTelemetry traces"},
    {"feature": "Model provider (OpenAI-compatible)", "module": "agno.models.openai", "requires": ("openai",), "note": "live model; needs APEX_AGENT_MODEL + OPENAI_API_KEY"},
    {"feature": "Model provider (Anthropic)", "module": "agno.models.anthropic", "requires": ("anthropic",), "note": "alt provider"},
    {"feature": "MCP tools", "module": "agno.tools.mcp", "requires": ("mcp",), "note": "MCP server tools"},
)


def feature_audit() -> list[dict[str, Any]]:
    """Probe every Agno 3.3.6 feature: importable here, and what package it still needs."""
    rows: list[dict[str, Any]] = []
    for entry in FEATURES:
        missing = [
            pkg
            for pkg in entry["requires"]
            if importlib.util.find_spec(pkg) is None
        ]
        detail = "ok"
        importable = True
        try:
            importlib.import_module(entry["module"])
        except Exception as exc:  # missing dependency at import time
            importable = False
            detail = f"{type(exc).__name__}: {str(exc)[:140]}"
        available = importable and not missing
        if not importable and not missing:
            missing = [detail.split("'")[1]] if "'" in detail else []
        rows.append(
            {
                "feature": entry["feature"],
                "module": entry["module"],
                "available": available,
                "missing": missing,
                "note": entry["note"],
                "detail": detail if not importable else ("ok" if available else "missing: " + ", ".join(missing)),
            }
        )
    return rows


def setup_status() -> dict[str, Any]:
    """JSON summary: agno version, storage paths, feature audit."""
    return {
        "agno_version": agno_version(),
        "agno_installed": _agno_installed(),
        "storage": {
            "sessions_db": str(SESSIONS_DB),
            "learnings_db": str(LEARNINGS_DB),
            "knowledge_base": str(KNOWLEDGE_DIR),
            "docs_knowledge": str(DOCS_DIR),
        },
        "limits": LIMITS,
        "features": feature_audit(),
    }


def _init_storage() -> dict[str, Any]:
    AGNO_RECORDS_DIR.mkdir(parents=True, exist_ok=True)
    if not LEARNINGS_DB.exists():
        LEARNINGS_DB.write_text(json.dumps({"version": 1, "learnings": []}, indent=2), encoding="utf-8")
    # sessions.json is written by JsonDb on the first real session/run.
    return {
        "sessions_db": str(SESSIONS_DB),
        "sessions_db_exists": SESSIONS_DB.exists(),
        "learnings_db": str(LEARNINGS_DB),
    }


def _selftest() -> dict[str, Any]:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        db = local_db(db_path=Path(tmp) / "sessions.json", learnings_path=Path(tmp) / "learnings.json")
        machine = learning_machine(db=db)
        decision_id = record_decision(
            machine,
            decision="no_trade",
            reasoning="selftest: deterministic gate is authoritative",
            context="EURUSD 2026-12-20",
        )
        rows = machine.decision_log_store.search(agent_id=AGENT_ID, limit=5)
        return {"decision_id": decision_id, "recalled": [row.id for row in rows], "stores": sorted(machine.stores)}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="APEX Agno feature setup")
    parser.add_argument("--status", action="store_true", help="print the feature audit as JSON")
    parser.add_argument("--init", action="store_true", help="create storage dir + learnings table")
    parser.add_argument("--selftest", action="store_true", help="decision-log round-trip in a temp dir")
    args = parser.parse_args(argv)

    if args.init:
        print(json.dumps(_init_storage(), indent=2))
    if args.selftest:
        print(json.dumps(_selftest(), indent=2))
    if args.status or not (args.init or args.selftest):
        print(json.dumps(setup_status(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
