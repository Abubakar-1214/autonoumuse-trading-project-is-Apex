---
title: Agno 3.3.6 — APEX ke liye har feature ka setup
component: agents
layer: agents
status: implemented
updated: 2026-12-31
---

# Agno 3.3.6 — APEX ke liye har feature ka setup

Har Agno feature ka audit (jo install mein mawjood hai, jo import hota hai, jo package
ya key mangta hai) aur APEX agent layer mein uska kaam, storage path, guardrail aur
halat. Code: `agents/agno_setup.py` — tests: `tests/test_agno_setup.py`.

> Rule: **numbers hamesha deterministic layer records se aate hain.** Agno ka
> learning, memory, knowledge, eval aur judge — sab advisory/anchor hain, koi
> record ya gate nahi badalta. Layer 08 mein zero LLM. Dry-run default hai.

## 0. Ek line ka jawab

- **Aaj dry-run mein chal raha hai (no key, no naya package):** `Agent`, `Team`,
  `Workflow` (`Step`/`Steps`/`Parallel`/`Loop`/`Condition`/`Router`), structured
  output (`output_schema`), tools, `PromptInjectionGuardrail` + `PIIDetectionGuardrail`,
  hooks, `@approval` (HITL), **`LearningMachine`** (decision log, user profile,
  session context, entity memory) apni JSON learnings table par, **`FileSystemKnowledge`**
  knowledge base (no embeddings), `CodeScorer`/`OutputScorer`, `PerformanceEval`,
  `ReliabilityEval`, `EvalSuite` (structure), JSON session storage (`JsonDb`).
- **Package missing hai:** `sqlalchemy` (SQLite/Postgres), `fastapi`+`uvicorn`
  (AgentOS), `opentelemetry` (tracing), `croniter` (scheduler), `openai`/
  `anthropic`/`mcp` (live model / MCP), vector embedders (`openai`, `lancedb`, …).
- **Key chahiye:** koi bhi live model (`APEX_AGENT_MODEL` + provider key), LLM
  judge (`AccuracyEval` / `AgentAsJudgeEval` / `JudgeScorer`), memory capture
  (`MemoryManager`, user profile / session context extraction).
- **Setup module (`agents/agno_setup.py`) aaj hi:** JSON storage (`LocalLearningDb`),
  `LearningMachine`, knowledge, guardrails, scorers, `Agent(...)` kwargs, feature audit,
  CLI (`--status`, `--init`, `--selftest`). 19 tests.

## 1. Agno 3.3.6 audit — kya hai, kya chalega

`venv`: `E:\Desktop\autnoumuse trading\.venv` (agno 3.3.6). `python agents/agno_setup.py --status`
live audit deta hai; yeh table usi ka commit-snapshot hai.

| Feature | Agno module | Kya karta hai | Yahan halat |
|---|---|---|---|
| **Agent** | `agno.agent` | Typed single agent: instructions, tools, `output_schema`, `db`, `learning`, `knowledge`, `pre_hooks` | **usable** (dry-run: `model=None` se construct hota hai) |
| **Team** | `agno.team` | Members (agents/teams) ko coordinate/route/delegate karna | **usable** (abhi koi team nahi — optional layer ke andar) |
| **Workflow** | `agno.workflow` | Fixed-order backbone: `Step`, `Steps`, `Loop`, `Condition`, `Parallel`, `Router`, `StepOutput(stop=True)` | **usable**; decision cycle `agents/decision_cycle.py` mein use ho raha hai |
| **Structured output** | Agent `output_schema=` | Pydantic model validate → free text nahi | **usable**; `LayerAgentOutput` (`agents/layer_agent.py`) |
| **Tools / toolkits** | `agno.tools` | Python callables + toolkit classes; `tool_call_limit` | **usable**; layer ke `_tools/run_*.py` tools |
| **Guardrails** | `agno.guardrails` | `PromptInjectionGuardrail`, `PIIDetectionGuardrail`, `OpenAIModerationGuardrail` | **usable** (injection/PII), moderation needs `openai` |
| **Hooks** | `agno.hooks` | `@hook` decorator; `pre_hooks` / `post_hooks`; `LearningMachine.capture_hook()` | **usable** |
| **HITL approvals** | `agno.approval` | `@approval` tool decorator — tool call insaan ke approve par chalti hai | **usable** (approval queue AgentOS ke saath) |
| **Memory manager** | `agno.memory.manager` | User memories capture/update; agentic memory tools | import OK; **capture needs model + sqlalchemy/SqliteDb** (aaj off) |
| **Session summaries** | `agno.session.summary` | Lambi history ka summary | usable; summary needs model |
| **Compaction** | `agno.compaction` | Long conversation compaction | usable; live me hi kaam aata hai |
| **LearningMachine** | `agno.learn.machine` | Unified learning: stores + recall + tools + curator | **usable** (our `LocalLearningDb`) |
| **Learning stores** | `agno.learn.stores` | `user_profile`, `user_memory`, `session_context`, `entity_memory`, `learned_knowledge`, `decision_log` | **usable** (5/6; `learned_knowledge` vector KB chahta hai) |
| **Reasoning** | `agno.reasoning` | Reasoning steps / models | import OK; **live model chahiye** |
| **Skills** | `agno.skills` | `LocalSkills(path)` — `SKILL.md` folders | import OK; APEX ka apna skills folder nahi |
| **Knowledge (vector)** | `agno.knowledge` + `embedder`/`vectordb` | Embeddings + vector search + readers/chunking | **missing**: embedder (`openai`), vectordb (`lancedb`/`chroma`/…) |
| **Knowledge (filesystem)** | `agno.knowledge.filesystem` | `FileSystemKnowledge(base_dir)` — `grep_file`, `list_files`, `get_file` tools, no embeddings | **usable** — 09.09 knowledge_base par wired |
| **Scorers** | `agno.scorer` | `CodeScorer`, `OutputScorer`, `ToolCallScorer`, `CitationScorer`, `GroundednessScorer`, `JudgeScorer` | **usable** (`JudgeScorer` needs model) |
| **AccuracyEval / AgentAsJudgeEval** | `agno.eval.accuracy`, `agno.eval.agent_as_judge` | LLM judge vs expected output / rubric | import OK; **live model chahiye** (advisory only) |
| **ReliabilityEval** | `agno.eval.reliability` | Run output ke expected tool calls / arguments check karna | **usable** (run output par) |
| **PerformanceEval** | `agno.eval.performance` | Callable ka runtime/memory profile | **usable** — bina model chalta hai |
| **EvalSuite** | `agno.eval.suite` | `Case` list + `scorers` + judge → suite run | **usable** (structure); 09.02 deterministic suite hi authoritative |
| **Storage (JSON)** | `agno.db.json.json_db` | `JsonDb` — sessions/runs JSON file; learning methods **NotImplementedError** (3.3.6) | **usable for sessions**; humne learning table `LocalLearningDb` mein extend ki |
| **Storage (in-memory)** | `agno.db.in_memory` | RAM DB | usable; tests ke liye; learning stubs |
| **Storage (SQLite)** | `agno.db.sqlite` | Sessions + learnings, persistent | **missing**: `sqlalchemy` |
| **Storage (Postgres)** | `agno.db.postgres` | Production DB | **missing**: `sqlalchemy` (+ driver) |
| **Scheduler** | `agno.scheduler` | Cron `Schedule` + `ScheduleManager(db)` | **missing**: `croniter` (3.3.6 mein `ScheduleManager.create()` isi par girta hai) |
| **AgentOS** | `agno.os` | FastAPI app: `/agents`, `/workflows`, `/schedules`, `/approvals`, MCP | **missing**: `fastapi`, `uvicorn` |
| **Tracing** | `agno.tracing` | OpenTelemetry traces | **missing**: `opentelemetry` |
| **Model providers** | `agno.models.openai`, `agno.models.anthropic` … | Live LLM providers | **missing**: `openai` / `anthropic` package + key |
| **MCP tools** | `agno.tools.mcp` | MCP server tools agent mein | **missing**: `mcp` |
| **Session / runs** | `agno.session`, `agno.run` | Session + run records (`RunOutput`) | **usable** |

Verify khud se: `python agents/agno_setup.py --status` (JSON: `agno_version`, `storage`, `features[]`
with `available`, `missing`, `detail`).

## 2. APEX mein har feature kaise use hoga

Paths sab workspace ke andar (koi secret nahi; keys sirf env variable ke naam se):

| Feature | APEX use | Storage / config | Number-honesty guardrail | Halat |
|---|---|---|---|---|
| **Workflow** | Decision cycle (`agents/decision_cycle.py`), daily layer cycle | in-process; session DB optional (`agno_setup.local_db()`) | `StepOutput(stop=True)` gate par; gate `stop` ke baad `decide` nahi chalta | done (pilot) |
| **Agent + output_schema** | 11 layer agents (00–10), A-07 reviewer | `.venv`; `agents/records/agno/` (sessions.json, live) | `agents/layer_agent.py:apply_guardrails` — fabricated number/field/source reject; verdict pin; `unavailable` preserved | done (dry-run); live wiring `build_live_agent` → `agno_setup.agent_kwargs` |
| **Team** | Optional: L-02 broadcast, L-03 coordinate, L-05 route, L-07 coordinate (jab ek layer mein 2+ judgment roles) | — | Team ka output bhi wahi `LayerAgentOutput` schema + guardrails | later |
| **Parallel / Condition / Router** | L-02..L-05 parallel steps; gate condition | `agno.workflow` | step order `INTERFACES.md` se locked; stop semantics | later |
| **Tools** | layer ke `_tools/run_*.py` deterministic entry points (`LayerToolbox`) | `agents/layer_specs.py` | tool output record path + field; agent ka number record se match | done (pilot 06, 09) |
| **Structured output** | `LayerAgentOutput` (`apex.layer.agent_report/v1`) | `_shared/records.py` schema | Pydantic validate + `records.validate` envelope | done |
| **Guardrails (prompt injection / PII)** | har agent ka `pre_hooks` (aaj: injection) | `agno_setup.guardrails()` | input check — jailbreak/instruction-override block | **wired in `agno_setup.build_agent` / `agent_kwargs`** |
| **Hooks** | `pre_hooks` (guardrails), `post_hooks` (`LearningMachine.capture_hook()` later), `@hook` | `agno.hooks` | hooks advisory; record write script ka kaam | usable |
| **HITL approvals** | `@approval` on 08.04 order send, 08.08 kill-switch disarm, 09.06 promotion | approval queue via AgentOS (later) | insaan hi authorize kare; LLM approval nahi de sakta | later (decorator usable aaj) |
| **LearningMachine** | L-09 / sab layer agents ke liye decision log + entity memory + profile + session context | `agents/records/agno/` (learnings.json) | learning advisory: records nahi badalti; koi number learn store se nahi aata | **implemented (dry-run)** |
| **MemoryManager** | user memories for owner | `SqliteDb`/`PostgresDb` (later) | memory fact nahi — sirf context | later (sqlalchemy) |
| **Session summaries / Compaction** | lambi sessions ka summary | session DB | summary advisory | later |
| **Knowledge (FileSystemKnowledge)** | 09.09 claims + entities (read-only), docs (`docs/`). Agent `knowledge=` + tools `grep_file`/`list_files`/`get_file` | `09_learning_eval/09_knowledge_base` (default); `agno_setup.docs_knowledge()` | claim evidence-graded; naya claim sirf 09.09 record se; retrieved text number source nahi (record path cite lazmi) | **implemented (dry-run)** |
| **Knowledge (vector)** | future: embeddings par semantic search | needs `openai` embedder + vectordb | same as above | later (packages) |
| **Evals — deterministic** | 09.02 `evaluation_harness.run_suite` authoritative | `09_learning_eval/02_evaluation_harness` | scoring Python ka; suite `apex.eval.run/v1` | done |
| **Evals — Agno scorers** | `numeric_grounding` (`CodeScorer`) + `OutputScorer`; `PerformanceEval` per tool/cycle | `agno_setup.eval_scorers()`, `agno_setup.performance_eval(fn)` | **`numeric_grounding`**: run output ka har number record pool mein hona chahiye, warna 0.0 | **implemented (dry-run)** |
| **Evals — judge (`AccuracyEval`, `AgentAsJudgeEval`, `JudgeScorer`)** | optional advisory judge on L-09 | needs live model key | judge advisory only — status/score/gate nahi badal sakta | later (key) |
| **ReliabilityEval / EvalSuite** | tool-call reliability; suite banao cases se | `agno.eval` | expected tool calls/schema check | usable structure; pilot later |
| **Storage** | sessions/runs + learnings: `LocalLearningDb` (`sessions.json`, `learnings.json`) | `agents/records/agno/` | layer records disk par hi source of truth; DB observability ke liye | **implemented (JSON)**; SQLite/Postgres later (sqlalchemy) |
| **Scheduler** | daily cycle / week cadence | `ScheduleManager(db)` | deterministic `_tools/run_*.py` trigger hi; schedule sirf call karta hai | later (croniter) |
| **AgentOS** | REST/MCP surface: `/agents`, `/workflows`, `/schedules`, `/approvals` | `127.0.0.1` only, `fastapi`+`uvicorn` | approval queue insaan ke liye | later (packages) |
| **Tracing** | OpenTelemetry traces → L-10 10.06 trace record | `opentelemetry` | `telemetry=False` aaj (dry-run, koi outbound call nahi) | later (packages) |
| **Reasoning** | optional strong-tier (L-06/L-07) | live model | reasoning steps advisory | later (key) |
| **Skills (LocalSkills)** | future: APEX skill folders | — | skills instructions hain, numbers nahi | optional |
| **MCP tools** | future: broker/data MCP servers | needs `mcp` | tool output record se hi | later |

## 3. Learning system (owner ka focus) — detail

`agno.learn.LearningMachine(db=..., model=..., namespace="apex", ...)` ek orchestrator hai; har
store apna config leta hai. `LearningMode`:

| Mode | Matlab | APEX mein |
|---|---|---|
| `ALWAYS` | har response ke baad automatic extraction (model se) | user profile / session context (live model par) |
| `AGENTIC` | agent khud tool call karke likhta hai | **decision log**, **entity memory** (aaj) |
| `PROPOSE` | agent propose karta hai, insaan confirm karta hai | `learned_knowledge` (later) |
| `HITL` | reserved — koi store support nahi karta | use nahi |

Stores aur unke tools (agno 3.3.6 se verify):

| Store | Scope | Kya rakhta hai | Tools / capture | APEX mein |
|---|---|---|---|---|
| `decision_log` | agent | decisions + reasoning + outcome | `log_decision`, `record_outcome`, `search_decisions` (AGENTIC) | **on** — har layer report ka decision+reasoning reason store; `agno_setup.record_decision()` |
| `entity_memory` | entity (`instrument`, `model`, `component`, …) | entity ke facts/events/relations | `remember_about`, `link_entities`, `search_entities`, `forget` (AGENTIC) | **on** — e.g. `EURUSD`, `06.09_calibration` |
| `user_profile` | user | structured profile (name/…) | `update_profile` (auto-extract needs model) | **on** — owner profile; capture live par |
| `session_context` | session | session ka summary/goal/plan/progress | auto extract (needs model) | **on** — `(pair, as_of)` session |
| `user_memory` | user | unstructured observations | capture needs model | off (later) |
| `learned_knowledge` | namespace | reusable insights vector store mein | needs vector `knowledge` | off (no embedder) |

- `LearningMachine.get_tools()` — aaj `remember_about`, `link_entities`, `search_entities`,
  `forget`, `log_decision`, `record_outcome`, `search_decisions` deta hai.
- Store `db` ka contract: `upsert_learning`, `get_learning`, `get_learnings`, `search_learnings`,
  `delete_learning`. Agno 3.3.6 ka `JsonDb` / `InMemoryDb` inko `NotImplementedError` karte
  hain; **`LocalLearningDb`** (`JsonDb` subclass) inko `agents/records/agno/` (learnings.json)
  par implement karta hai.
- bina model: machine ban jati hai, stores read/write karte hain; capture tools `"No model provided"`
  dete hain (dry-run; koi network call nahi). Live par `learning=` Agent ke saath attach hota hai
  aur agent ka model use hota hai — `agno_setup.agent_kwargs(...)` yeh already karta hai.
- Curator (`machine.curator`) — memory maintenance; later.

## 4. `agents/agno_setup.py` — API

| Function / class | Kya deta hai |
|---|---|
| `LocalLearningDb(db_path, learnings_path)` | `JsonDb` sessions/runs + JSON learnings table (`agents/records/agno/` — sessions.json, learnings.json) |
| `local_db(db_path=None, learnings_path=None)` | wired `LocalLearningDb` (default paths) |
| `learning_machine(db=None, namespace="apex", ...)` | `LearningMachine`: decision_log (AGENTIC), user_profile, session_context, entity_memory |
| `record_decision(log, decision=..., reasoning=..., ...)` | ek DecisionLog row likhta hai, id deta hai |
| `knowledge_base(path=None)` / `docs_knowledge(path=None)` | `FileSystemKnowledge` over 09.09 knowledge_base / `docs/` (read-only) |
| `guardrails()` | `[PromptInjectionGuardrail()]` (pre_hooks) |
| `claim_numbers` / `grounded_numbers` / `numeric_grounding_scorer()` | numbers extract + record pool ke bahar wale pakadna; `CodeScorer` |
| `eval_scorers()` | `numeric_grounding` + `nonempty_output` |
| `performance_eval(func, num_iterations=1)` | `PerformanceEval` (bina model) |
| `agent_kwargs(name, instructions, output_schema=..., tools=..., db=..., learning=True, knowledge=True)` | `Agent(**kwargs)` ke liye sab wired: db, learning, knowledge, pre_hooks; `telemetry=False` |
| `build_agent(...)` | upar se `agno.agent.Agent`; `model=None` → dry-run object |
| `feature_audit()` / `setup_status()` | live probe: har feature `available`/`missing` |
| `main(["--status" | "--init" | "--selftest"])` | CLI |

`agents/layer_agent.py:build_live_agent` ab `agno_setup.agent_kwargs(...)` se build hota hai —
live agent ko learning + knowledge + injection guardrail automatically milte hain.

## 5. Jo abhi package / key maangta hai

| Cheez | Kya missing hai | Unlock command (owner ki marzi) |
|---|---|---|
| live model (agent) | `openai` package + `APEX_AGENT_MODEL` + `OPENAI_API_KEY` | `pip install openai` (venv mein) |
| SQLite storage (sessions + learnings real DB) | `sqlalchemy` | `pip install sqlalchemy` → `from agno.db.sqlite import SqliteDb` |
| Postgres storage | `sqlalchemy` + driver | `pip install sqlalchemy psycopg` |
| AgentOS API | `fastapi`, `uvicorn` | `pip install fastapi uvicorn` |
| Scheduler | `croniter` | `pip install croniter` |
| Tracing | `opentelemetry` packages | `pip install opentelemetry-api opentelemetry-sdk` |
| Vector knowledge | embedder (`openai`) + vector db (`lancedb`/`chroma`/`qdrant_client`) | `pip install lancedb` + embedder |
| LLM judge evals | live model key | same as live model |
| MCP tools | `mcp` | `pip install mcp` |
| Anthropic provider | `anthropic` | `pip install anthropic` |

Keys kabhi file mein nahi — sirf env variable ke naam (`OPENAI_API_KEY`, `APEX_AGENT_MODEL`).

## 6. Guardrails — deterministic numbers honest rakhne ka rule

1. **Records = truth.** `apex` layers ke records (`_shared/records.py` envelope) hi numbers ka
   source hain; `agents/records/agno/` mein kuch bhi fact nahi banta.
2. **Learning advisory.** LearningMachine / memory / knowledge se aayi baat `LayerAgentOutput`
   ke finding mein sirf `evidence_tier="narrative_only"` ya cited record ke saath aa sakti hai.
3. **No fabricated numbers.** `apply_guardrails` (layer_agent): har finding ka `source` record
   exist kare, `field` + `value` record se match kare, claim ke numbers record mein hon;
   warna violation. Agno eval side par `numeric_grounding` `CodeScorer` wahi rule run output
   par lagata hai.
4. **Verdict pinned.** Deterministic verdict rule / gate (06.10, 07.10) pin rehta hai;
   agent override → `gate_override_blocked`. `unavailable` stays unavailable.
5. **Evals advisory.** 09.02 deterministic eval suite authoritative; Agno `AccuracyEval` /
   `AgentAsJudgeEval` / `JudgeScorer` judge block aur `run_suite` ke overall ko nahi chhoote.
6. **HITL.** order send / kill-switch disarm / promotion insaan ki approval ke bina nahi.
7. **Dry-run + no telemetry.** koi key/model na ho to koi network call nahi (`telemetry=False`);
   injection guardrail input block karta hai.

## 7. Check

```
python agents/agno_setup.py --status
python agents/agno_setup.py --selftest
python -m unittest tests.test_agno_setup
python -m unittest discover -s tests
python -I _tools/links.py
python -I _tools/paths.py
```

Verified (2026-12-31, device Abubakar, venv agno 3.3.6): `tests.test_agno_setup` 19/19 pass;
`--selftest` decision log round-trip OK; suite = pre-existing 3 `test_pipeline.TestPipelineComposes`
failures ke ilawa green; links/paths clean.

## 8. Status

- **Implemented (dry-run):** `LocalLearningDb`, `LearningMachine` (4 stores), knowledge
  (FileSystemKnowledge over 09.09 knowledge_base + docs), injection guardrail pre-hook,
  deterministic scorers + PerformanceEval, Agent wiring, feature audit + CLI, tests,
  `build_live_agent` integration.
- **Later (package/key):** SQLite/Postgres storage, AgentOS, scheduler, tracing, vector
  knowledge, live models, LLM judge evals, MCP, reasoning, Team/Parallel rollouts.
