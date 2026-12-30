---
title: 09.06 — Retraining Queue aur Continual Learning Gate
component: retraining_queue
layer: 09
status: implemented
updated: 2026-12-30
---

# 09.06 — Retraining Queue aur Continual Learning Gate

## Kaam

Models / strategies ko naye data se update karne ka **controlled** process: drift alert,
decay report ya explicit research-question request se retraining request queue mein
aati hai; candidate version banta hai (training window + data hash + config + champion
reference); usay **shadow** mein champion ke saamne evaluate kiya jata hai; aur promote
sirf tab jab `shadow.ok and shadow.champion_delta > threshold` **aur** insaan approve
kare **aur** Layer 10 ka registry record maujood ho. Live model silently mutate nahi
hota; rollback pointer hamesha maujood. Aaj ka seedha jawab: **`queue_empty`** — 0
triggers, 0 candidates, 0 promotions.

## Research basis

| Baat | Kahan se |
|---|---|
| Continual learning aur controlled adaptation: approved datasets, drift alerts, retraining configs, validation results → candidate versions; failure: catastrophic forgetting, leakage, unreviewed deployment; control: shadow models, rollback, approval gates | `../../../notion_research/layer09.md` §4 |
| "Continual learning gate: koi model swap silently nahi — `shadow.champion_delta > threshold` **aur** human approve → tabhi promote" | `../../../docs/agno-layer-research.md` §Layer 09 |
| Model registry (version + hash + training window), independent validation | `../../../docs/agno-layer-research.md` §Layer 10 — "khud banana hoga" |
| Drift alerts + `action: review_retraining` | `../04_drift_detection/CONTEXT.md` |
| Decay reports + `handoff: {target: 06_retraining_queue}` | `../05_decay_monitor/CONTEXT.md` |
| Eval harness (09.02) + eval run record | `../02_evaluation_harness/CONTEXT.md` |
| Backtest replay (09.03) + `net_edge_bps` | `../03_backtest_replay/CONTEXT.md` |
| Strategy library (07.04) active specs = champion candidates | `../../07_strategy/04_strategy_library/CONTEXT.md` |
| Research question queue (09.10) explicit retraining request | `../10_research_question_queue/CONTEXT.md` |
| Human approval / HITL actor pattern (`NON_HUMAN_ACTORS`, `is_human_actor`) | `../../08_risk_execution/04_order_routing/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-30)

| Cheez | Halat | Queue mein |
|---|---|---|
| Drift alerts (09.04) | **Maujood** — `2026-12-30.jsonl`: EURUSD `watch` (`notify`), XAUUSD `alert` (`review_retraining`) | 1 trigger (XAUUSD `alert`); `watch`/`notify` trigger nahi |
| Decay reports (09.05) | **Maujood** — `2026-12-29.json`: `no_strategies`, monitors `[]` | 0 decay triggers |
| Research questions (09.10) | **Maujood** — 31 open questions, sab `validation_thin` / `validation_unavailable` / `blocked_hypothesis` / `calibration_gap` / `uncertainty` — koi explicit retraining request nahi | 0 research triggers |
| Model versions / model registry | **Nahi** — Layer 10 (planned); koi trained artifact nahi, koi `10_governance/model_registry/` record nahi | `champion_version: null` → promote `unavailable` |
| Strategy library (07.04) | **Khali** — 0 active specs, `library_state: empty` | koi strategy champion nahi |
| Replays (09.03) | **Maujood** — 2 completed hypothesis replays (`net_edge_bps` 114.901 XAUUSD, −3.4179 EURUSD), as_of 2026-12-20 | candidate metric possible (manual replay_id); champion metric nahi |
| Eval runs (09.02) | **Maujood** — `../02_evaluation_harness/evals/2026-12-29.json` (12 pass, 3 fail, 7 unavailable) | candidate eval evidence lookup; aaj koi candidate eval nahi |
| Training data / daily bars | **Maujood** — EURUSD 1500 bars (2022-03-02 → 2026-12-18), XAUUSD 1500 bars (2022-02-22 → 2026-12-18) | training window + data hash real bars se |
| Human approval mechanism | **Nahi** — koi approval record disk par nahi | approval ke bagair promote reject |
| Fills / trades / live track record | **Nahi** — 0 fills, 0 trades | shadow live comparison unavailable |

**2026-12-29** (drift alerts se pehle): 0 triggers → `queue_empty`, 0 candidates, 0
promotions. **2026-12-30**: XAUUSD drift `alert` → 1 trigger, 1 candidate
`rc-79607e0eafff81c8` (`kind: model`, XAUUSD) jo `blocked` hai — `champion_version:
null`, `shadow.ok: false`, `champion_delta: null`, reason `champion_unavailable`;
0 promotions. Koi number invent nahi hua.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Drift alerts (09.04) | `../04_drift_detection/alerts/<date>.jsonl` | trigger (`level` alert/drift ya `action: review_retraining`) |
| Decay reports (09.05) | `../05_decay_monitor/decay/<date>.json` (+ `monitors/<strategy_id>.json`) | trigger (`status: decaying`) |
| Research questions (09.10) | `../10_research_question_queue/questions/<question_id>.json` | trigger (explicit `source: drift/decay` ya `retraining_request: true` / `links.retraining`) |
| Eval runs (09.02) | `../02_evaluation_harness/evals/<date>.json` | eval run index (as_of slice) |
| Backtest replays (09.03) | `../03_backtest_replay/replays/<replay_id>.json` | candidate metric `net_edge_bps` |
| Strategy library (07.04) | `../../07_strategy/04_strategy_library/library/index.json` | champion reference (active specs) |
| Model registry (Layer 10) | `10_governance/model_registry/` | champion + deployment record — aaj absent |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` | training window rows + `data_hash` |
| Manual candidate feed | `--candidate <json>` | haan — manual trigger + candidate request |
| Human approval record | `approvals/<candidate_id>.json` + `--approval <json>` | approval gate (human actor required) |
| Existing candidates / promotions | `candidates/<candidate_id>.json`, `promotions/<promotion_id>.json` | idempotent resume + effective status |

## Does

- **Queue record** (`apex.retrain.queue/v1`): `queue_id`, `as_of`, `status`
  (`queue_empty` / `queued`), `triggers[]` (`{trigger_id, type: drift|decay|research|manual,
  source, source_ref, instrument, reason, priority, kind, as_of}`), `candidates[]`
  (summary: `candidate_id`, `kind`, `instrument`, `version`, `champion_version`,
  `status`, `shadow_ok`, `champion_delta`, `reason`), `counts` (`triggers`,
  `candidates`, `by_trigger_type`, `by_status`), `queue_hash`, `reason`, `spec`, `limits`.
- **Candidate** (`apex.retrain.candidate/v1`): `candidate_id`, `kind`
  (`strategy` / `model`), `version`, `instrument`, `horizon`, `strategy_id` /
  `hypothesis_id` / `model_id`, `champion_version` + `champion_ref` (ya `null`),
  `training_window` (`{start, end, data_hash, rows, source}` — end `<= as_of`),
  `config` + `config_digest`, `trigger`, `eval_result` (`{available, metric, value,
  basis, reason}`), `shadow` (`{ok, champion_delta, above_threshold, threshold, metric,
  metrics: {candidate, champion}, evidence, evaluated_at, reason}`), `gate`
  (`{passed, blocked_by, checks?, threshold}`), `status` (`proposed` /
  `shadow_evaluated` / `awaiting_approval` / `approved` / `rejected` / `blocked` /
  `abandoned`), `approval`, `rollback_ref`, `reason`, `created_as_of`, `limits`.
- **Shadow delta pehle:** candidate metric (09.03 replay `net_edge_bps` ya explicit
  `--candidate` `eval` block) aur champion metric (champion replay / library spec /
  model registry) ka same metric par delta: `champion_delta = candidate − champion`.
  Champion / metric / training data missing → `shadow.ok: false`, `champion_delta:
  null`, reason (`champion_unavailable`, `candidate_metric_unavailable`,
  `champion_metric_unavailable`, `metric_mismatch`, `champion_delta_below_threshold`).
  `shadow.ok` sirf jab delta `> threshold` (default `0.0`, strictly greater).
- **Human approval hard gate:** approval record `{candidate_id, approved_by,
  approved_at, decision: approve|reject, reason}`. `approved_by` must be a human actor
  (`llm`, `agent`, `auto`, `system`, `bot`, `strategy`, `capy`, `particle`, `model` ids
  reject); `approved_at <= as_of` (future refuse). Approval record `approvals/<candidate_id>.json`
  ya `--approval` feed se aata hai; candidate file kabhi rewrite nahi hoti.
- **Promotion** (`apex.retrain.promotion/v1`): `promotion_id`, `candidate_id`,
  `approved_by`, `approved_at`, `decision`, `reason`, `champion_before`, `champion_after`,
  `rollback` (pointer `{previous_version, ref}`), `gate` (`{passed, checks[], blocked_by[]}`),
  `status` (`promoted` / `unavailable` / `rejected` / `blocked`), `created_as_of`, `spec`,
  `limits`.
- **Gate rule (hard, fail-closed):** checks = `shadow_ok` →
  `champion_delta_above_threshold` → `champion_resolved` → `approval_human` →
  `approval_approved` → `approval_not_future` → `layer10_registry_present`. Ek bhi miss
  → `blocked` (ya approval reject → `rejected`; sirf registry missing → `unavailable`).
  Koi promotion record sirf approval record hone par evaluate hota hai.
- **No silent mutation:** champion in-place update nahi hota; promotion record
  `champion_before` / `champion_after` + rollback pointer rakhta hai. Effective queue
  candidate status promotion record se derive hota hai (`promoted` → `approved`,
  `rejected` → `rejected`, warna `blocked`).
- **Layer boundary:** model registry / deployment Layer 10 ka kaam hai — registry
  record na ho to gate-passing candidate bhi `promotion.status: unavailable`
  (`layer10_registry_unavailable`), promote nahi.
- **No gate authority:** yeh component sirf apne `queue/`, `candidates/`,
  `promotions/` likhta hai; strategy library, risk limits, mode gate ya live behaviour
  touch nahi karta. Koi LLM path mein nahi.
- **Dedupe / immutability:** `trigger_id`, `candidate_id`, `promotion_id` deterministic
  sha256 digests; same input → same id → duplicate skip; existing file ka different
  content → conflict, exit 1, kuch nahi likha jata.
- **Point-in-time:** drift alerts / decay reports / questions / replays / eval runs /
  candidates / promotions sab `as_of <= --date` par slice; training window end `<= as_of`
  warna candidate `blocked` (`training_window_look_ahead`).

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.retrain.queue/v1` | `queue_id`, `as_of`, `status`, `triggers`, `candidates`, `counts`, `queue_hash`, `reason`, `spec`, `limits` | `queue/<date>.json` |
| `apex.retrain.candidate/v1` | `candidate_id`, `kind`, `version`, `instrument`, `horizon`, `champion_version`, `champion_ref`, `training_window`, `config`, `eval_result`, `shadow`, `gate`, `status`, `approval`, `rollback_ref`, `trigger`, `reason`, `created_as_of`, `limits` | `candidates/<candidate_id>.json` |
| `apex.retrain.promotion/v1` | `promotion_id`, `candidate_id`, `approved_by`, `approved_at`, `decision`, `reason`, `champion_before`, `champion_after`, `rollback`, `gate`, `status`, `created_as_of`, `spec`, `limits` | `promotions/<promotion_id>.json` |

`NULLABLE_BY_SCHEMA`: candidate ka `instrument`, `horizon`, `champion_version`,
`champion_ref`, `approval`, `rollback_ref`, `trigger`, `reason`; promotion ka
`approved_by`, `approved_at`, `decision`, `reason`, `champion_before`,
`champion_after`, `rollback`.

**Writes:** `candidates/<candidate_id>.json`, `promotions/<promotion_id>.json` (create-only
immutable), `queue/<date>.json` (day report). Exit codes: 0 ok; 1 conflict/unreadable
source — nothing written; 2 unusable input (`--date`, `--threshold`, `--candidate`,
`--approval`) — nothing written.

## Logic design (step-by-step)

1. **Load state as-of** — drift alerts (`alerts/*.jsonl`), decay day reports
   (`monitors`/`signals`/single record), research questions, active library specs,
   Layer 10 registry (optional), completed replays (`replays/*.json`), eval runs —
   sab `as_of <= --date` par slice. Unreadable record → exit 1.
2. **Collect triggers** — drift: `level` in (`alert`, `drift`) ya `action ==
   review_retraining`; decay: `status == decaying`; research: explicit retraining
   request (`source` drift/decay ya `retraining_request: true` / `links.retraining`);
   manual: `--candidate` feed. Dedupe by `trigger_id`.
3. **Build candidate** — request → kind / instrument / horizon / binding; training
   window bars `<= end <= as_of` → rows + `data_hash`; config digest; deterministic
   `candidate_id`; champion resolve (strategy: active library spec; model: registry
   record) → `champion_version` + `champion_ref`; candidate metric resolve (replay by
   id / strategy / hypothesis, ya explicit `eval` block).
4. **Shadow eval** — same metric name required; delta = candidate − champion;
   `shadow.ok = delta > threshold`; missing champion / metric / data → `ok: false`,
   `champion_delta: null` + reason. Candidate status: missing training/champion/metric
   → `blocked`; delta <= threshold → `shadow_evaluated`; delta > threshold →
   `awaiting_approval`.
5. **Approval** — load `approvals/<candidate_id>.json` + `--approval`; validate human
   actor, decision `approve`/`reject`, `approved_at <= as_of`; invalid → exit 2/1, kuch
   nahi likha jata.
6. **Gate + promotion** — approval milne par checks fixed order (`shadow_ok`,
   `champion_delta_above_threshold`, `champion_resolved`, `approval_human`,
   `approval_approved`, `approval_not_future`, `layer10_registry_present`). Sab pass →
   `promoted` + rollback pointer; reject → `rejected`; sirf registry missing →
   `unavailable`; warna `blocked`. Promotion record immutable.
7. **Write** — candidates (create-only), promotions (create-only), day queue report.
   Effective candidate status promotion record se derive; triggers existing candidates
   ke embedded trigger se bhi include. Re-run same input → duplicate skip.

**Look-ahead kyun nahi:** har source apni date par slice; training window end `<= as_of`;
replays / eval runs / existing candidates / promotions `as_of <= --date`; koi wall
clock score ya id mein nahi (default date CLI se).

## Check

```
python _tools/run_retraining_queue.py --date 2026-12-29      # queue_empty
python _tools/run_retraining_queue.py --date 2026-12-30      # 1 drift trigger, candidate blocked
python _tools/run_retraining_queue.py --date 2026-12-30      # re-run: duplicate skipped
python -m unittest tests.test_retraining_queue
python -I _tools/links.py
python -I _tools/paths.py
```

- Approval ke bagair promote → reject (fail-closed); LLM/agent actor → refuse
- `champion_version` null → promote unavailable; delta ≤ threshold → promote nahi
- 2026-12-29: 0 triggers → `queue_empty`, 0 candidates, 0 promotions
- 2026-12-30: 1 trigger (XAUUSD drift alert) → 1 candidate `blocked`
  (`champion_unavailable`), 0 promotions
- links aur paths checks clean

## Failure modes

| Kya | Rok |
|---|---|
| Model silently swap ho jaye | Hard gate: shadow delta + human approval; in-place update nahi |
| Purana model wapas na aa sake | rollback pointer promotion record mein (`champion_before` + `rollback`) |
| Catastrophic forgetting / overfit candidate | shadow candidate vs champion same metric par; delta threshold strict; replay 09.03 look-ahead checks |
| Leakage / future training data | training window end `<= as_of`; sources `as_of <= --date`; future records ignore |
| LLM approve kar de | actor `human` zaroori; non-human actor validate + gate dono par reject |
| Missing registry par promote | Layer 10 record na ho → `unavailable`, promote nahi |
| Trigger invent ho jaye | sirf real alerts / decaying monitors / explicit request / manual feed; absent → `queue_empty` |
| Approval record badal kar candidate rewrite ho | candidate file immutable; promotion alag immutable record; effective status derive |
| Look-ahead replay / future approval | replay + approval + existing candidate dates `as_of <= --date` |

## Code

| File | Kaam |
|---|---|
| `retraining_queue.py` | `RetrainingSpec`, ids, `build_training_window`, `load_state`, `collect_triggers`, `build_trigger`, `manual_trigger_from_request`, `resolve_champion`, `resolve_champion_metric`, `resolve_candidate_metric`, `compute_shadow`, `build_candidate`, `validate_approval`, `evaluate_promotion`, `build_queue`, `load_candidates`, `load_promotions`, `load_approvals`, `check_conflicts`, `write_immutable`, `write_candidate`, `write_promotion`, `write_queue`, `is_human_actor` |
| `../../_tools/run_retraining_queue.py` | CLI: `--date`, `--candidate`, `--approval`, `--threshold`, `--out-dir`, `--no-write` |
| `../../tests/test_retraining_queue.py` | 58 tests (schemas, ids, human actor, training window, shadow, gate, triggers, queue, persistence, look-ahead, real capture, run tool) |
| `candidates/rc-79607e0eafff81c8.json` | real candidate from 2026-12-30 XAUUSD drift alert (`blocked`, champion null) |
| `queue/2026-12-29.json` | real day queue report → `queue_empty` |
| `queue/2026-12-30.json` | real day queue report → `queued` (1 trigger, 1 candidate `blocked`) |

## Evidence — 2026-12-29 and 2026-12-30 runs

```
$ python _tools/run_retraining_queue.py --date 2026-12-29
retraining queue | as_of 2026-12-29 | status queue_empty | triggers 0 | candidates 0
  candidate(s) written +0 | 0 duplicate(s) skipped | promotion(s) +0 | 0 duplicate(s) | queue .../queue/2026-12-29.json
  queue_empty: no retraining trigger as of 2026-12-29: 0 drift alerts, 0 decaying monitors, 0 research requests — nothing invented
  queue_id: rq-a49156f0d395cb08 | queue_hash: 8b4a9d7dbf1f80e3

$ python _tools/run_retraining_queue.py --date 2026-12-30
retraining queue | as_of 2026-12-30 | status queued | triggers 1 | candidates 1
  candidate(s) written +0 | 1 duplicate(s) skipped | promotion(s) +0 | 0 duplicate(s) | queue .../queue/2026-12-30.json
  by trigger type: drift=1
  by candidate status: blocked=1
  - rc-79607e0eafff81c8 | model XAUUSD | status blocked | champion null | delta None | shadow_ok False | reason champion_unavailable
  queue_id: rq-50e94f057ab8a7bb | queue_hash: a538177435c3c3be

$ python -m unittest tests.test_retraining_queue
Ran 58 tests — OK
```

Do baatein is output se seedha nikalti hain. **Pehli:** 2026-12-29 par koi darust
upstream trigger maujood nahi tha (drift alerts us din ke baad aaye), is liye queue
`queue_empty` hai — koi candidate ya promotion invent nahi hua. **Doosri:** 2026-12-30
par 09.04 ka XAUUSD `alert` (`action: review_retraining`) ek trigger deta hai aur ek
`model` candidate banta hai, magar champion (Layer 10 model registry / active strategy
spec) maujood nahi — is liye candidate `blocked` hai, `shadow.ok: false`,
`champion_delta: null`, aur 0 promotions. Jis din champion record + candidate/champion
metrics + human approval record aa jayenge, wahi pipeline `awaiting_approval` →
`promoted` ya `unavailable` (Layer 10 record ke bagair) tak jati hai.

## Status

`implemented` — 3 schemas registered (`apex.retrain.queue/v1`,
`apex.retrain.candidate/v1`, `apex.retrain.promotion/v1`), code + run tool + 58 tests +
real records: 2026-12-29 `queue_empty` (0 triggers, 0 candidates, 0 promotions),
2026-12-30 1 drift trigger → 1 blocked candidate (`champion_unavailable`), 0 promotions.
Order: 10/10 (last, sab upstream sources ka consumer).
