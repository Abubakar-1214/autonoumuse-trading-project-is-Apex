---
title: 09.02 — Evaluation Harness (EvalSuite)
component: evaluation_harness
layer: 09
status: implemented
updated: 2026-12-29
---

# 09.02 — Evaluation Harness (EvalSuite)

## Kaam

System ko **honestly** naapne ka framework: forecast calibration buckets, explanation
fidelity (rubric ke saath), tool-call reliability, latency/cost per decision — sab ek
**EvalSuite** mein. Deterministic evals authoritative hain (pure Python); LLM judge
(explanation fidelity) sirf **advisory** score deta hai, kabhi gate nahi. Har eval ka
verdict `pass` / `fail` / `unavailable` hai — jahan ground truth ya data nahi, wahan
score invent nahi hota.

Jawab jo yeh deta hai: "system ne jo kaha woh kitna sahi tha, aur us ka explanation
evidence se kitna milta hai?" Layer 09 ka koi gate authority nahi — yeh sirf naapta
aur record karta hai, live behaviour nahi badalta.

## Research basis

| Baat | Kahan se |
|---|---|
| Evals — AccuracyEval (forecast calibration buckets), AgentAsJudgeEval (explanation fidelity, rubric), ReliabilityEval (expected tool calls), PerformanceEval (latency/cost), EvalSuite (sab CI mein) | `../../../docs/agno-layer-research.md` §Layer 09 — "Evals — yahi aapka 'explanation vs skill' separation hai" |
| Explanation vs forward skill alag measure karna | `../../../docs/notion-research-map.md` §5 (Open Gaps #4) |
| Calibration forecast record (`horizons`, `state_labels`, skill vs random walk, coverage error) | `../../06_forecasting/09_calibration/CONTEXT.md` |
| Thresholds (`max_calibration_error 0.1`, `min_effective_n 30`, `min_skill_vs_random_walk -0.1`) | `../../06_forecasting/10_abstention/uncertainty/EURUSD/2026-12-20.json` (policy `abstention.v1`) |
| Validation verdicts (`validated` / `rejected` / `thin` / `unavailable` + `checks`) | `../../07_strategy/02_research_protocol/CONTEXT.md` |
| Decision brief (`decision`, `reason`, `gate`, `evidence`, `review`) | `../../agents/CONTEXT.md`; `../../agents/records/decision_brief/EURUSD/2026-12-20.json` |
| Decision gate invariants (`no_trade`, `intents: []`, `reasons[]`) | `../../07_strategy/10_decision_gate/CONTEXT.md` |
| Audit event line (`intent_seen`, `mode_change`, `reconciliation`) | `../../08_risk_execution/10_audit/CONTEXT.md` |
| Judge advisory-only, deterministic gate authoritative | `../../AGENTS.md` non-negotiable #9 |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Eval mein |
|---|---|---|
| Calibration forecast (06.09) | **Maujood** — EURUSD / XAUUSD `2026-12-20`, 1500 obs, skill vs random walk ≤ 0 (EURUSD −0.0144 / −0.0631 / −0.1527; XAUUSD +0.0043 / −0.0017 / +0.0688); `effective_n` 3m par 16.9 (< 30) | 12 accuracy cases: 5 pass (calibration error), 3 fail (skill), 4 unavailable (`insufficient_sample` on 3m) |
| Decision briefs (agents) | **Maujood** — EURUSD / XAUUSD `2026-12-20`, `decision: no_trade`, `gate.approved: false`, `review.counter_evidence` `source_field`s | explanation fidelity 2 pass (numbers grounded), gate consistency 2 pass |
| Decision gate (07.10) | **Maujood** — EURUSD / XAUUSD `2026-12-24`, `no_trade`, `intents: []`, 6/5 reasons | 2 reliability cases pass |
| Validation results (07.02) | **Maujood** — 33 records (0 validated, 8 rejected, 10 thin, 15 unavailable); verdict vs own `checks` 33/33 consistent | reliability corpus case pass score 1.0 |
| Audit ledger (08.10) | **Maujood** — 5 events, kisi `payload` mein `latency_ms` / `cost_usd` nahi | performance case `unavailable`, `latency_cost_unavailable` |
| Fills (08.05) / trades (08.06) | **Nahi** — 0 fills, 0 trades | outcome case `unavailable`, `no_fills` |
| Tool-call / run traces | **Nahi** — `agents/traces/` maujood nahi | traces case `unavailable`, `trace_unavailable` |
| Realized P&L / live track record | **Nahi** | outcome eval `unavailable` |

Aaj ka result: **22 cases — 12 pass, 3 fail, 7 unavailable, overall `fail`** (skill vs
random walk positive nahi; 3m par sample thin; outcome/perf/trace data nahi). Koi score
invent nahi hua.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Calibration forecasts (06.09) | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` | primary — accuracy evals (latest ≤ as_of) |
| Decision briefs (agents) | `../../agents/records/decision_brief/<instrument>/<date>.json` | explanation fidelity + gate consistency |
| Decision records (07.10) | `../../07_strategy/10_decision_gate/decision/<instrument>/<date>.json` | decision-gate consistency |
| Validation results (07.02) | `../../07_strategy/02_research_protocol/validation/<hypothesis_id>/<date>.json` | verdict-vs-checks consistency |
| Fills / trades (08.05, 08.06) | `../../08_risk_execution/05_fill_tracking/fills/<date>.jsonl`, `../../08_risk_execution/06_trade_lifecycle/trades/<trade_id>.json` | outcome eval (aaj khali) |
| Audit ledger (08.10) | `../../08_risk_execution/10_audit/audit/<yyyy-mm>.jsonl` | performance (latency/cost) eval |
| Agent traces | `../../agents/traces/<date>.jsonl` | reliability (expected tools) eval |
| Eval suite definition | `suites/apex_eval_v1.json` | idempotent resume (reused once written) |
| Eval feed | `--cases <json>`, `--judge <json>`, `--suite <json>` | haan — extra task-metric cases / advisory judge records |

## Does

- **Suite definition** (`apex.eval.suite/v1`): `suite_id`, `name`, `version`, `cases[]`,
  `spec`, `limits`. Har case: `case_id`, `eval_kind` (`accuracy` /
  `explanation_fidelity` / `reliability` / `performance`), `check`, `inputs`,
  `metric`, `threshold {op, value}`, `ground_truth_basis`, `advisory: false`,
  optional `rubric`. Cases deterministic `case_id` order mein sorted.
- **Accuracy evals:**
  - `calibration_metric` (06.09 `horizons.<h>.<metric>`): skill vs random walk
    (`op gt 0.0`, 6 cases) aur calibration error (`op lte 0.10` — 06.10 policy
    threshold, 6 cases). `effective_n < 30` (06.10 `min_effective_n`) →
    `unavailable`, reason `insufficient_sample` (score null, observed value alag).
    `calibration.available: false` → `outcomes_unavailable`; record nahi → `calibration_record_missing`.
  - `outcome_track_record`: closed trades with `closed_at ≤ as_of` aur numeric `pnl`;
    no fills → `no_fills`; fills magar koi closed trade nahi → `no_track_record`;
    `< min_closed_trades` (default 20) → `insufficient_history`; warna mean net pnl
    threshold `gt 0.0`.
- **Explanation fidelity eval** (`explanation_fidelity`): deterministic numbers-grounding
  (authoritative) — `review.explanation` aur har `counter_evidence[].statement` ke saare
  numbers (dates aur `1w/1m/3m` labels strip kar ke) brief ke `gate`/`evidence` numbers
  ya derived counts se match karte hain; har `source_field` evidence mein resolve hota
  hai aur us ki value statement mein cited hai; `decision` word explanation mein maujood
  hai. Score = grounded checks share, threshold `gte 1.0`. Judge block (agar diya ho)
  sirf `result.judge` mein `advisory: true` ke saath — status/score/overall nahi badalta.
- **Reliability evals:**
  - `reliability_brief`: `gate` block maujood, `decision == gate.decision ==
    review.gate_decision`, `approved` ↔ `decision`, `review.blockers` == breach
    `scope.rule` list, `no_trade_reason` match, `no_trade` par `intent.intents == []`.
  - `reliability_decision_gate`: 07.10 invariants — `decision` valid, `no_trade` =>
    `intents == []` aur `reasons` non-empty with codes, horizons actions valid, no
    `propose` when `no_trade`.
  - `reliability_validation`: har validation record ka `verdict` us ke `checks` se
    consistent (`validated` => sab checks true; `thin` => `sample: false`; `rejected` =>
    `sample: true` + koi check false; `unavailable` => `available: false`).
  - `reliability_traces`: trace JSONL `expected_tools` vs `tools_called` recall; trace
    file nahi → `trace_unavailable`; `expected_tools` ground truth nahi →
    `expected_tools_ground_truth_missing`.
- **Performance eval** (`performance_latency_cost`): audit ledger events (`ts` date ≤
  as_of) jin ke `payload` mein `latency_ms` / `cost_usd` ho; median latency threshold
  `lte 5000ms`; koi field nahi → `unavailable`, `latency_cost_unavailable`.
- **Generic task-metric eval** (`check: metric`): `input` record par dotted `metric`,
  optional `min_n_path` / `min_n`; missing input/metric → `unavailable`.
- **Eval run** (`apex.eval.run/v1`): `run_id` (`eval-<sha256(suite_id|version|as_of)[:16]>`),
  `suite_id`, `suite_version`, `suite_digest`, `as_of`, `results[]` sorted by
  `case_id`, `counts {pass, fail, unavailable}`, `overall`, `judge_mode:
  advisory_only`, `limits`. Har result: `{case_id, eval_kind, status, score, threshold,
  passed, advisory, reason, ...}`; `unavailable` par `score`/`passed` **null**.
- **Overall:** koi `fail` → `fail`; warna koi `unavailable` → `incomplete`; sab pass →
  `pass`; zero cases → `incomplete`. Case exception → us case par `unavailable`
  (`case_error`, error detail) aur overall `incomplete` — silent skip nahi.
- **Judge** (`apex.eval.judge/v1`): `case_id`, `model_id`, `rubric_version`, `scores`,
  `advisory`. `advisory: true` lazmi — `false` ya missing record refuse (`ValueError`,
  run tool exit 2, kuch likha nahi). Judge record `evals/<date>/judge/<case_id>.json`
  mein likha jata hai; result par `judge.advisory: true` attach hota hai; counts/overall
  same rehte hain.
- **Point-in-time:** dated inputs `stem <= as_of` se chunte hain; audit events `ts[:10]
  <= as_of`; trades `closed_at[:10] <= as_of`; wall clock nahi (sirf default `--date`).
- **Run tool** `_tools/run_eval.py`: `--date`, `--suite`, `--cases`, `--judge`,
  `--out-dir`, `--no-write`. Exit 0 run likha; 1 suite invalid; 2 input unusable —
  kuch likha nahi.

## Spec — record schemas (registered in `_shared/records.py`)

| Schema | Required keys | Likha jata hai |
|---|---|---|
| `apex.eval.suite/v1` | `suite_id`, `name`, `version`, `cases`, `spec`, `limits`, `schema` | `suites/apex_eval_v1.json` |
| `apex.eval.run/v1` | `run_id`, `suite_id`, `suite_version`, `suite_digest`, `as_of`, `results`, `counts`, `overall`, `judge_mode`, `limits`, `schema` | `evals/2026-12-29.json` |
| `apex.eval.judge/v1` | `case_id`, `model_id`, `rubric_version`, `scores`, `advisory`, `schema` | `evals/<date>/judge/<case_id>.json` |

**Writes:** `suites/apex_eval_v1.json`, `evals/<date>.json`,
`evals/<date>/judge/<case_id>.json`.

## Logic design (step-by-step)

1. **Suite load.** `--suite` diya → us file se; warna `suites/apex_eval_v1.json` agar
   maujood ho → us se; warna `build_suite()` (22 canonical cases). `--cases` extra cases
   merge karta hai (ya poori suite replace). Suite fail-closed validate hoti hai
   (unique `case_id`, known `eval_kind`/`check`, threshold shape) → invalid par exit 1.
2. **Per case (deterministic `case_id` order).** Input record latest dated ≤ `as_of`
   load → missing/`available: false` → `unavailable` + reason → metric pure function se
   → threshold compare → `pass` / `fail`. Sample minimum se kam → `unavailable`
   (`insufficient_sample`) score ke baghair. Koi exception → `unavailable` (`case_error`).
3. **Explanation fidelity.** Deterministic grounding checks pehle (numbers, source_field,
   decision word); share threshold se compare. Judge feed ho to normalize (advisory
   true lazmi) → result par attach, status par koi asar nahi.
4. **Aggregate.** `counts` pass/fail/unavailable; `overall`: fail > unavailable >
   pass. `counts` ka sum = results length.
5. **Write.** Suite (naya ho to), run record validate + stamp → `evals/<date>.json`;
   judge records → `evals/<date>/judge/<case_id>.json`. `--no-write` sirf print karta hai.
6. **Report / exit codes.** 0 ok (overall `fail` bhi ek honest result hai, exit 0); 1
   suite invalid; 2 input unusable — kuch nahi likha.

**Look-ahead kyun nahi:** har dated input `stem <= as_of` se; audit events aur trades ki
dates bhi `as_of` se bounded; outcome eval sirf closed trades `closed_at ≤ as_of`. Run id
aur scores pure functions hain — same inputs, same record (rerun byte-identical).

## Check

```
python _tools/run_eval.py --date 2026-12-29
python -m unittest tests.test_evaluation_harness
```

- Outcome/fills data na ho → `unavailable` (`no_fills`), koi score/guess nahi
- Judge advisory hai — judge `advisory: false` refuse; judge fail se overall fail nahi
- Same input → same run (stable case order, stable run_id, byte-identical file)
- Thin sample (`effective_n < 30`) → `unavailable` (`insufficient_sample`)
- Look-ahead: `--date 2026-12-19` par saare 22 cases `unavailable`, overall `incomplete`
- Aaj: 22 cases — 12 pass, 3 fail, 7 unavailable, overall `fail`

## Failure modes

| Kya | Rok |
|---|---|
| Judge ko gate bana dena | `advisory: true` lazmi; judge record sirf `result.judge` mein; counts/overall deterministic cases se |
| Metric shopping / cherry-pick | suite definition versioned + `suite_digest` run record mein; saare cases report hote hain |
| Chhote n par pass | `min_effective_n` (30) check → `unavailable` `insufficient_sample`; score null |
| Missing data ko pass samajhna | `unavailable` alag status hai; overall `incomplete` (fail nahi) |
| Eval khud badal jaye chupke se | suite file ek baar likhti hai; existing file canonical se differ ho to warning, overwrite nahi |
| Look-ahead / future record use | dated lookups `stem <= as_of`; trades `closed_at ≤ as_of`; audit `ts ≤ as_of` |
| Case silently skip | har exception `unavailable` + `case_error` banti hai, overall `incomplete` |
| Eval Layer 09 se koi gate badal de | koi write Layer 07/08 state par nahi; harness sirf record likhta hai |

## Code

| File | Kaam |
|---|---|
| `evaluation_harness.py` | `EvalSpec`, `build_suite`, `validate_suite`, `run_suite`, evaluators (`eval_calibration_metric`, `eval_explanation_fidelity`, `eval_reliability_brief`, `eval_reliability_decision_gate`, `eval_reliability_validation`, `eval_reliability_traces`, `eval_performance_latency_cost`, `eval_outcome_track_record`, `eval_metric`), `normalize_judge`, `aggregate`, writers |
| `../../_tools/run_eval.py` | CLI runner: suite load/build, `--cases`, `--judge`, `--no-write`, writes suite + run + judge |
| `../../tests/test_evaluation_harness.py` | 32 tests (schemas, real captures, deterministic rerun, look-ahead, judge advisory, synthetic missing/tamper, run tool) |
| `suites/apex_eval_v1.json` | pehli real suite definition (22 cases) |
| `evals/2026-12-29.json` | pehla real eval run |

## Evidence — 2026-12-29 run

```
$ python _tools/run_eval.py --date 2026-12-29
eval suite: apex_eval_v1 v1 | as_of 2026-12-29 | cases 22
overall: fail | pass 12 fail 3 unavailable 7 | judge advisory_only
  [fail] accuracy_calibration_skill_EURUSD_1w score -0.0144
  [fail] accuracy_calibration_skill_EURUSD_1m score -0.0631
  [unavailable] accuracy_calibration_skill_EURUSD_3m | insufficient_sample
  [pass] accuracy_calibration_skill_XAUUSD_1w score 0.0043
  [fail] accuracy_calibration_skill_XAUUSD_1m score -0.0017
  [unavailable] accuracy_calibration_skill_XAUUSD_3m | insufficient_sample
  [pass] accuracy_calibration_error_<pair>_{1w,1m} score 0.037..0.046
  [unavailable] accuracy_calibration_error_<pair>_3m | insufficient_sample
  [pass] explanation_fidelity_EURUSD / XAUUSD score 1.0
  [pass] reliability_gate_consistency_EURUSD / XAUUSD score 1.0
  [pass] reliability_decision_gate_EURUSD / XAUUSD score 1.0
  [pass] reliability_validation_verdicts score 1.0 (33 records: 15 unavailable, 10 thin, 8 rejected)
  [unavailable] performance_latency_cost | latency_cost_unavailable
  [unavailable] outcome_track_record | no_fills
  [unavailable] reliability_tool_traces | trace_unavailable

$ python -m unittest tests.test_evaluation_harness
Ran 32 tests — OK
```

## Status

`implemented` — `apex.eval.suite/v1` + `apex.eval.run/v1` + `apex.eval.judge/v1`
registered, code + run tool + 32 tests + real suite (22 cases) + real run
(`evals/2026-12-29.json`: 12 pass, 3 fail, 7 unavailable, overall `fail`; judge advisory
only). Order: 3/10.
