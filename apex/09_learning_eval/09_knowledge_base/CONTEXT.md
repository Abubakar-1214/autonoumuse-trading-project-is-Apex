---
title: 09.09 — Knowledge Base aur Research Graph
component: knowledge_base
layer: 09
status: implemented
updated: 2026-12-29
---

# 09.09 — Knowledge Base aur Research Graph

## Kaam

Versioned **knowledge graph**: currencies, events, mechanisms, models, strategies,
sources aur findings ke darmiyan relationships — har claim ke saath **evidence grade**,
source link aur contradiction tracking. Unsupported claim fact nahi banta; jo research
note se aaya hai woh `literature` / `hypothesis` grade ka hai jab tak kisi record se
validate na ho. Retrieval context deta hai (research memory), magar koi decision khud
nahi leta.

## Research basis

| Baat | Kahan se |
|---|---|
| Knowledge graph / research memory: currencies, events, mechanisms, models, strategies, sources, findings ke relationships; evidence grade, source links, contradiction tracking; failure: unsupported claim fact ban jaye | `../../../notion_research/layer09.md` §2 |
| `Knowledge` + `search_knowledge=True` — research notes, indicator catalogue, playbooks (L09) | `../../../docs/agno-layer-research.md` §Layer 09 |
| Research library (Forex fundamentals, microstructure, stats & signal research, reference papers) | `../../../docs/notion-research-map.md` §2 |
| Validation verdicts as evidence | `../../07_strategy/02_research_protocol/CONTEXT.md` |
| Hypothesis registry — claim + mechanism + status | `../../07_strategy/01_hypothesis_registry/CONTEXT.md` |
| Calibration / skill vs random walk | `../../06_forecasting/09_calibration/CONTEXT.md` |
| Experiment registry (09.01) | `../01_experiment_registry/CONTEXT.md` |
| Research question queue (09.10) | `../10_research_question_queue/CONTEXT.md` |
| Evidence pehle, claim baad — non-negotiable | `../../AGENTS.md` |

## Research — jo data sach mein maujood hai (2026-12-29)

| Cheez | Halat | Knowledge base mein |
|---|---|---|
| Research notes | **Maujood** — `../../../notion_research/` (layer00–layer10, indicator catalogue, synthesis, shortHorizon, vision), docs | 5 `literature` grade claims (source link + sha256 ke saath), max grade `literature` |
| Validation results (07.02) | **Maujood** — 33 records: 0 validated, 8 rejected, 10 thin, 15 unavailable | `observed` claim: "33 hypothesis validation records exist: 0 validated, 8 rejected, 10 thin, 15 unavailable" (33 source links) |
| Calibration (06.09) | **Maujood** — EURUSD / XAUUSD 2026-12-20. Brier skill vs random walk: EURUSD 1w -0.0144, 1m -0.0631, 3m -0.1527; XAUUSD 1w +0.0043, 1m -0.0017, 3m +0.0688 | 2 `observed` claims with exact per-horizon numbers (not a blanket "≤ 0" — XAUUSD 1w/3m positive hain) |
| Strategy library (07.04) | **Khali** — 0 specs, `library_state: empty` | `observed` claim: "strategy library is empty: 0 strategy specs" |
| Cost model (07.06) | **Maujood** — EURUSD round-trip ex-carry 2.0 bps (min edge 2.5); XAUUSD 1.1312 bps (min edge 1.414) | 2 `observed` claims (per instrument) |
| Hypothesis registry (07.01) | **Maujood** — 33 hypotheses (26 proposed, 2 rejected, 5 blocked, 0 validated) | `observed` claim |
| Experiments (09.01) | **Maujood** — 33 experiment records + 2 episodes; 17 missing outcome | `observed` claim |
| Fills / track record | **Nahi** — 0 fills, 0 trades | koi live performance claim nahi; koi `validated` claim nahi |
| Claims registry | **Nahi tha** — pehli baar bana | 13 claims + 13 entities + index |

Aaj ka expected jawab: knowledge base `indexed` — 13 claims: **8 `observed` facts +
5 `literature` hypotheses, 0 `validated`**, 13 entities, 0 open contradictions.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Validation results (07.02) | `../../07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` | evidence claim (latest <= `--date`) |
| Hypothesis registry (07.01) | `../../07_strategy/01_hypothesis_registry/registry/index.json` | state claim |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | state claim |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | cost claims |
| Calibration (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` | calibration claims |
| Experiments (09.01) | `../01_experiment_registry/experiments/index.json` | state claim |
| Research notes | `../../../notion_research/layer09.md`, `../../../docs/agno-layer-research.md`, `../../../docs/notion-research-map.md` | literature claims |
| Claim feed | `--claims <json>` | haan — manual claims (JSON array ya JSONL) |
| Existing records | `claims/<claim_id>.json`, `contradictions/<contradiction_id>.json` | idempotent resume |

## Does

- **Claim record** (`apex.knowledge.claim/v1`): `claim_id` (`clm-` + 16-hex digest of
  normalised statement + sorted entity ids), `statement`, `entities[]` (entity ids),
  `entity_refs[]` (`{entity_id, kind, name}`), `topic`, `stance` (`affirm` / `deny`),
  `evidence_grade` (`validated` / `observed` / `literature` / `hypothesis` / `ungraded`),
  `status` (`fact` / `hypothesis` / `contradicted` / `rejected`), `sources[]`
  (`{path, digest, kind, exists}` — har source link corpus mein check hota hai),
  `valid_as_of`, `supersedes` / `superseded_by`, `contradictions[]`, `metrics`,
  `limits`.
- **Grade rule (enforced, clamped):** source grade cap = best of (`validated` only
  when a validation record's `verdict == validated`; `observed` for on-disk layer
  record/data; `literature` for `notion_research/` / `docs/` notes; else `ungraded`).
  `fact` sirf `observed` / `validated` par; research-note claim max `literature` +
  `hypothesis`; koi valid source na ho → `ungraded` + `hypothesis`. Requested grade /
  status clamp ho to `limits.grade_clamped` / `limits.status_clamped` mein likha jata hai.
- **Entity record** (`apex.knowledge.entity/v1`, rebuildable projection):
  `entity_id` (`ent-` + digest of kind + name), `kind` (`currency` / `instrument` /
  `event` / `mechanism` / `model` / `strategy` / `source` / `finding`), `name`,
  `claims[]`, `related[]` (`{entity_id, kind, name, via[]}` — same claim mein
  co-occurrence).
- **Contradiction tracking** (`apex.knowledge.contradiction/v1`): same `topic` +
  shared entity (ya dono entities khali) + opposite `stance` → dono claim ids,
  `entity`, `topic`, `status: open`, `resolution: null`, `opened_as_of`; contradiction
  chupke se resolve nahi hota. Naye claims par `contradictions[]` link; purane claim
  files immutable rehte hain, index + contradiction record se link dikhta hai.
- **Retrieval context:** `retrieve(claims, query, as_of)` → token match on statement,
  topic aur entity names; sirf `valid_as_of <= as_of`; provenance (sources, grade,
  status, contradictions) ke saath. `retrieve_store(kb_dir, ...)` disk se loads karta hai.
- **Index:** `index.json` — `as_of`, `status` (`indexed` / `empty`), `counts`
  (`claims`, `by_grade`, `by_status`, `entities`, `sources`, `contradictions`
  `{open, resolved}`), claim rows (with `superseded_by` derived from `supersedes`
  links), entity rows, contradiction rows. No timestamp → deterministic.
- **No mutation:** claim file create-only (`open(..., "x")`); same id + same content
  (except `contradictions` links) → duplicate skip; differing content → conflict,
  exit 1, kuch likha nahi. Update = naya claim + `supersedes`; index purane claim ka
  `superseded_by` dikhata hai.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.knowledge.claim/v1` | `claim_id`, `statement`, `entities`, `evidence_grade`, `status`, `sources`, `valid_as_of`, `topic`, `stance`, `supersedes`, `superseded_by`, `contradictions`, `limits` | `claims/<claim_id>.json` |
| `apex.knowledge.entity/v1` | `entity_id`, `kind`, `name`, `claims`, `related` | `entities/<entity_id>.json` |
| `apex.knowledge.index/v1` | `as_of`, `status`, `counts`, `claims`, `entities`, `contradictions` | `index.json` |
| `apex.knowledge.contradiction/v1` | `contradiction_id`, `entity`, `topic`, `claim_a`, `claim_b`, `status`, `resolution`, `opened_as_of` | `contradictions/<contradiction_id>.json` |

Nullable: claim `topic`, `stance`, `supersedes`, `superseded_by`; contradiction
`entity`, `topic`, `resolution`.

**Writes:** `claims/<claim_id>.json`, `entities/<entity_id>.json`,
`contradictions/<contradiction_id>.json`, `index.json`.

## Logic design (step-by-step)

1. **Derived claims (point-in-time):** per source directory the latest record with
   date `<= --date`; validation summary (counts by verdict + 33 source links),
   hypothesis registry, strategy library, experiment registry, calibration per pair
   (per-horizon Brier skill numbers), cost per instrument (base round-trip + min edge).
   Source record missing → koi claim nahi; unreadable → problem, exit 1.
2. **Literature claims:** fixed catalogue from the research notes; source classified
   `literature`; `valid_as_of` = note file's modification date (2026-12-11; note has
   no publication date); note missing → skip; note date > `--date` → skip.
3. **Manual feed (`--claims`):** statement, entities, optional sources, `valid_as_of`
   (default `--date`), requested grade/status, `topic`, `stance`, `supersedes`.
   Grades/statuses clamped by the grade rule; invalid item → exit 2, kuch likha nahi.
4. **Claim build:** normalise statement + sorted entity ids → deterministic `claim_id`;
   sources resolved against apex root (research notes beside apex bhi) with sha256;
   grade from sources (clamped); `limits` includes standard advisory/evidence limits.
5. **Dedupe + pre-flight:** same id in candidates → collapse if identical, else problem;
   existing claim with same id → compare ignoring `contradictions`; differing content
   → conflict exit 1, nothing written.
6. **Contradiction check:** over existing + new claims (same topic, opposite stance,
   shared entity) → deterministic `contradiction_id`; new claims get the link;
   contradiction record create-only with `status: open`.
7. **Immutable write:** claim files and contradiction files create-only; duplicate
   skip; existing record never overwritten.
8. **Entities:** rebuild projections from all claims on disk (claims list, co-occurrence
   related links); stale entity files removed.
9. **Index:** counts by grade/status, entity summary, contradiction summary, claim rows
   with `supersedes` / `superseded_by` mapping; written deterministically.
10. **Retrieval / exit codes:** optional `--query` with `--as-of`, `--grade`,
    `--status`; 0 ok; 1 source/registry broken or conflict; 2 unusable input.

**Look-ahead kyun nahi:** record claims ka `valid_as_of` source record ki date hai;
future-dated indexes skip; literature claims note ki file date se; retrieval
`valid_as_of <= as_of` filter karta hai. Koi wall-clock date claim mein deposit nahi
hoti (feed ka default `--date` hai).

## Check

```
python _tools/run_knowledge_base.py --date 2026-12-29
python _tools/run_knowledge_base.py --date 2026-12-29          # second run: 0 written
python _tools/run_knowledge_base.py --date 2026-12-29 --query "calibration" --as-of 2026-12-20
python -m unittest tests.test_knowledge_base
python -I _tools/links.py
python -I _tools/paths.py
```

- Bina source claim → `ungraded` + `hypothesis` (fact nahi)
- Research note claim `validated` grade nahi le sakta (clamped to `literature`)
- Opposing claims (same topic + entity) → contradiction record open, dono linked
- Retrieval `as_of` se future claims exclude
- Aaj: 8 observed facts (0 validated, calibration numbers, library empty, costs) + 5 literature hypotheses; 0 contradictions

## Failure modes

| Kya | Rok |
|---|---|
| Unsupported claim fact ban jaye | evidence grade + source link zaroori; `ungraded` = hypothesis; grade clamp limits mein |
| Contradiction daba diya jaye | contradiction record + index/claim links; status open, koi silent resolution nahi |
| Purana claim badal jaye | immutable create-only write; differing content → conflict exit 1, naya claim `supersedes` ke saath |
| Retrieval future claim de de | `valid_as_of <= as_of` filter; future-dated sources skip |
| Research note ko ground truth samajhna | note = `literature` grade max, status hypothesis |
| Number invent ho | statements source record ke exact numbers se bante hain (calibration, cost, counts); missing → claim nahi |
| Same claim do baar | deterministic `claim_id`; duplicate skip; rerun 0 written |
| Knowledge base khud decide kare | koi gate/authority nahi; `limits.advisory_only`; retrieval context only |

## Code

| File | Kaam |
|---|---|
| `knowledge_base.py` | `apex.knowledge.claim/v1` builder (`build_claim`), `grade_sources`, `clamp_status`, derived builders (`build_validation_claim`, `build_hypothesis_registry_claim`, `build_strategy_library_claim`, `build_calibration_claim`, `build_cost_claim`, `build_experiment_state_claim`), `build_literature_claims`, `build_feed_claims`, `detect_contradictions`, `build_entities`, `build_index`, `write_immutable`, `load_claims`, `retrieve`, `retrieve_store` |
| `../../_tools/run_knowledge_base.py` | source scan + feed → claims → contradictions → immutable write → entities + index; `--date`, `--out-dir`, `--claims`, `--query`, `--as-of`, `--grade`, `--status` |
| `../../tests/test_knowledge_base.py` | 45 tests (ids, grade rules, real capture, feed, contradictions, retrieval as-of, immutability, supersedes, entities, index, run tool) |
| `index.json`, `claims/`, `entities/`, `contradictions/` | aj ka real output |

## Evidence — 2026-12-29 run

```
$ python _tools/run_knowledge_base.py --date 2026-12-29
knowledge base | as_of 2026-12-29 | out E:\Desktop\autnoumuse trading\apex\09_learning_eval\09_knowledge_base
claims: +13 written | 0 duplicate(s) skipped
contradictions: +0 written | 0 duplicate(s) skipped
  total: 13 claim(s) | 13 entities | open contradictions: 0
  grades: literature=5 observed=8
  statuses: fact=8 hypothesis=5

$ python _tools/run_knowledge_base.py --date 2026-12-29   # second run
claims: +0 written | 13 duplicate(s) skipped
contradictions: +0 written | 0 duplicate(s) skipped
  total: 13 claim(s) | 13 entities | open contradictions: 0

$ python _tools/run_knowledge_base.py --date 2026-12-29 --query "validated" --as-of 2026-12-20
retrieve: 'validated' as_of 2026-12-20 | 1 match(es)
  clm-21de9a78f4e0b28a [observed/fact] as_of 2026-12-20 | As of 2026-12-20, 33 hypothesis validation records exist: 0 validated, 8 rejected, 10 thin, 15 unavailable.
    sources: 33 | contradictions: 0

$ python -m unittest tests.test_knowledge_base
Ran 45 tests — OK
```

13 claims:

| grade | status | claim |
|---|---|---|
| observed | fact | 33 validation records: 0 validated, 8 rejected, 10 thin, 15 unavailable (2026-12-20) |
| observed | fact | EURUSD Brier skill vs random walk: -0.0144 (1w), -0.0631 (1m), -0.1527 (3m) |
| observed | fact | XAUUSD Brier skill vs random walk: 0.0043 (1w), -0.0017 (1m), 0.0688 (3m) |
| observed | fact | EURUSD cost model: 2.0 bps round-trip ex-carry, min edge 2.5 bps |
| observed | fact | XAUUSD cost model: 1.1312 bps round-trip ex-carry, min edge 1.414 bps |
| observed | fact | strategy library empty: 0 strategy specs |
| observed | fact | hypothesis registry: 33 hypotheses (26 proposed, 0 validated, 2 rejected, 5 blocked) |
| observed | fact | experiment registry: 33 experiments + 2 episodes, 17 records without outcome |
| literature | hypothesis | 5 research-note claims (knowledge graph scope, evidence control, no silent self-modification, retrieval construct, research protocol standard) |

Note: `10_research_question_queue` (parallel thread) aaj `claim.get("grade")` read kar
raha hai — is schema mein key `evidence_grade` hai (is component ke contract ke mutabiq).

## Status

`implemented` — 4 schemas registered (`apex.knowledge.claim/v1`, `apex.knowledge.entity/v1`,
`apex.knowledge.index/v1`, `apex.knowledge.contradiction/v1`), code + run tool + 45 tests
+ real records: 13 claims (8 `observed` fact, 5 `literature` hypothesis, 0 `validated`),
13 entities, 0 open contradictions, index `indexed`. Order: 4/10 (layer order 01 → 03 → 02 → 09 → …).
