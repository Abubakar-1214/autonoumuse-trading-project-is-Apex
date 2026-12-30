---
title: 09.01 — Experiment Registry aur Research Memory
component: experiment_registry
layer: 09
status: implemented
updated: 2026-12-29
---

# 09.01 — Experiment Registry aur Research Memory

## Kaam

Har research experiment aur har decision ka **immutable record**: kya try kiya, kis data
snapshot par, kis code/config/seed se, kya nikla — taake result dobara reproduce ho sake.
Do cheezein alag alag rakhi jati hain: **pre-trade / pre-experiment snapshot** (jo us waqt
pata tha) aur **post-trade review** (outcome ke baad ka sabaq). Outcome dekh kar purana
rationale rewrite nahi ho sakta; correction naya record hai.

Jawab jo yeh deta hai: "yeh experiment/decision pehle hua tha ya nahi, kis data aur code
par, aur kya us ka result aaj bhi reproduce hota hai?"

## Research basis

| Baat | Kahan se |
|---|---|
| Experience / episodic memory: decision ka context, evidence, forecast, action, outcome aur baad ka lesson; rationale rewrite na ho — immutable pre-trade snapshot + alag post-trade review | `../../../notion_research/layer09.md` §1 |
| Research reproducibility / experiment registry: dataset, code, prompts, model weights, params, seeds, results ka exact version record; immutable experiment IDs | `../../../notion_research/layer09.md` §10 |
| Decision Log / Session Context (Agno learning stores) — kaunsa decision, kis reasoning se, kya hua | `../../../docs/agno-layer-research.md` §Layer 09 |
| Hypothesis pre-registration; rejected bhi yaad rehti hai | `../../07_strategy/01_hypothesis_registry/CONTEXT.md` |
| Walk-forward + multiple-testing validation record ka shape | `../../07_strategy/02_research_protocol/CONTEXT.md` |
| Decision record (`apex.decision.intent/v1`) aur audit event line | `../../07_strategy/10_decision_gate/CONTEXT.md`; `../../08_risk_execution/10_audit/CONTEXT.md` |
| Record envelope — har record apna schema batata hai | `../../_shared/contracts/record-envelope.md` |

## Research — jo data sach mein maujood hai (2026-12-29)

| Cheez | Halat | Registry mein |
|---|---|---|
| Hypothesis registry (07.01) | **Maujood** — 33 hypotheses (26 proposed, 2 rejected, 5 blocked, 0 validated) | 33 hypothesis references |
| Validation records (07.02) | **Maujood** — 33 records (0 validated, 8 rejected, 10 thin, 15 unavailable) | pehle experiment records ke link (same input, deterministic id) |
| Strategy library (07.04) | **Khali** — 0 specs | 0 strategy experiments |
| Decision records (07.10) | **Maujood** — EURUSD / XAUUSD 2026-12-24: `no_trade`, `intents: []` | 2 episodes (pre-trade snapshot, koi outcome nahi) |
| Fills (08.05) / trades (08.06) | **Nahi** — 0 fills, 0 trades | outcome fields `null` (outcome `unavailable`, wall clock se invent nahi) |
| Daily bars | **Maujood** — 1500 + 1500 bars | data hash: bars file ka sha256 |
| Live track record | **Nahi** | koi closed-trade episode nahi |
| Code/config version | **Nahi** — koi git repo nahi | `code_version` = module files ka sha256 digest (best effort) |

Aaj ka expected jawab: registry khali nahi — 33 validation experiment records (ya jo
milte hain) aur 2 decision episodes (pre-trade only). Outcome na ho to `outcome: null`,
guess nahi.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Hypothesis registry (07.01) | `../../07_strategy/01_hypothesis_registry/registry/index.json` + `registry/<hypothesis_id>.json` | experiment source |
| Validation results (07.02) | `../../07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` | experiment source |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | reference |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/<instrument>/<date>.json` | cost context |
| Decision records (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | episode source |
| Fills (08.05) | `../../08_risk_execution/05_fill_tracking/fills/<date>.jsonl` | outcome (optional) |
| Trade records (08.06) | `../../08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` | outcome (optional) |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | decision trail |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` | data hash |
| Existing records | `experiments/<experiment_id>.json`, `episodes/<episode_id>.json` | idempotent resume |
| explicit experiment feed | `--experiments <json>` | haan — naye experiments |

## Does

- **Experiment record** (`apex.experiment.record/v1`): `experiment_id` (deterministic
  digest — hypothesis/instrument/horizon + data_hash + config digest), `hypothesis_id`,
  `instrument`, `horizon`, `kind` (`validation` / `backtest` / `eval` / `manual`),
  `created_as_of`, `data_snapshot` (`{path, hash, rows, first, last}`),
  `code_version` (`{modules[], digest}`), `config`, `seed`, `params_digest`,
  `result_summary` (verdict + metrics only — copies upstream record ke numbers),
  `source_record` (path + digest), `reproduce` (command), `artifacts[]`,
  `status` (`recorded` / `no_experiments` / `unavailable`), `reason`.
- **Episode record** (`apex.memory.episode/v1`): `episode_id`, `decision_id` /
  `instrument` / `as_of`, `pre_snapshot` (immutable — decision, forecast, evidence,
  rationale, risk verdict jaisa us waqt record tha), `pre_snapshot_digest`,
  `outcome` (`null` jab fill/trade na ho, warna P&L/slippage/trade link),
  `post_review` (alag record — sabaq, `reviewed_at`, `reviewer`, kabhi pre_snapshot ko
  mutate nahi karta), `status` (`open` / `closed` / `reviewed`).
- **Immutable rule:** existing record file kabhi update nahi hoti; correction naya
  record + `supersedes` link.
- **Idempotency:** same input → same `experiment_id` / `episode_id`; duplicate skip.
- **Result copy, not recompute:** registry 07.02 / 06.09 ke numbers dobara compute nahi
  karta — wahi record karta hai jo upstream ne likha, digest ke saath.
- **As-of discipline:** record ka `created_as_of` source record se; future-dated sources
  `--date` se ignore.
- **Index:** `experiments/index.json` — counts by kind/status/instrument, latest, missing
  outcome count.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.experiment.record/v1` | `experiment_id`, `kind`, `created_as_of`, `data_snapshot`, `code_version`, `config`, `config_digest`, `result_summary`, `status`, `schema` | `experiments/<experiment_id>.json` |
| `apex.memory.episode/v1` | `episode_id`, `decision_id`, `instrument`, `as_of`, `pre_snapshot`, `pre_snapshot_digest`, `outcome` (nullable), `post_review` (nullable), `status`, `schema` | `episodes/<episode_id>.json` |
| `apex.memory.outcome/v1` | `outcome_id`, `episode_id`, `pre_snapshot_digest`, `observed_at`, `outcome`, `source_record` (nullable), `schema` | `episodes/<episode_id>.outcome.json` |
| `apex.memory.post_review/v1` | `review_id`, `episode_id`, `pre_snapshot_digest`, `reviewed_at`, `reviewer`, `post_review`, `schema` | `episodes/<episode_id>.review.json` |
| `apex.experiment.index/v1` | `as_of`, `status`, `counts`, `experiments`, `episodes`, `schema` | `experiments/index.json` |

**Writes:** `experiments/<experiment_id>.json`, `experiments/index.json`,
`episodes/<episode_id>.json`, aur (jab ho) `episodes/<episode_id>.outcome.json`,
`episodes/<episode_id>.review.json`.

### Experiment record — key map

| Key | Kya |
|---|---|
| `experiment_id` | `exp-<sha256(hypothesis_id\|instrument\|horizon\|data_hash\|config_digest)[:16]>`; `supersedes` ho to key mein shamil |
| `kind` | `validation` / `backtest` / `eval` / `manual` |
| `hypothesis_id`, `hypothesis_ref` | hypothesis ref (`id`, registry `path`, `digest`, `claim_digest`) |
| `variant` | `rule:direction` (e.g. `carry_premium:down`) |
| `instrument`, `horizon`, `created_as_of` | source record se (koi wall clock nahi) |
| `data_snapshot` | `{path, hash, rows, first, last, available, reason}` — `hash` = bars file ka sha256 |
| `code_version` | `{modules[], digest, available, reason}` — module files ke sha256 (best effort; no git) |
| `config`, `config_digest` | variant config (`rule`, `direction`, `family`, `claim_digest`, protocol `spec`) + sha256 |
| `seed` | `null` (protocol deterministic; RNG nahi) |
| `result_summary` | upstream copy: `verdict`, `available`, `reason`, `metrics`, `checks`, `multiple_testing` |
| `outcome` | compact label — `{verdict, available, validated, reason}` |
| `evaluation_record` | upstream validation record `{path, schema, digest, date}` |
| `evidence[]` | links `{role, path, digest}` — validation / hypothesis / data / cost |
| `artifacts[]`, `reproduce` | reproduce command (e.g. `python _tools/run_validation.py --date 2026-12-20`) |
| `status` | `recorded` (measured verdict) / `unavailable` (data/data unavailable) / `no_experiments` (khali index) |
| `reason`, `supersedes` | upstream reason; correction link |

### Episode record — key map

`episode_id = ep-<sha256(decision_id|pre_snapshot_digest)[:16]>`,
`decision_id = dec-<sha256(instrument|as_of)[:16]>`; `pre_snapshot` = 07.10 decision ka
poora record (schema keys ke bagair) — us waqt jo pata tha; `pre_snapshot_digest` =
sha256(canonical_json(pre_snapshot)); `outcome` = linked fill/trade (warna `null`);
`post_review` = `null` (alag record); `status` = `open` / `closed` / `reviewed`
(attachments se derive hota hai, file kabhi badalti nahi).

## Logic design (step-by-step)

1. **Scan** — validation record per hypothesis (latest ≤ `--date`), hypothesis registry
   record, cost model record, all decision records ≤ `--date`, bars fixtures,
   fills/trades (outcome link ke liye), existing records.
2. **Hash** — bars file ka sha256 + rows/first/last; code modules ke sha256 + digest;
   config ka sha256 (`config_digest`); source record ka canonical-JSON digest.
3. **Build experiment** — validation record → `experiment_id`; result summary aur
   outcome upstream se copy; `status` = `recorded` agar `available`, warna `unavailable`;
   evidence links (validation, hypothesis, data, cost).
4. **Build episode** — decision record → `pre_snapshot` + `pre_snapshot_digest`;
   `find_outcome` sirf un fills/trades ko link karta hai jo decision/intent ref
   (`decision_id` / `intent_ref` / `intent_id`) rakhte hain — warna `outcome: null`
   (date se guess nahi).
5. **Feed** — `--experiments <json|jsonl>` items → `build_feed_experiment` (kind whitelist,
   `created_as_of` lazmi, snapshot instrument se ya diya hua).
6. **Pre-flight conflicts** — existing id ka content (code_version stamp ke bagair)
   mukhtalif → exit 1, kuch likha nahi; same content → duplicate skip.
7. **Immutable write** — `open(..., "x")` create-only; existing path par kabhi overwrite nahi.
8. **Index** — `experiments/index.json`: `counts` (by_kind / by_status / by_instrument /
   by_horizon / by_verdict / episodes_by_status / episodes_by_instrument /
   episodes_by_decision), `missing_outcome`, `latest`, experiment/episode rows.
9. **Report/exit codes** — 0 ok; 1 registry/source broken (conflict, unreadable record);
   2 unusable input (bad `--experiments` feed) — kuch likha nahi.

**Look-ahead kyun nahi:** pre_snapshot sirf us waqt ke decision record se banta hai;
outcome alag record hai; `created_as_of` source se aata hai; future-dated sources `--date`
se ignore; koi wall clock nahi. Result numbers recompute nahi hote — upstream digest ke
saath copy hote hain.

## Check

```
python _tools/run_experiment_registry.py --date 2026-12-29
python _tools/run_experiment_registry.py --date 2026-12-29      # second run: 0 written
python -m unittest tests.test_experiment_registry
python -I _tools/links.py
python -I _tools/paths.py
```

- Same input dobara → 0 written, 35 duplicate skipped
- Pre-snapshot digest unchanged after outcome/review attaches
- `data_snapshot.hash` bars file ke sha256 se match
- Aaj: 33 validation experiment records + 2 episodes (`no_trade`), outcome null

## Failure modes

| Kya | Rok |
|---|---|
| Outcome ke baad rationale badal jaye | pre_snapshot immutable + digest; outcome/review alag record, digest mismatch → `RegistryError` |
| Same experiment do baar count ho | deterministic `experiment_id` / `episode_id`; duplicate skip |
| Purani record silently overwrite ho | create-only write; differing content → conflict, exit 1, kuch nahi likha |
| Data/code version gum | data hash + code digest record mein; missing → `null` + reason |
| Number upstream se mukhtalif | result copy upstream record se, recompute nahi |
| Future data leak | `created_as_of` source se; future-dated ignore |
| Fill ko date se episode se jod dena | sirf explicit decision/intent ref match; warna outcome null |
| Registry khud decision le | sirf records likhta hai; koi gate/promotion nahi |

## Code

| File | Kaam |
|---|---|
| `experiment_registry.py` | `RegistrySpec`, `bars_snapshot`, `code_version`, `make_experiment_id`, `build_validation_experiment`, `build_feed_experiment`, `build_episode`, `build_outcome`, `build_review`, `write_immutable`, `record_experiment`, `record_episode`, `attach_outcome`, `attach_review`, `load_experiments`, `load_episodes`, `resolve_episode`, `build_index`, `write_index`, `find_outcome` |
| `../../_tools/run_experiment_registry.py` | source scan → experiments + episodes → immutable write → index; `--date`, `--out-dir`, `--experiments` feed |
| `../../tests/test_experiment_registry.py` | 53 tests (schemas, ids, snapshots, real validation/episode capture, immutability, conflicts, outcome/review attach, feed, index, run tool) |
| `experiments/index.json` | 33 experiments + 2 episodes ka index (aj ka real output) |

## Evidence — 2026-12-29 run

```
$ python _tools/run_experiment_registry.py --date 2026-12-29
experiment registry: +33 experiment(s) written | 0 duplicate(s) skipped | +2 episode(s) written | 0 duplicate(s) skipped
  on disk: 33 experiment(s), 2 episode(s)
  kinds: validation=33
  verdicts: rejected=8 thin=10 unavailable=15
  statuses: recorded=18 unavailable=15
  episodes: open=2 | by decision: no_trade=2
  missing outcome: experiments 15 | episodes 2 | total 17

$ python _tools/run_experiment_registry.py --date 2026-12-29   # second run
experiment registry: +0 experiment(s) written | 33 duplicate(s) skipped | +0 episode(s) written | 2 duplicate(s) skipped

$ python -m unittest tests.test_experiment_registry
Ran 53 tests — OK
```

## Status

`implemented` — 5 schemas registered (`apex.experiment.record/v1`,
`apex.memory.episode/v1`, `apex.memory.outcome/v1`, `apex.memory.post_review/v1`,
`apex.experiment.index/v1`), code + run tool + 53 tests + real registry: 33 validation
experiment records (0 validated, 8 rejected, 10 thin, 15 unavailable) aur 2 `no_trade`
decision episodes (outcome null, open). Order: 1/10.
