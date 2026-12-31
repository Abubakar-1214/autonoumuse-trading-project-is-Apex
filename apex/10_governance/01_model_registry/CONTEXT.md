---
title: 10.01 — Model & Strategy Registry aur Lineage
component: model_registry
layer: 10
status: implemented
updated: 2026-12-30
---

# 10.01 — Model & Strategy Registry aur Lineage

## Kaam

Har model, strategy aur config version ka **approved catalogue**: purpose, owner, version,
artifact hash, training window (data hash + rows), evaluation evidence, deployment status,
dependencies aur lineage. Ek deployment allowlist tay karti hai: kaunsa version production
mein chal sakta hai. 09.06 ka promotion gate isi registry record ke bagair `unavailable`
rehta hai (`layer10_registry_present`).

Jawab jo yeh deta hai: "konsa version approve hua, kis data aur eval par, kaun approve
karta hai, aur kya woh production mein allowed hai?" Aaj ka seedha jawab:
**`registry_empty`** — 0 entries, 0 allowlisted versions, koi champion nahi.

## Research basis

| Baat | Kahan se |
|---|---|
| Model Registry and Model-Lineage Intelligence: har model ka purpose, owner, version, training data, evaluation, deployment status, dependencies record karo; outputs approved model catalogue + lineage; failure: unknown model version production mein; control: signed artifacts + deployment allowlist; measure: inventory coverage + version traceability | `../../../notion_research/layer10.md` §1 |
| "Khud banana hoga: model registry (version + hash + training window), immutable decision audit record, kill switch, incident runbook" | `../../../docs/agno-layer-research.md` §Layer 10 |
| Continual learning gate: promote sirf shadow delta + human approval + Layer 10 registry record par | `../../09_learning_eval/06_retraining_queue/CONTEXT.md` |
| Strategy library — validated spec, version, `spec_digest`, archive on version bump | `../../07_strategy/04_strategy_library/CONTEXT.md` |
| Experiment record — data snapshot hash, code version digest, reproduce command | `../../09_learning_eval/01_experiment_registry/CONTEXT.md` |
| Eval run — EvalSuite verdict (accuracy, calibration, reliability, performance) | `../../09_learning_eval/02_evaluation_harness/CONTEXT.md` |
| Human approval / HITL actor pattern (`NON_HUMAN_ACTORS`, `is_human_actor`) | `../../08_risk_execution/04_order_routing/CONTEXT.md` |
| Record envelope — har record apna schema batata hai | `../../_shared/contracts/record-envelope.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Registry mein |
|---|---|---|
| Trained models / artifacts | **Nahi** — koi weight file, koi model artifact nahi | 0 model entries |
| Retraining candidates (09.06) | **Maujood** — 1 candidate `rc-79607e0eafff81c8` (`kind: model`, XAUUSD), `status: blocked`, `reason: champion_unavailable`, gate `blocked_by: [champion_unavailable, candidate_metric_unavailable]` | candidate ref only — entry nahi banta (blocked, koi champion nahi) |
| Promotions (09.06) | **Nahi** — `promotions/` folder hi nahi, 0 promotion records | 0 deployed versions |
| Strategy library (07.04) | **Khali** — 0 specs, `library_state: empty` | 0 strategy entries |
| Experiment records (09.01) | **Maujood** — 33 validation experiments + 2 episodes; data snapshot hash (`data_hash`) aur code digest maujood | lineage / evidence refs (aaj entry nahi) |
| Eval runs (09.02) | **Maujood** — `../../09_learning_eval/02_evaluation_harness/evals/2026-12-29.json` (12 pass, 3 fail, 7 unavailable) | eval evidence ref (aaj entry nahi) |
| Human approvals | **Nahi** — koi approval record disk par nahi | koi `approved` entry nahi |
| Config / prompt versions | **Nahi** — koi versioned config record nahi | 0 config entries |
| Audit ledger (08.10) | **Maujood** — 5 events | deployment/activation events ka source (aaj koi nahi) |

Aaj ka expected jawab: registry `registry_empty` — index mein `entries: []`,
`counts: {models: 0, strategies: 0, configs: 0}`, `champions: {}`, `allowlist: []`,
`reason: registry_empty`, aur `traceability` (`version_hash_coverage: null`) number invent
nahi karta.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Retraining candidates (09.06) | `../../09_learning_eval/06_retraining_queue/candidates/<candidate_id>.json` | candidate ref + training window |
| Promotions (09.06) | `../../09_learning_eval/06_retraining_queue/promotions/<promotion_id>.json` | deployed version ka source |
| Retraining queue (09.06) | `../../09_learning_eval/06_retraining_queue/queue/<date>.json` | context |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json`, `../../07_strategy/04_strategy_library/library/<strategy_id>.json` | strategy versions |
| Experiment records (09.01) | `../../09_learning_eval/01_experiment_registry/experiments/<experiment_id>.json` | lineage + data hash |
| Eval runs (09.02) | `../../09_learning_eval/02_evaluation_harness/evals/<date>.json` | eval evidence refs |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/2026-12.jsonl` | deployment trail |
| Registry feed | `--registry <json>` | haan — manual entry (approved version ke liye) |
| Existing registry entries | `registry/entries/<entry_id>.json` | idempotent resume |

## Does

- **Registry entry** (`apex.registry.entry/v1`): `entry_id` (deterministic digest —
  kind + name + version + artifact hash), `kind` (`model` / `strategy` / `config` /
  `prompt`), `name`, `version`, `owner`, `purpose`, `artifact` (`{path, hash, size,
  signed}`), `training_window` (`{start, end, data_hash, rows}` ya `null`), `lineage`
  (`{parent_version, derived_from, candidate_id, promotion_id, experiment_refs[],
  eval_refs[]}`), `deployment` (`{status, allowlisted, activated_at, rollback_ref}` —
  status `candidate` / `shadow` / `approved` / `active` / `retired` / `rolled_back`),
  `risk_rating`, `dependencies[]`, `approval` (`{approved_by, approved_at, decision}`),
  `created_as_of`, `status`, `reason`, `schema`.
- **Registry index** (`apex.registry.index/v1`): `as_of`, `status` (`registry_empty` /
  `available`), `counts` (`{models, strategies, configs, allowlisted}`), `champions`
  (per instrument / strategy — active version ya `null`), `allowlist[]` (version refs),
  `traceability` (`{total, with_hash, with_training_window, with_eval_ref,
  version_hash_coverage}`), `entries[]`, `reason`, `spec`, `limits`, `schema`.
- **Allowlist rule (fail-closed):** entry allowlisted sirf jab `deployment.status` in
  (`approved`, `active`) **aur** artifact hash maujood **aur** `training_window`/eval ref
  maujood (jahan lagu) **aur** `approval.approved_by` human actor **aur**
  `approval.approved_at <= as_of` **aur** promotion record maujood ho (model/strategy).
  Ek bhi missing → `allowlisted: false`, `reason` named. Default deny: allowlist mein na
  ho to deploy nahi.
- **Champion lookup:** `resolve_champion(instrument, strategy_id)` — active allowlisted
  version; aaj `null`. 09.06 isi ko `champion_version` ke liye reference karta hai.
- **New version = naya record:** existing entry file kabhi update nahi hoti; version bump
  naya `entry_id` + `lineage.parent_version`; rollback pointer purane version par.
- **Emit, don't recompute:** training window / data hash / eval numbers upstream records
  se copy hote hain, digest ke saath.
- **As-of discipline:** entries aur source records `as_of <= --date` par slice; future
  dated ignore.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.registry.entry/v1` | `entry_id`, `kind`, `name`, `version`, `owner`, `purpose`, `artifact`, `training_window`, `lineage`, `deployment`, `risk_rating`, `dependencies`, `approval`, `instrument`, `strategy_id`, `created_as_of`, `status`, `reason`, `schema` | `registry/entries/<entry_id>.json` |
| `apex.registry.index/v1` | `as_of`, `status`, `counts`, `champions`, `allowlist`, `traceability`, `entries`, `reason`, `spec`, `limits`, `schema` | `registry/index.json` |

Nullable: `training_window`, `approval`, `lineage.parent_version`, `lineage.candidate_id`,
`lineage.promotion_id`, `deployment.activated_at`, `deployment.rollback_ref`, `reason`
(entry), `risk_rating`, `instrument`, `strategy_id`, `traceability.version_hash_coverage`.

**Writes:** `registry/entries/<entry_id>.json` (create-only immutable), `registry/index.json`
(day report).

### Spec — entry build, allowlist, index

- **Feed input** (`--registry` JSON array / single object / JSONL): `kind` (`model` /
  `strategy` / `config` / `prompt`), `name`, `version`, `owner`, `purpose`, `created_as_of`,
  optional `artifact` (path string or `{path, hash, signed}`), `training_window`
  (`{start, end, data_hash, rows}`), `lineage` (`parent_version`, `derived_from`,
  `candidate_id`, `promotion_id`, `experiment_refs[]`, `eval_refs[]`), `deployment`
  (`{status, activated_at, rollback_ref}`), `risk_rating`, `dependencies[]`, `approval`
  (`{approved_by, approved_at, decision}`), `instrument`, `strategy_id`.
- **Entry id:** `reg-<sha256(kind|name|version|artifact_hash)[:16]>`. Artifact hash is
  computed from the file bytes; a missing file leaves hash `null` and entry `blocked`
  (`artifact_missing`). A feed-declared hash that differs from the file blocks the entry
  (`artifact_hash_mismatch`). A training window ending after as-of blocks it
  (`training_window_future`). If `training_window` is absent and `candidate_id` resolves to
  a loaded 09.06 candidate, that candidate's training window is copied.
- **Allowlist check (fixed order, fail-closed):** `deployment_approved` (status in
  `approved`, `active`) → `artifact_hash_present` → `training_window_present`
  (model/strategy; `end <= as_of`, data hash present) → `eval_ref_present` (model/strategy)
  → `approval_human` (`NON_HUMAN_ACTORS` rejected) → `approval_approved` (`decision ==
  approve`) → `approval_not_future` (`approved_at <= as_of`) →
  `promotion_record_present` (model/strategy; promotion id loaded from 09.06 as-of slice).
  First failure is the entry's `reason`. Entry `status`: `blocked` (hard integrity block),
  `allowlisted` (all gates pass) or `registered` (stored, not allowlisted).
- **Champions:** per instrument / strategy — among entries with `created_as_of <= as_of`,
  `deployment.status == active` and allowlisted; latest `activated_at` (tie-break
  `entry_id`) wins; none → absent. `resolve_rollback` resolves `deployment.rollback_ref`
  by entry id or `name@version`.
- **Index:** `status` `registry_empty` (0 visible entries, `reason: registry_empty`) or
  `available`; `counts` `{models, strategies, configs, allowlisted}`; `allowlist[]`;
  `traceability` `{total, with_hash, with_training_window, with_eval_ref,
  version_hash_coverage}` (coverage `null` when total is 0); `champions`; `entries[]` rows.
- **Exit codes:** 0 ok; 1 conflicting or unreadable source/entry — nothing written;
  2 unusable input (`--date`, `--registry` feed) — nothing written.
- **Idempotent:** same feed again → duplicate skipped, existing entry bytes untouched.

## Logic design (step-by-step)

1. **Load state as-of** — candidates / promotions (09.06), strategy library (07.04),
   experiments (09.01), evals (09.02), audit ledger, existing entries — sab `as_of <=
   --date` par slice. Unreadable source → exit 1, kuch likha nahi.
2. **Resolve entries** — duplicate `entry_id` skip (same content) / conflict → exit 1.
   `--registry` feed items: kind whitelist, `name`/`version`/`owner` lazy cheez; artifact
   path ka hash compute (missing → hash `null`, entry `blocked`).
3. **Allowlist check** — fixed order: `artifact_hash_present` → `training_window_present`
   (model/strategy) → `eval_ref_present` → `approval_human` → `approval_approved` →
   `approval_not_future` → `promotion_record_present` (kind model/strategy). Koi miss →
   `allowlisted: false` + reason.
4. **Champions** — instrument/strategy ke liye active allowlisted versions; koi nahi →
   `null`. Rollback ref se purana active version link.
5. **Index** — counts, traceability coverage, allowlist, entries rows; `registry_empty`
   jab 0 entries.
6. **Write** — entries create-only (immutable), index day report.
7. **Exit codes** — 0 ok; 1 conflicting/unreadable record — kuch likha nahi; 2 unusable
   input (`--registry` feed) — kuch likha nahi.

**Look-ahead kyun nahi:** sources `as_of <= --date`; approval `approved_at <= as_of`;
training window `end <= as_of`; koi wall clock id ya score mein nahi.

## Check

```
python _tools/run_model_registry.py --date 2026-12-30     # registry_empty
python -m unittest tests.test_model_registry             # implementation ke baad
python -I _tools/links.py
python -I _tools/paths.py
```

- 2026-12-30: `registry_empty` — 0 entries, 0 allowlist, `champions: {}`, counts all 0,
  `version_hash_coverage: null` (sources read: 3 candidates, 0 promotions, 0 strategy
  specs, 33 experiments, 2 eval runs, 5 audit events)
- Allowlist bina hash / eval / human approval ke `false`
- 09.06 ka candidate record registry entry nahi banta jab tak approved na ho
- Same input dobara → duplicate skip
- links aur paths checks clean
- `python -m unittest tests.test_model_registry` → 37 tests OK

## Failure modes

| Kya | Rok |
|---|---|
| Unknown model version production mein | Default-deny allowlist; entry sirf approval + hash + eval + promotion par allowlisted |
| Artifact badal jaye magar version wahi rahe | Artifact hash entry mein immutable; hash mismatch → entry `blocked` |
| Purana record overwrite ho | Create-only write; differing content → conflict, exit 1 |
| Registry khud promote ya deploy kare | Registry sirf entries/index likhta hai; promotion 09.06 ka, deploy/mode gate 08.09 ka |
| LLM ya agent approval bana ke entry allowlist ho | `approval.approved_by` human actor zaroori (`NON_HUMAN_ACTORS` reject) |
| Training window future ka data le | `training_window.end <= as_of`; warna entry blocked |
| Number upstream se different | Data hash / eval numbers upstream se copy, recompute nahi |
| Khali registry ko "available" dikhana | Status `registry_empty`, counts 0, reason named |

## Status

`implemented` — code (`model_registry.py`), run tool (`_tools/run_model_registry.py`),
test file (`tests/test_model_registry.py`, 37 tests OK), `apex.registry.entry/v1` +
`apex.registry.index/v1` registered in `_shared/records.py`, real run 2026-12-30 wrote
`registry/index.json` with `status: registry_empty` (0 entries, 0 allowlisted, champions
`{}`, coverage `null`). Order: 1/10.

Note: 09.06's promotion gate still looks for the legacy path 10_governance/model_registry/index.json
(not this component's registry/index.json); the gate path is owned by 09.06 and its
real-capture test pins that file's absence on 2026-12-29 — reported for the owner.
