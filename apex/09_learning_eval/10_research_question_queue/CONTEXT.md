---
title: 09.10 — Research Question Queue aur Active Learning
component: research_question_queue
layer: 09
status: implemented
updated: 2026-12-29
---

# 09.10 — Research Question Queue aur Active Learning

## Kaam

Khauli research questions ka **prioritized queue**: agla kaunsa sawal / hypothesis test
karna chahiye, kaunsa data sab se zyada uncertainty kam karega, aur kaunsa sawal ruk
gaya hai aur kyun (`blocked`). Question record nimnlikhit sources se banta hai: thin /
unavailable validation verdicts, hone wale tests, drift/decay signals, mistakes,
knowledge gaps, uncertainty records. Priority deterministic value-of-information style
formula se (LLM se nahi). Yeh component sirf **question** aur **proposal** deta hai —
koi strategy khud nahi likhta, 07.01 hypothesis pre-registration alag hai.

Jawab jo yeh deta hai: "hum aage kya test karein — aur pehle kya?"

## Research basis

| Baat | Kahan se |
|---|---|
| Active learning / data value: kaunsa new data, label ya expert review sabse zyada uncertainty kam karega; outputs prioritized data/label requests; control: value-of-information tests + selection-bias monitoring | `../../../notion_research/layer09.md` §5 |
| Research reproducibility: experiment registry se pata chale kya try hua, kya dohrana hai | `../../../notion_research/layer09.md` §10 |
| Hypothesis registry — pre-registered questions + rejected history | `../../07_strategy/01_hypothesis_registry/CONTEXT.md` |
| Validation verdicts: `thin` (sample chhota), `unavailable` (data nahi), `rejected` | `../../07_strategy/02_research_protocol/CONTEXT.md` |
| Abstention / uncertainty records | `../../06_forecasting/10_abstention/CONTEXT.md` |
| Drift alerts (09.04) | `../04_drift_detection/CONTEXT.md` |
| Decay reports (09.05) | `../05_decay_monitor/CONTEXT.md` |
| Mistake ledger (09.08) | `../08_cost_mistake_ledger/CONTEXT.md` |
| Knowledge base gaps (09.09) | `../09_knowledge_base/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-29)

| Cheez | Halat | Queue mein |
|---|---|---|
| Validation records (07.02) | **Maujood** — 33: 10 `thin`, 15 `unavailable`, 8 `rejected`, 0 `validated` | 10 `validation_thin` questions + 10 `validation_unavailable` questions; 5 unavailable skipped (hypothesis blocked) |
| Hypothesis registry (07.01) | **Maujood** — 26 proposed, 5 blocked, 2 rejected | `blocked_hypothesis` questions = 5 (missing input named) |
| Calibration (06.09) | **Maujood** — skill vs random walk: EURUSD −0.0144 / −0.0631 / −0.1527, XAUUSD −0.0017 (1w +0.0043, 3m +0.0688 positive) | `calibration_gap` questions = 4 (only skill ≤ 0 cells) |
| Abstention / uncertainty (06.10) | **Maujood** — EURUSD / XAUUSD `2026-12-20`, `no_trade`, 3 failed rules each | `uncertainty` questions = 2 |
| Drift alerts (09.04) | **Nahi** | 0 questions |
| Decay reports (09.05) | **Maujood** — `../05_decay_monitor/decay/2026-12-29.json`, `status: no_strategies`, `signals: []`, 0 monitors | 0 questions (only `signals[]` from a decaying report ask; `no_strategies` / `stable` / `insufficient_history` / `no_history` / `unavailable` reports are non-actionable and ignored) |
| Mistakes (09.08) | **Nahi** — 0 entries | 0 questions |
| Knowledge gaps (09.09) | **Maujood** — 13 claims on disk: 8 `observed` / `fact`, 5 `literature` / `hypothesis`, 0 `ungraded` | 0 questions (only ungraded `evidence_grade` claims ask) |
| Experiment registry (09.01) | **Maujood** — 33 validation experiments, created 2026-12-20 | novelty = 0 + duplicate penalty 0.1 on the 25 validation-derived questions |
| Rejected / validated verdicts | 8 rejected, 0 validated | **answer**, not a question: thin/unavailable questions auto-resolve when a later verdict is `rejected`/`validated` (today: 0) |

Aaj ka jawab: **31 open questions, 0 answered, queue `queued`**. Top of queue:
EURUSD 3m calibration gap (0.97), EURUSD + XAUUSD `no_trade` uncertainty (0.97),
EURUSD 1m calibration gap (0.8224). Every question carries its upstream evidence ref.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Validation results (07.02) | `../../07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` | primary — thin / unavailable |
| Hypothesis registry (07.01) | `../../07_strategy/01_hypothesis_registry/registry/index.json` | blocked hypotheses (per-record files) |
| Calibration (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` | skill gap |
| Abstention / uncertainty (06.10) | `../../06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` | uncertainty |
| Drift alerts (09.04) | `../04_drift_detection/alerts/<date>.jsonl` | trigger |
| Decay reports (09.05) | `../05_decay_monitor/decay/<date>.json` | trigger |
| Mistake ledger (09.08) | `../08_cost_mistake_ledger/mistakes/<yyyy-mm>.jsonl` | loss driver |
| Knowledge base (09.09) | `../09_knowledge_base/claims/<claim_id>.json` | knowledge gaps |
| Experiment registry (09.01) | `../01_experiment_registry/experiments/<experiment_id>.json` | duplicate avoid |
| Question feed | `--questions <json>` | haan — manual questions |
| Existing questions | `questions/<question_id>.json` | idempotent resume |

## Does

- **Question record** (`apex.research.question/v1`): `question_id` (deterministic
  digest of source + source_ref + instrument + horizon + normalized question),
  `question`, `source` (`validation_thin` / `validation_unavailable` /
  `blocked_hypothesis` / `calibration_gap` / `uncertainty` / `drift` / `decay` /
  `mistake` / `knowledge_gap` / `manual`), `source_ref`, `instrument`, `horizon`,
  `priority` (`{score, components, weights, duplicate_penalty, recent_experiment}`),
  `data_required[]`, `expected_value` (advisory, null unless manual feed),
  `status`, `answered_by`, `links`, `reason`, `created_as_of`, `limits`, `schema`.
- **Priority:** pure formula, fixed weights in `QueueSpec`:
  `score = 0.40*evidence_gap + 0.25*data_ready + 0.15*cost_ease + 0.20*novelty − duplicate_penalty (0.10 if a
  matching experiment exists within 30 days of the queue date)`; rounded 4 dp. `evidence_gap` is source-shaped:
  thin = `(min_effective_n − effective_n) / min_effective_n`, unavailable/blocked = 1.0,
  calibration = `min(1, −skill / 0.1)`, uncertainty = `min(1, failed_rules / 3)`,
  drift by severity (high 1.0 / medium 0.7 / low 0.4), decay/mistake 0.8, knowledge gap 0.6, manual 0.5.
  `data_ready` = share of `data_required` items available; `cost_ease` fixed per source
  (knowledge gap 0.9 … blocked 0.1); `novelty` = 0 when the hypothesis already has a
  09.01 experiment, else 1. LLM se score nahi.
- **Dedupe:** same source + same source_ref + same normalized question → same id;
  an already-known hypothesis (09.01 experiment) gets novelty 0 + recent-tested penalty;
  an unavailable validation record whose hypothesis is `blocked` is skipped — the
  `blocked_hypothesis` question already asks for the missing inputs.
- **Queue day report** (`apex.research.queue/v1`): `as_of`, `status` (`queued` /
  `empty`), `total`, `open_count`, `by_source`, `by_status`, `top[]` (ranked open,
  max N), `queue_hash` (digest of as_of + open_count + top ids/scores), `spec`, `limits`.
- **Answer flow:** a separate immutable resolution record
  (`questions/resolutions/<question_id>.json`, `apex.research.resolution/v1`,
  `kind` `answered` | `dropped`, `resolved_as_of`, `ref`, `reason`). `answered`
  requires `ref`. Auto-reconcile: a later validation verdict `rejected`/`validated`
  answers validation questions; hypothesis leaving `blocked` answers blocked
  questions; calibration skill turning positive answers calibration questions;
  abstention decision leaving `no_trade` answers uncertainty questions. Manual,
  drift, decay, mistake, knowledge-gap questions are never auto-answered.
- **Selection-bias control:** dropped / answered questions remain on record with
  their reason; the day report lists `by_status` counts.
- **No auto-action:** question create hota hai; hypothesis pre-register karna 07.01 ka
  kaam hai, aur woh manual/agent workflow se hota hai.

## Spec — record schemas

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.research.question/v1` | `question_id`, `question`, `source`, `source_ref`, `instrument`, `horizon`, `priority`, `data_required`, `status`, `answered_by`, `links`, `created_as_of` | `questions/<question_id>.json` |
| `apex.research.queue/v1` | `as_of`, `open_count`, `by_source`, `top`, `queue_hash`, `status` | `queue/<date>.json` |
| `apex.research.resolution/v1` | `question_id`, `kind`, `resolved_as_of`, `ref`, `reason` | `questions/resolutions/<question_id>.json` |

Nullable: `instrument`, `horizon`, `answered_by` (question); `ref` (resolution).
**Writes:** `questions/<question_id>.json`, `questions/resolutions/<question_id>.json`,
`queue/<date>.json`. Exit codes: 0 ok; 1 conflict/unreadable source — nothing written;
2 unusable `--questions` feed — nothing written.

## Logic design (step-by-step)

1. **Load state as-of** — validation latest per hypothesis ≤ `--date`; hypothesis
   records with `created_as_of <= --date`; calibration latest per pair (per horizon cell
   with `calibration.available`); abstention latest per pair; experiment index rows ≤
   `--date` (latest per hypothesis); optional drift/decay/mistakes/claims filtered by date —
   a decay day report contributes only its `signals[]` (decaying monitors); `no_strategies`,
   `stable`, `insufficient_history`, `no_history`, `unavailable` reports are skipped.
2. **Build questions** — per source, deterministic template + numeric values from the
   record; `data_required` from missing hypothesis inputs or the source gap; `links`
   carry the evidence refs (`hypothesis_id`, `validation`, `hypothesis`, `experiment`,
   `calibration`, `abstention`). Unavailable validation of a blocked hypothesis is skipped.
3. **Priority** — compute `evidence_gap`, `data_ready`, `cost_ease`, `novelty`; subtract
   `duplicate_penalty` when the matching experiment is within 30 days; score = weighted sum.
4. **Manual feed** — `--questions` JSON/JSONL → validated `manual` questions (non-empty
   text, `evidence_gap` in [0,1]); invalid item → exit 2, nothing written.
5. **Dedupe / conflicts** — unique by `question_id`; existing files compared canonical;
   differing collision → exit 1, nothing written.
6. **Answer reconciliation** — build resolutions for questions whose source now answers
   them (as-of bounded); existing resolutions conflict → exit 1.
7. **Immutable write** — questions and resolutions via create-only `open(..., "x")`
   (identical → duplicate skip); queue day report written to `queue/<date>.json`.
8. **Queue build** — visible questions `created_as_of <= as_of`, visible resolutions
   `resolved_as_of <= as_of`; open = `open`/`queued`/`testing`; rank by
   `(-score, question_id)`, top N; hash; status `queued` or `empty`.

**Look-ahead kyun nahi:** every source is filtered to its date ≤ `--date`; queue rows
and resolutions are filtered by `created_as_of` / `resolved_as_of` ≤ as_of; no wall
clock is read for scores or ids. Ask 2026-12-19 → `queue_empty` (sources dated
2026-12-20+ invisible).

## Check

```
python _tools/run_research_queue.py --date 2026-12-29
python _tools/run_research_queue.py --date 2026-12-29      # second run: 31 duplicate skipped
python _tools/run_research_queue.py --date 2026-12-19      # queue_empty
python -m unittest tests.test_research_question_queue
python -I _tools/links.py
python -I _tools/paths.py
```

- Same source dobara → same question id (0 written, 31 duplicate skipped)
- Priority deterministic — same input same score/rank; queue_hash stable
- `unavailable` validation → data-gap question with `data_required`, `data_ready` 0
- Aaj: 31 questions (10 thin, 10 unavailable, 5 blocked, 4 calibration gap, 2 uncertainty),
  0 answered, `queue_empty` on 2026-12-19

## Failure modes

| Kya | Rok |
|---|---|
| Easy-to-label sawal high-value ban jaye | data availability + cost_ease weight; selection-bias monitoring; fixed source cost_ease |
| Duplicate questions | deterministic id + 09.01 experiment novelty/penalty; blocked-unavailable skip |
| Question chupke se answer mark ho jaye | `answered` resolution needs `ref`; question file immutable |
| LLM priority se queue hijack | deterministic score formula; no LLM in the path |
| Dropped questions gum | `dropped` resolution + reason record rehta hai; `by_status` count |
| Priority score data se overfit | weights fixed in `QueueSpec`; components recorded on the question |
| Look-ahead from a later verdict/calibration | sources and queue rows filtered to `<= as_of` |
| Non-actionable decay report counts as a question | a decay day report contributes only `signals[]`; `no_strategies` / `stable` / `insufficient_history` / `no_history` / `unavailable` ignored (0 signals → 0 questions) |
| Queue khud hypothesis pre-register kar de | no writes to 07.01/07.02/08; only questions/ + queue/ |

## Code

| File | Kaam |
|---|---|
| `research_question_queue.py` | `QueueSpec`, `build_question`, per-source builders (`build_thin_question`, `build_unavailable_question`, `build_blocked_question`, `build_calibration_question`, `build_uncertainty_question`, `build_drift_question`, `build_decay_question`, `build_mistake_question`, `build_knowledge_gap_question`, `build_manual_question`), `load_state`, `questions_from_state`, `build_resolution`, `answer_for_question`, `reconcile_answers`, `effective_status`, `build_queue`, `load_questions`, `load_resolutions`, `write_question`, `write_resolution`, `write_queue` |
| `../../_tools/run_research_queue.py` | CLI: `--date`, `--out-dir`, `--questions` feed, `--top`, `--no-write` |
| `../../tests/test_research_question_queue.py` | 69 tests (schemas, deterministic ids/priority, real captures, optional sources incl. non-actionable decay reports, resolutions, queue build, immutability, run tool, look-ahead, on-disk records) |
| `questions/` | 31 real question records (10 thin, 10 unavailable, 5 blocked, 4 calibration gap, 2 uncertainty) |
| `queue/2026-12-29.json` | pehla real day queue report (`queued`, 31 open) |

## Evidence — 2026-12-29 run

```
$ python _tools/run_research_queue.py --date 2026-12-29
research question queue | as_of 2026-12-29 | status queued | open 31 | total 31
  question(s) written +31 | 0 duplicate(s) skipped | resolutions +0 | queue .../queue/2026-12-29.json
  by source: blocked_hypothesis=5 calibration_gap=4 uncertainty=2 validation_thin=10 validation_unavailable=10
  by status: open=31
  skipped: 5 unavailable validation record(s) — hypothesis blocked (covered by blocked_hypothesis)
   1. [0.9700] calibration_gap | EURUSD 3m — forecast skill vs random walk is -0.1527 (brier) at effective_n 16.9 ...
   2. [0.9700] uncertainty | EURUSD — EURUSD stays at 'no_trade': which binding uncertainty component ...
   3. [0.9700] uncertainty | XAUUSD — XAUUSD stays at 'no_trade': which binding uncertainty component ...
   4. [0.8224] calibration_gap | EURUSD 1m — forecast skill vs random walk is -0.0631 (brier) at effective_n 56.6 ...
   5. [0.6276] calibration_gap | EURUSD 1w — forecast skill vs random walk is -0.0144 (brier) at effective_n 244 ...
   6. [0.6270] validation_thin | EURUSD 3m — eurusd_3m_trend_continuation_two_sided: effective_n 0.7 < 10 minimum ...
  ...
  queue_hash: fd38aa52442d4481

$ python _tools/run_research_queue.py --date 2026-12-29      # second run
  question(s) written +0 | 31 duplicate(s) skipped | resolutions +0

$ python _tools/run_research_queue.py --date 2026-12-19
research question queue | as_of 2026-12-19 | status empty | open 0 | total 0
  queue_empty: koi upstream source question nahi deta — koi question invent nahi hua

$ python -m unittest tests.test_research_question_queue
Ran 69 tests — OK
```

Do baatein is output se seedha nikalti hain.

**Pehli: aaj ka sab se bara sawal calibration hai, koi naya hypothesis nahi.** Top 5
mein 2 `no_trade` uncertainty questions aur 3 calibration-gap questions (EURUSD 1m/3m
negative skill, 1w halka negative) hain. 25 validation-derived questions usse neeche
hain kyunki woh 09.01 experiment registry mein 2026-12-20 par test ho chuke hain
(novelty 0 + 0.1 duplicate penalty) — queue dobara wahi test karne ki bajaye agla sab se
zyada information dene wala sawal upar rakhti hai.

**Doosri: 0 answered, 0 dropped.** Koi resolution record nahi — koi validation aaj
`validated`/`rejected` nahi hui, na calibration skill positive hua. 31 questions sab
`open`; jis din verdict badlega, resolution record banta hai aur question `answered`
ho jata hai bina file overwrite kiye.

## Status

`implemented` — 3 schemas registered (`apex.research.question/v1`,
`apex.research.queue/v1`, `apex.research.resolution/v1`), code + run tool + 69 tests +
real records: 31 questions (10 `validation_thin`, 10 `validation_unavailable`,
5 `blocked_hypothesis`, 4 `calibration_gap`, 2 `uncertainty`), 0 answered, 0 dropped,
day queue `queue/2026-12-29.json` (`status: queued`, `open_count: 31`,
`queue_hash: fd38aa52442d4481`), 2026-12-19 → `queue_empty`. Order: 5/10 (layer
implementation order 01 → 03 → 02 → 09 → 10 → …).
