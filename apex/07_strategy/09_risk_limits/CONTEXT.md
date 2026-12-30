---
title: 07.09 — Risk Limits aur Constraint Gate
component: risk_limits
layer: 07
status: implemented
updated: 2026-12-24
---

# 07.09 — Risk Limits aur Constraint Gate

## Kaam

Layer 07 ke **risk limits define aur enforce** karna: per-instrument exposure, gross/net
exposure, per-currency concentration, correlation cluster cap, VaR/CVaR budget, carry
crash stress, daily loss / drawdown stop, event blackout. Har 07.08 proposal ka verdict:
`allowed` / `capped` / `blocked` — wajah ke saath. Limit ko strategy bypass nahi kar sakti.

Aaj 07.08 portfolio target khali hai (`no_candidates`: sizing dono instruments par
`no_position`, library 0 validated) — is liye verdict list khali hai, status
`no_proposals`, koi exposure allow nahi hui. **Account equity / peak / day P&L Layer 08
(Risk, Execution & Trade Lifecycle) ke paas hain** — record unhe `unavailable` likhta hai,
drawdown stop aur daily loss check `unavailable` rehte hain; number invent nahi hota.

## Research basis

| Baat | Kahan se |
|---|---|
| VaR, CVaR, position sizing, limits ek hi framework | Notion "Risk Framework", research map §2.4 |
| Tail risk ko VaR se behtar CVaR / historical quantile se naapna | Rockafellar & Uryasev (2000), *Optimization of conditional value-at-risk*; historical simulation |
| Correlation diversification sirf joint history se — jo instruments saath trade hue hain; warna standalone sum (koi credit nahi) | historical simulation ka seedha nateeja; `../../04_rates/07_cross_asset/CONTEXT.md` (driver correlation instrument-pair correlation nahi) |
| Correlation stable evidence par hi limit lagti hai | `../../04_rates/07_cross_asset/CONTEXT.md` (`stable` / `regime_dependent` / `unstable`) |
| Daily loss / drawdown stop | drawdown control, stress testing standards; `max_drawdown_pct`, `daily_loss_limit_pct` |
| Carry side crash tail negative skew — worst day / worst 5-day episodes | `../../06_forecasting/05_carry_premium/CONTEXT.md` (`crash_risk`) |
| Horizon scaling √t | standard VaR scaling; caveat: vol clustering / autocorrelation se tail under-state ho sakta hai |
| Event blackout scheduled high-impact releases par | `../../01_integrity/09_event_news/CONTEXT.md`; `../../01_integrity/08_trading_calendar/CONTEXT.md` |
| FX pair ke do legs; per-currency concentration look-through se | `../../06_forecasting/06_currency_strength/CONTEXT.md`; `../08_portfolio_construction/CONTEXT.md` |

## Research — jo data sach mein maujood hai (2026-12-24 run)

| Cheez | Halat | Limits mein |
|---|---|---|
| 07.08 portfolio target | **Maujood** — `status: no_candidates`, `targets: []`, `empty: true` | proposal source; aaj verdict khali, `no_proposals` |
| Daily bars (EURUSD 1500, XAUUSD 1500, through 2026-12-18) | **Maujood** | historical VaR/CVaR (250-day lookback); n=250 |
| 06.05 carry crash tail | **Maujood** dono par — `crash_tail_present`; EURUSD worst 1d −2.8% / 5d −4.2%; XAUUSD −6.58% / −10.51% | `stress_5d` scenario (symmetric absolute worst) |
| 04.07 cross-asset dependency | **Maujood EURUSD par** — 57 obs; stable drivers `dollar −0.919`, `gold +0.541`, `us_10y −0.534`; XAUUSD record **nahi** | cluster link: `cross_asset_driver:gold` (EURUSD→XAUUSD) |
| 06.06 currency strength | **Maujood** — sirf EURUSD, `cross_section: false` | context only; correlation/concentration ranking nahi |
| 04.06 volatility | **Maujood** — EURUSD short 6.51% `normal`, XAUUSD short 26.18% `elevated` | context (VaR bars se aata hai) |
| 04.09 risk appetite | **Maujood** — `risk_off`, agreement 0.67 | context |
| 01.09 events | **Maujood, sparse** — ek file `2026-12-10.jsonl` (2 events: `cpi_yoy`, `policy_rate`); as_of din ke liye feed nahi | blackout `unverified`, block nahi |
| Trading calendar | FX week session maujood; holiday file **nahi** (`holiday_calendar: false`) | market-open sirf week session se |
| **Account equity / peak / day P&L** | **Nahi — Layer 08 ka kaam** | `account.available: false`; drawdown stop + daily loss check `unavailable` |
| Current open positions / holdings | **Nahi — Layer 08 ka kaam** | limits proposed book par (zero se), maujooda book par nahi |

Aaj ke asli numbers (real captures):

| Instrument | 1d 95% VaR | 1d 95% CVaR | carry crash stress 5d | realized vol (21d) |
|---|---|---|---|---|
| EURUSD | 0.5911% | 0.7773% | 4.20% | 6.51% |
| XAUUSD | 2.6648% | 3.4223% | 10.51% | 26.18% |

EURUSD↔XAUUSD cluster: `cross_asset_driver:gold`, `shared_currency_leg:USD`,
`return_correlation:0.5149` — linked.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Portfolio proposal (07.08) | `../08_portfolio_construction/portfolio/<date>.json` | primary; missing/stale → `portfolio_unavailable` |
| Cross-asset dependency (04.07) | `../../04_rates/07_cross_asset/dependency/<instrument>/<date>.json` | haan — stable driver clusters |
| Carry crash tail (06.05) | `../../06_forecasting/05_carry_premium/carry/<instrument>/<date>.json` | haan — `stress_5d`; na ho to bars worst 5-day fallback |
| Currency strength (06.06) | `../../06_forecasting/06_currency_strength/strength/<date>.json` | context only |
| Realized vol (04.06) | `../../04_rates/06_volatility/vol/<instrument>/<date>.json` | context |
| Risk appetite (04.09) | `../../04_rates/09_risk_appetite/risk/<date>.json` | context |
| Events (01.09) | `../../01_integrity/09_event_news/events/<yyyy-mm-dd>.jsonl` | haan — blackout; feed na ho to `unverified` |
| Trading calendar (01.08) | `../../01_integrity/08_trading_calendar/trading_calendar.py` | week-session check; holiday file nahi |
| Daily bars | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `../../tests/fixtures/mt5_xauusd_d1.json` | VaR/CVaR ke liye zaroori |
| Instrument registry (01.07) | `../../01_integrity/07_instrument_intel/instruments/registry.json` | currency legs |
| Account equity / peak / day P&L | **Layer 08** | **nahi** — `account_state=None` → `unavailable` |

Har source `as_of` / `date` par pinned hai; `as_of` se aage ya `max_source_age_days` (7)
se purana source refuse hota hai. Bars `as_of` ke baad ke drop ho jate hain.

## Does

- **Versioned policy** (`RiskPolicy` v1, deterministic `digest`): `max_risk_per_trade_pct`,
  gross/net/instrument/currency/cluster exposure caps, `var_limit` / `cvar_limit`,
  `stress_limit`, `daily_loss_limit_pct`, `max_drawdown_pct`, `event_blackout_minutes` —
  pct_equity keys aur quote_currency keys dono
- **Market risk**: 250-day historical daily returns (as_of tak) se 95% VaR/CVaR per
  instrument, horizon-scaled √days (1w=5, 1m=21, 3m=63); portfolio VaR joint history se
  (correlation credit), joint history na ho to standalone sum (koi credit nahi)
- **Correlation clusters**: 04.07 stable driver (|r| ≥ 0.5, `stable` label) jo doosre
  instrument ke node se match kare, ya shared currency leg, ya empirical return
  correlation |r| ≥ 0.5; unstable/regime-dependent driver link nahi
- **Tail stress**: 06.05 crash episodes ka absolute worst 5-day move × notional
  (symmetric scenario, dono sides par)
- **Verdict per proposal** (07.08 target rows ya direct proposals): `allowed`; `capped`
  (`size_factor`, `adjusted_notional`, `reasons` — exposure caps / per-trade risk /
  VaR / CVaR / stress ki min headroom se trim, VaR/CVaR bisection se); `blocked`
  (`market_closed`, `event_blackout`, `drawdown_stop_breached`, `daily_loss_limit_breached`,
  `cap_no_headroom`, `unit_mismatch`, `proposal_invalid`)
- **Gates**: market open (FX week session), event blackout (day-level ya `--at` ±30 min
  window), drawdown stop aur daily loss (Layer 08 account state; na ho → `unavailable`)
- **Cumulative book**: accepted proposals par gross/net/per-instrument/per-currency/
  per-cluster accumulative; deterministic sort `(instrument, horizon, strategy_id,
  direction, candidate_id)`
- Verdict row 07.08 ke contract se match karta hai (`candidate_id` = `target_id`,
  `verdict`, `reasons`, `adjusted_notional` / `size_factor`)

## Spec

**Record schema:** `apex.risk.limits/v1` (`_shared/records.py`), required keys:
`as_of`, `available`, `status`, `reason`, `data_through`, `policy`, `account`, `inputs`,
`market_risk`, `clusters`, `gates`, `verdicts`, `summary`, `book_risk`, `spec`, `limits`.

**Writes:** `limits/<date>.json` — ek risk-limit record, ek as-of date.

**Status values:** `evaluated` (verdicts non-empty) · `no_proposals` (portfolio empty /
no targets — verdicts `[]`) · `portfolio_unavailable` (07.08 record missing/stale).

**Verdict values:** `allowed` · `capped` (size_factor < 1, adjusted_notional) ·
`blocked` (reasons list; blocking true).

**Units:** proposal `notional` → `quote_currency`; `notional_pct` → `pct_equity`. Policy
caps usi unit ke keys se (`pct_equity`: `max_*_exposure/pct`, `var_limit_pct`; `quote_currency`:
`max_*_notional`, `var_limit_notional`). Mixed units → `unit_mismatch` block.

**Unavailable paths:** portfolio missing/stale → `portfolio_unavailable`, verdicts `[]`.
Account state missing → `account.available: false`; `drawdown_stop` / `daily_loss`
checks `unavailable`; `summary.unverified_checks` named; `fail_closed_on_unverifiable_limit`
(default false) true ho to `account_state_unavailable` block. Events feed missing →
`event_blackout.available: false`, active false (block nahi). Carry crash record missing
→ bars worst 5-day fallback; dono na hon → `stress_5d` check `unavailable`. Bars missing
for an instrument → VaR/CVaR check `unavailable` (fail closed nahi). Cross-asset record
missing → cluster shared leg / return correlation se.

## Record schema — `apex.risk.limits/v1`

| Key | Kya |
|---|---|
| `as_of`, `available`, `status`, `reason`, `data_through` | header + honest verdict |
| `policy` | version, `digest`, `policy_id`, dono `unit_basis`, limits, lookback/confidence |
| `account` | `available`, equity, peak_equity, day_pnl_pct, drawdown_pct, breaches, reason |
| `inputs` | portfolio info, instruments, legs, cross_asset, `carry_crash_tail`, currency_strength, volatility, risk_appetite, events, bars |
| `market_risk` | per instrument: `standalone` (var_1d_pct, cvar_1d_pct, n, worst_day_pct, worst_5day_pct), `var_by_horizon_pct`, `stress_5d_pct`, `stress_basis` |
| `clusters` | threshold, `pairs` (linked, bases, evidence: driver / shared leg / return correlation), `clusters[]` |
| `gates` | `market_open`, `event_blackout` (active, mode, high_impact_events), `account` |
| `verdicts[]` | candidate_id, target_id, instrument, horizon, direction, strategy_id, notional_requested, verdict, blocking, reason, reasons[], size_factor, adjusted_notional, checks[], var, cluster |
| `summary` | proposals, allowed, capped, blocked, accepted gross/net, by instrument/currency/cluster, utilization, unverified_checks |
| `book_risk` | unit, var_1d, cvar_1d, basis, n, by_horizon (per bucket), caps |
| `spec`, `limits` | configuration + caveats |

## Logic design (step-by-step)

1. **Proposal source** — 07.08 record fresh ho to `targets[]` → proposals (`target_id` →
   `candidate_id`; `notional` / `notional_pct` unit); record missing/stale → status
   `portfolio_unavailable`. Direct proposals (tests / future callers) bhi accepted.
2. **Return series** — har instrument ke bars `time ≤ as_of`, sorted, simple % returns,
   last 250. Future bars drop. Fewer than 60 obs → standalone unavailable.
3. **Standalone VaR/CVaR** — sorted returns; `q = 1 − confidence` (0.05) linear quantile
   `p_q`; VaR = `max(0, −p_q)`; CVaR = `max(0, −mean(r ≤ p_q))`; % of notional. Horizon
   scale `√days` (1w 5, 1m 21, 3m 63). Worst day / worst 5-day compounded move bars se.
4. **Carry crash tail** — 06.05 `crash_risk.episodes` / `worst_5day_episodes` ka max
   |return|; `stress_5d_pct` = max(|worst day|, |worst 5d|) — symmetric scenario.
5. **Clusters** — instrument pair ke liye evidence: (a) ek instrument ka stable driver
   (label `stable`, |r| ≥ 0.5) jo doosre instrument ke node alias se match ho
   (`cross_asset_driver:<driver>`); (b) shared stable driver (same sign); (c) shared
   currency leg; (d) empirical return correlation |r| ≥ 0.5 (overlap ≥ 60). Koi bhi
   evidence → union-find cluster; unstable/regime-dependent evidence nahi.
6. **Gates** — market open (`fx_market_open`, week session; holiday file nahi), event
   blackout (day-level ya `at` ± `event_blackout_minutes` window, high-impact types),
   account state (equity/peak → drawdown%; day_pnl → daily loss; None → unavailable).
7. **Per-proposal evaluation** (sorted order, accepted book cumulative):
   - invalid proposal → blocked (`proposal_invalid`); unit mismatch → blocked;
   - global blocks: market closed, event blackout, drawdown/daily-loss breach;
   - **cappable headrooms**: risk_pct vs `max_risk_per_trade_pct`; gross cap − book
     gross; net cap − sign × book net; instrument cap − book; currency (base/quote)
     cap − book; cluster cap − book; stress cap − current stress, ÷ stress per unit
     notional; VaR/CVaR: max s ∈ [0,1] via 48-step bisection on the joint P&L series at
     proposal's horizon;
   - `s = min(headrooms)`; `s ≤ 1e-9` → blocked `cap_no_headroom` (binding names);
     `s < 1` → `capped` with `size_factor`, `adjusted_notional`, checks at applied value;
     warna `allowed`;
   - accepted book update (gross, net, instrument, currency, cluster).
8. **Book risk** — accepted positions ka 1-day VaR/CVaR (joint history ya standalone
   sum) + per-horizon buckets scaled; caps + utilization.
9. **Status + summary** — counts, accepted exposures, unverified checks list, honest
   `reason`.

**Look-ahead kyun nahi:** koi forecast ya fitted parameter nahi. Returns sirf `time ≤
as_of` bars se; har read source apni `as_of` par fresh-checked; policy fixed config hai.
VaR historical quantile hai (hindsight distribution ka quantile, forecast nahi — yeh
record ke limits mein likha hai), aur stress ek scenario hai, probability nahi.

## Writes

| Output | Path |
|---|---|
| Limit verdict + policy snapshot | `limits/<date>.json` |

## Code

| File | Kaam |
|---|---|
| `risk_limits.py` | `RiskPolicy`, `RiskLimitsSpec`, `return_series`, `standalone_risk`, `var_cvar`, `portfolio_risk`, `build_clusters`, `evaluate_proposals`, `limits_state` |
| `../../_tools/run_risk_limits.py` | captures → `limits/<date>.json` |

```
python _tools/run_risk_limits.py --date 2026-12-24
python -m unittest tests.test_risk_limits
```

## Check

- Har candidate ka verdict aur (agar blocked) wajah; capped par size_factor + adjusted
- VaR / CVaR limit ke andar (applied value), horizon √days scaled
- Drawdown stop aur blackout test (account state do → block; na ho → unavailable)
- `no_proposals` jab portfolio empty; koi default position nahi

## Failure modes

| Kya | Rok |
|---|---|
| Per-trade risk theek, portfolio VaR toota | portfolio-level VaR/CVaR budget (joint P&L series, cumulative book) |
| Correlation wale positions alag gine | cluster cap stable evidence se (driver / shared leg / return correlation) |
| Extreme move ko VaR se miss karna | CVaR + 06.05 carry crash worst 5-day stress |
| Limit ko advisory samajhna | verdict binding; 08/10 isi par chalte hain |
| Event risk (NFP/CPI/FOMC) ke waqt naya trade | events feed se blackout window |
| Limit policy badalna bina version | versioned policy snapshot + digest |
| Drawdown ke baad "revenge trade" | drawdown stop / daily loss breach → sab naye trades blocked |
| Equity na hote hue % of equity ka number banana | `account.available: false`; drawdown/daily-loss checks `unavailable` |
| Khali portfolio par verdict invent karna | `no_proposals`, verdicts `[]`, zero exposure |
| Horizon merge | checks horizon ke √days par; book risk per-horizon buckets |

## Status

`implemented` — 2026-12-24 captures par chala: 07.08 portfolio `no_candidates` (0 targets)
→ status `no_proposals`, verdicts `[]`, zero exposure; VaR/CVaR 250-day bars se EURUSD
0.5911% / 0.7773%, XAUUSD 2.6648% / 3.4223%; carry crash stress 4.20% / 10.51%; cluster
EURUSD↔XAUUSD linked (`cross_asset_driver:gold`, `shared_currency_leg:USD`,
`return_correlation:0.5149`); account equity `unavailable` (Layer 08); market open,
blackout false. 45 tests (synthetic + real capture).
