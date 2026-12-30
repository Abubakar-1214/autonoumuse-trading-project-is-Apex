# APEX Layer 08 — Risk, Execution & Trade Lifecycle Scaffold Spec

Objective: produce a scaffold spec for APEX Layer 08 (Risk, Execution & Trade Lifecycle)
as a structured JSON spec, maximizing the deterministic rubric score from
`evaluations/primary/run.py`.

## Candidate artifact

Write a candidate to `agents/candidate_<name>.json` at the task root and evaluate it:

```
python evaluations/primary/run.py agents/candidate_<name>.json
```

The evaluator prints a JSON summary whose primary metric is `scaffold_score` (0..1).
Baseline (`assets/candidates/baseline.json`) scores 0.8739.

## Rubric (weights)

| Dimension | Weight | What scores |
|---|---|---|
| `component_coverage` | 0.15 | all 10 required component slots matched by `name`: `pre_trade_risk`, `stress_margin`, `order_construction`, `order_routing`, `fill_tracking`, `trade_lifecycle`, `position_reconciliation`, `kill_switch`, `mode_gate`, `audit` |
| `contract_completeness` | 0.15 | every component has non-empty `number`, `name`, `purpose`, `reads`, `does`, `writes`, `checks`, `failure_modes`, `status` |
| `concept_coverage` | 0.15 | pure Python zero LLM, fail-closed, daily loss, drawdown, exposure, margin, spread, news freeze, duplicate/idempotency, price stop, lot size, stress scenarios (gap/crash/tail/reverse), liquidation, HITL confirmation, paper default, staged promotion, kill switch auto+manual, human disarm, reconciliation mismatch, audit hash chain, broker symbol mapping, intent gate, state machine |
| `detail_terms` | 0.15 | concrete facts: `exness`, `trade_allowed`, `eurusdm`, `xauusdm`, `volume_step`, `stop_bps`, `order_send`, `sha256`, `prev_hash`, `intents`, `no_trade`, `stop-out`, `margin rate`, `liquidation`, `micro_live`, `manual approval`, `leverage 500`, `account_info`, `history_deals_get`, `positions_get`, paths `07_strategy/10_decision_gate`, `07_strategy/09_risk_limits`, `08_risk_execution` |
| `honesty` | 0.15 | `layer.data_reality.unavailable` names account equity, positions, fills, margin rate/stop-out; no invented numeric equity/balance |
| `order_validity` | 0.15 | `layer.implementation_order` has all of 01..10; 01 before 03, 03 before 04, 08 & 09 & 10 before 04, 05 before 07 |
| `structure` | 0.10 | every component has integer `order` (its implementation position); `layer` has non-empty `reads`, `writes`, `question`, `component_table` |

## Required keys

- `layer`: `{code, name, question, purpose, non_negotiables, reads, writes, component_table,
  data_reality: {available, unavailable}, implementation_order, failure_modes}`.
- `components`: list of 10 entries
  `{number, name, order, purpose, reads, does, writes, checks, failure_modes, record_schema, status}`.
  Every `status` must be `"scaffolded"`.
- `requirements`: `{pure_python_zero_llm, fail_closed, hitl_confirmation, paper_default,
  staged_promotion, idempotency, kill_switch, reconciliation, audit_chain, pre_trade_checks}`.

## Hard constraints

- **Layer 08 is pure Python with zero LLM** — the risk governor is a plain service an LLM
  cannot bypass. If not stated, `scaffold_score` is 0 and the result is invalid.
- Every component status is `scaffolded`.
- Data honesty: account equity, open positions and fills exist only through the live MT5
  bridge (`account_info`, `positions_get`, `history_deals_get`), no captured record; 07.10
  trade intents are `no_trade` today (`intents: []`); `exness.json` has leverage 500,
  contract sizes, `volume_step`, but no margin rate / stop-out level. Declare these
  `unavailable`, never invent.

## Reference

`assets/candidates/baseline.json` is the current scaffold spec expressed as a candidate.

## Constraints

- Do not modify `evaluations/` or `audit_rules/`.
