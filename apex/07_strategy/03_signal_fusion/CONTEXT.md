---
title: 07.03 — Signal Fusion aur Redundancy Filter
component: signal_fusion
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.03 — Signal Fusion aur Redundancy Filter

## Kaam

Validated signals ko ek horizon-tagged composite view mein combine karna — **bina ek hi
bet ko do dafa gine**. Do signals jo aapas mein correlated hain woh ek signal hain;
disagreement record mein dikhna chahiye, chhupana nahi.

## Reads

| Input | Path |
|---|---|
| Validation results | `../02_research_protocol/validation/<hypothesis_id>/<date>.json` |
| Cross-asset dependency | `../../04_rates/07_cross_asset/dependency/<pair>/<date>.json` |
| Spillover / contagion | `../../05_positioning/09_contagion_spillover/spillover/<date>.json` |
| Horizon states / regime | `../../06_forecasting/01_multi_timeframe/state/<pair>/<date>.json`, `../../06_forecasting/02_market_regime/regime/<pair>/<date>.json` |

## Does

- Sirf `verdict: validated` signals fusion mein aate hain; `rejected`/`thin` nahi
- Redundancy filter: pairwise correlation threshold (daily returns / signal series) se clusters banao — har cluster ka ek hi effective vote, weight cluster-level
- Composite: horizon (1w/1m/3m) × instrument ke liye direction, score, contributing signals, `effective_signals` count
- Weights: OOS evidence (validation) se, capped — koi signal weight > cap nahi; weights sum 1
- Disagreement: opposite direction wale validated signals ka share — `conflict` flag; conflict zyada ho to composite `flat`
- Koi validated signal nahi → `available: false` (ya `flat`), guess nahi
- Horizons alag — koi merged overall score nahi

## Writes

| Output | Path |
|---|---|
| Fused view | `fusion/<instrument>/<date>.json` |

## Check

- `effective_signals` redundancy ke baad; weights sum 1
- Disagreement / conflict record mein
- Empty validated set par composite `flat` / `available: false`

## Failure modes

| Kya | Rok |
|---|---|
| Ek hi bet ke 5 correlated signals, 5x weight | correlation clustering; `effective_signals` |
| Rejected signal ko fusion mein ghusna | sirf `validated` allowed |
| Disagreement chhupana | `conflict` + opposing share field |
| Horizon merge | alag composite per horizon |
| Signal na hone par purana score reuse | date / as_of pinned; missing → flat/unavailable |

## Status

`scaffolded` — implementation order: 4.
