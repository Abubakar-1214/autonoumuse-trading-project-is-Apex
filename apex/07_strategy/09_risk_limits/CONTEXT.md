---
title: 07.09 — Risk Limits aur Constraint Gate
component: risk_limits
layer: 07
status: scaffolded
updated: 2026-12-24
---

# 07.09 — Risk Limits aur Constraint Gate

## Kaam

Layer 07 ke **risk limits define aur enforce** karna: per-instrument exposure, gross/net
exposure, per-currency concentration, correlation cluster cap, VaR/CVaR budget, daily
loss / drawdown stop, event blackout. Har proposal ka verdict: `allowed` / `capped` /
`blocked` — wajah ke saath. Limit ko strategy bypass nahi kar sakti.

## Research basis

| Baat | Kahan se |
|---|---|
| VaR, CVaR, position sizing, limits ek hi framework | Notion "Risk Framework", research map §2.4 |
| Tail risk ko VaR se behtar CVaR / historical quantile se naapna | Rockafellar & Uryasev (2000), *Optimization of conditional value-at-risk* |
| Daily loss / drawdown stop | drawdown control, stress testing standards |

## Reads

| Input | Path |
|---|---|
| Portfolio proposal | `../08_portfolio_construction/portfolio/<date>.json` |
| Realized vol aur jumps | `../../04_rates/06_volatility/vol/<instrument>/<date>.json` |
| Risk appetite / regime | `../../04_rates/09_risk_appetite/risk/<date>.json` |
| Trading calendar | `../../01_integrity/08_trading_calendar/CONTEXT.md` |
| Cross-asset dependency | `../../04_rates/07_cross_asset/dependency/<pair>/<date>.json` |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` |

## Does

- Policy record: limits config — `max_risk_per_trade_pct`, `max_gross_exposure`, `max_net_exposure`, `max_per_instrument_pct`, `max_per_currency_pct`, `max_cluster_pct`, `var_limit_pct`, `cvar_limit_pct`, `daily_loss_limit_pct`, `max_drawdown_pct`, versioned
- Evaluation: proposal ko limits ke against check; VaR/CVaR historical / bootstrap quantiles daily bars + vol record se (horizon-scaled)
- Verdict per candidate: `allowed` | `capped` (adjusted size / notional) | `blocked` (wajah: instrument / currency / cluster / VaR / blackout / drawdown stop)
- Event blackout: trading calendar aur Layer 01 events se — blackout window mein naye trade block
- Drawdown stop / daily loss breach → sab naye trades `blocked`
- Limits policy deterministic — koi strategy ya signal override nahi kar sakta

## Writes

| Output | Path |
|---|---|
| Limit verdict + policy snapshot | `limits/<date>.json` |

## Check

- Har candidate ka verdict aur (agar blocked) wajah
- VaR / CVaR limit ke andar
- Drawdown stop aur blackout test

## Failure modes

| Kya | Rok |
|---|---|
| Per-trade risk theek, portfolio VaR toota | portfolio-level VaR/CVaR budget |
| Correlation wale positions alag gine | cluster cap |
| Limit ko advisory samajhna | verdict binding; `08`/`10` isi par chalte hain |
| Event risk (NFP/CPI/FOMC) ke waqt naya trade | calendar se blackout |
| Limit policy badalna bina version | versioned policy snapshot |
| Drawdown ke baad "revenge trade" | drawdown stop sab naye trades block |

## Status

`scaffolded` — implementation order: 7.
