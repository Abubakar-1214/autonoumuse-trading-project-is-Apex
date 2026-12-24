---
title: 07.08 — Portfolio Construction
component: portfolio_construction
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.08 — Portfolio Construction

## Kaam

Per-instrument sized candidates ko ek **portfolio target** mein jodna: exposure accounting
(currency-wise gross/net), correlation-aware combination, aur `06_cost_model` + `09_risk_limits`
ko respect karte hue. Koi candidate na ho to portfolio **empty** hai — guess nahi.

## Reads

| Input | Path |
|---|---|
| Position sizing | `../07_position_sizing/sizing/<instrument>/<date>.json` |
| Risk limit verdict | `../09_risk_limits/limits/<date>.json` |
| Cross-asset dependency | `../../04_rates/07_cross_asset/dependency/<pair>/<date>.json` |
| Spillover / contagion | `../../05_positioning/09_contagion_spillover/spillover/<date>.json` |
| Risk appetite | `../../04_rates/09_risk_appetite/risk/<date>.json` |
| Strategy library | `../04_strategy_library/library/<strategy_id>.json` |

## Does

- Candidates ko horizon buckets mein rakhta hai (1w/1m/3m alag — merge nahi)
- Exposure accounting: per instrument aur per currency (EUR, USD, XAU) gross aur net notional
- Same underlying par opposite directions → offset / net; correlated cluster ka total cap
- Diversification: correlation matrix (`04.07`, `05.09`) se cluster exposure cap — ek hi risk factor par cap se zyada nahi
- `09_risk_limits` ka verdict binding: `capped` → size trim, `blocked` → candidate drop (wajah record mein)
- `06_cost_model`: turnover ka cost target return se net
- Output: `targets[]` (instrument, horizon, direction, notional, risk_pct, strategy_id), `exposures` (gross, net, by_currency, by_cluster), `empty: true/false`
- Koi candidate na ho → `empty: true`, koi default position nahi

## Writes

| Output | Path |
|---|---|
| Portfolio target | `portfolio/<date>.json` |

## Check

- Exposure limits ke andar; cluster cap
- `empty` portfolio honest
- Net-of-cost target return positive

## Failure modes

| Kya | Rok |
|---|---|
| Har trade theek, portfolio limit toota | portfolio-level exposure aur cluster cap |
| Correlated positions ko diversification samajhna | correlation matrix se cluster cap |
| Limit verdict bypass | `capped`/`blocked` binding; wajah record |
| Horizon merge | alag buckets |
| Khali candidates par "kuch to karo" | `empty: true` |

## Status

`scaffolded` — implementation order: 9.
