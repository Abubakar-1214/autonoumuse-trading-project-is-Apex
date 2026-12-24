---
title: 07.02 — Strategy Validation Protocol
component: research_protocol
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.02 — Strategy Validation Protocol

## Kaam

Pre-registered hypothesis ko **walk-forward out-of-sample** test se guzaarna — random-walk
aur unconditional baseline ke muqable, multiple-testing ke liye corrected — aur ek verdict
dena: `validated`, `rejected`, ya `thin`.

## Research basis

| Baat | Kahan se |
|---|---|
| Walk-forward, purged CV; deflated Sharpe multiple testing theek karta hai | Notion "Backtest Standards"; Bailey & López de Prado (2014), *The Deflated Sharpe Ratio* |
| Random-walk baseline lazmi — FX par short horizon ka koi model isse aage nahi | Meese & Rogoff (1983) |
| First-half vs second-half sign consistency | `../../05_positioning/06_seasonality/CONTEXT.md` ka wahi protocol |

## Reads

| Input | Path |
|---|---|
| Hypothesis record | `../01_hypothesis_registry/registry/<hypothesis_id>.json` |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` |
| Calibration baseline | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` |
| Cost model | `../06_cost_model/cost/<instrument>/<date>.json` |

## Does

- Walk-forward splits: test window ka data sirf train window se aaye — koi look-ahead nahi
- Baselines: random walk (zero mean, direction 0.5) aur unconditional distribution — strategy ko dono se compare
- Multiple testing: corrected threshold `tests_family` mein registered hypotheses ki tadaad se; deflated Sharpe / OOS decay
- Har result: `n`, `effective_n`, hit rate, gross + **net-of-cost** Sharpe, max drawdown, first/second half sign consistency, corrected `p`
- Verdict: `validated` sirf tab jab net edge > 0, baseline ke against corrected significant, aur second half ka sign na palta ho; chhota sample → `thin`; warna `rejected`
- Net edge `06_cost_model` se — gross number verdict nahi deta

## Writes

| Output | Path |
|---|---|
| Validation result | `validation/<hypothesis_id>/<date>.json` |

## Check

- OOS hit rate vs baseline; net Sharpe; deflated significance
- First-half / second-half consistency
- Koi in-sample-only jeet nahi

## Failure modes

| Kya | Rok |
|---|---|
| In-sample overfit | walk-forward only, purged splits; test window locked |
| Multiple testing se jhoota positive | corrected threshold; `tests_family` size record mein |
| Baseline ke bagair "edge" | random-walk aur unconditional lazmi fields |
| Cost bhoole hue gross Sharpe | verdict net-of-cost |
| Chhote sample par dawa | `< min_samples` → `thin`, verdict nahi |
| Horizon merge | har result horizon tag ke saath, alag |

## Status

`scaffolded` — implementation order: 2.
