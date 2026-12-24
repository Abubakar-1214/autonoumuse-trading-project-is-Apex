---
title: 07.10 — Decision aur Routing Gate
component: decision_gate
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.10 — Decision aur Routing Gate

## Kaam

Layer 07 ka **final gate**: Layer 06 ke calibrated forecast aur abstention ko strategy
routing, cost, sizing aur limit verdict ke saath jod kar ek trade intent — ya `no_trade`
— emit karna. Hard rules deterministic hain: koi rule toota to `no_trade`, opinion nahi.

## Reads

| Input | Path |
|---|---|
| Forecast + calibration | `../../06_forecasting/09_calibration/forecast/<pair>/<date>.json` |
| Uncertainty + abstention | `../../06_forecasting/10_abstention/uncertainty/<pair>/<date>.json` |
| Regime routing | `../05_regime_routing/routing/<instrument>/<date>.json` |
| Cost model | `../06_cost_model/cost/<instrument>/<date>.json` |
| Position sizing | `../07_position_sizing/sizing/<instrument>/<date>.json` |
| Portfolio target | `../08_portfolio_construction/portfolio/<date>.json` |
| Limit verdict | `../09_risk_limits/limits/<date>.json` |
| Strategy library | `../04_strategy_library/library/<strategy_id>.json` |

## Does

- Per instrument × horizon intent: `action` (`propose` ya `no_trade`), `direction`, `horizon`, `size` (lots / notional / risk_pct), `entry` (next bar open / market), `invalidation`, `expiry`, `strategy_id`, `evidence` (refs + forecast p_up / quantiles / skill), `rationale`
- `no_trade` reasons (deterministic, pehla match jeeta): `abstention`, `no_validated_strategy`, `route_off`, `no_edge`, `net_edge_below_cost`, `limit_blocked`, `missing_data`, `calibration_unavailable`
- Hard rules — koi bhi true to `no_trade`:
  - `06.10` ne `no_trade` / abstain kaha
  - `calibration.skill_vs_random_walk <= 0` ya calibration `unavailable`
  - strategy `validated` nahi, ya routing `off`
  - sizing net edge ≤ 0 ya cost `min_edge_bps` se neeche
  - `09_risk_limits` verdict `blocked` (ya portfolio `empty`)
  - zaroori input record missing / stale
- `propose` sirf tab jab saari conditions pass hon — aur tab bhi size `07`/`08`/`09` ka adjusted size hai
- Horizons alag — koi merged decision nahi
- Aaj ka expected output: har instrument par `no_trade` (`no_validated_strategy` / `abstention`), kyunke koi validated edge nahi aur `skill_vs_random_walk` positive nahi
- Layer 07 yahan khatam — yeh order nahi bhejta, na Layer 08 ke pre-trade risk ko bypass karta hai

## Writes

| Output | Path |
|---|---|
| Trade intent | `decision/<instrument>/<date>.json` |

## Check

- Hard rule override: har `propose` ka evidence chain maujood
- `no_trade` reason exact
- Layer 06 abstention / skill non-positive → `no_trade` (test pin kare)

## Failure modes

| Kya | Rok |
|---|---|
| Abstention ignore karke trade dena | deterministic gate; `no_trade` reason `abstention` |
| Zero-skill forecast par "thoda sa" trade | `skill_vs_random_walk <= 0` → `no_trade` |
| Cost ke neeche edge | `net_edge_below_cost` |
| Limit blocked phir bhi propose | limit verdict binding |
| Missing data ko ignore karke default | `missing_data` → `no_trade` |
| Horizons merge | alag intent per horizon |
| Gate ka Layer 08 ko bypass karna | intent proposal hai; execution Layer 08 mein |

## Status

`scaffolded` — implementation order: 10.
