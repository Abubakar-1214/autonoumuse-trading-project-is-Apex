---
title: 08.02 — Stress, Margin aur Liquidation
component: stress_margin
layer: 08
status: implemented
updated: 2026-12-29
---

# 08.02 — Stress, Margin aur Liquidation

## Kaam

Broker account ka **margin, leverage aur liquidation** track karna aur order se pehle
margin requirement + stress scenario ka loss nikalna: weekend gap, news jump, carry crash,
fat tail, extreme correlated loss. Output: margin forecast, liquidation distance, stress
loss — aur jahan broker ka margin schedule ya account state nahi, wahan **`unavailable`**
(number nahi).

## Research basis

| Baat | Kahan se |
|---|---|
| Margin, leverage, liquidation intelligence: equity, open positions, margin schedule, broker rules, live prices → margin forecast, liquidation distance, alerts; broker config validation + conservative buffer | `notion_research/layer08` §4 |
| Tail, gap, stress: historical stress, fat tails, illiquidity, extreme correlated losses; hypothetical + reverse stress; historical scenarios se future crisis ka assumption na karna | `notion_research/layer08` §3 |
| VaR/CVaR 250-day per instrument, √days horizon scaling, carry crash `stress_5d`, correlation clusters | `../../07_strategy/09_risk_limits/CONTEXT.md` |
| 06.05 carry crash episodes (EURUSD worst 1d −2.8% / 5d −4.2%; XAUUSD −6.58% / −10.51%) | `../../06_forecasting/05_carry_premium/CONTEXT.md` |
| Contract size, leverage, volume, swap | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json`; `../../01_integrity/07_instrument_intel/CONTEXT.md` |
| Spread/impact cost | `../../07_strategy/06_cost_model/CONTEXT.md`; `../../02_microstructure/08_market_impact/CONTEXT.md` (gold only) |

## Research — jo data sach mein maujood hai (2026-12-29 run)

| Cheez | Halat | Stress/margin mein |
|---|---|---|
| Broker config `exness.json` | **Maujood** — account USD, leverage 500, contract size (EURUSD 100,000 / XAUUSD 100), digits, point, volume min/step/max 0.01/0.01/200, swap points, observed spread | margin estimate + liquidation distance ka base |
| **Margin rate / margin call / stop-out level** | **Nahi** — broker config mein field hi nahi | `margin_rate_unavailable`, `stop_out_level_unavailable` → margin rate leverage estimate (0.20%), liquidation distance `unavailable` |
| **Account equity / balance / free margin / margin used** | **Nahi** — MT5 `account_info()` live only | `account.available: false` → margin utilization + liquidation distance `unavailable` |
| **Open positions** | **Nahi** | stress loss on book `available: false`; per-instrument pct only |
| 07.09 market risk (`market_risk`) | **Maujood** — EURUSD VaR 0.5911% / CVaR 0.7773%; XAUUSD 2.6648% / 3.4223% (1d 95%, 250-bar) | `var_1d_95`, `cvar_1d_95` |
| 07.09 carry crash stress | **Maujood** — EURUSD 4.20%, XAUUSD 10.51% (5d) | fallback for `carry_crash_5d` |
| 06.05 carry crash record | **Maujood** — `2026-12-20`, EURUSD worst_5day −4.2%, XAUUSD −10.51% | primary `carry_crash_5d` (absolute) |
| 04.06 volatility | **Maujood** — EURUSD 6.508% `normal`, XAUUSD 26.177% `elevated` (`2026-12-19`) | context input |
| 07.06 cost model | **Maujood** — EURUSD round trip ex-carry 2.0 bps (`2026-12-20`) | context input |
| Daily bars fixtures | **Maujood** — 1500 bars each, through `2026-12-18` | weekend gap, news jump, cluster tail |
| 07.09 cluster | **Maujood** — EURUSD↔XAUUSD linked (r 0.5149, shared USD leg, gold driver) | `correlated_tail` |
| Holiday calendar | **Nahi** — FX week session only | weekend-gap detection Friday close → next bar open |
| Commission schedule | **Nahi** | missing_fields mein `commission_schedule` |

Aaj ke numbers: leverage-based initial margin estimate 1:500 = **0.20% of notional**
(EURUSD / XAUUSD dono), clearly `margin_rate_basis: leverage_estimate`; stop-out level,
margin call level, margin utilization aur liquidation distance `unavailable`.

## Reads

| Input | Path | Optional? |
|---|---|---|
| Broker config | `../../01_integrity/07_instrument_intel/instruments/brokers/exness.json` | primary |
| Instrument registry | `../../01_integrity/07_instrument_intel/instruments/registry.json` | currency legs |
| Risk limits record (07.09) | `../../07_strategy/09_risk_limits/limits/2026-12-24.json` | VaR/CVaR, stress, clusters |
| Carry crash tail (06.05) | `../../06_forecasting/05_carry_premium/carry/EURUSD/2026-12-20.json`, `../../06_forecasting/05_carry_premium/carry/XAUUSD/2026-12-20.json` | haan |
| Vol state (04.06) | `../../04_rates/06_volatility/vol/EURUSD/2026-12-19.json`, `../../04_rates/06_volatility/vol/XAUUSD/2026-12-19.json` | haan |
| Cost model (07.06) | `../../07_strategy/06_cost_model/cost/EURUSD/2026-12-20.json`, `../../07_strategy/06_cost_model/cost/XAUUSD/2026-12-20.json` | haan |
| Account snapshot | MT5 bridge `account_info()` capture (`state/<account_snapshot>.json` optional) | **nahi** — na ho to `account_unavailable` |
| Positions | MT5 bridge `positions_get()` capture (`state/<positions>.json` optional) | **nahi** |
| Daily bars / impact | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json`; `../../02_microstructure/08_market_impact/curves/XAUUSD.json` | haan |

## Does

- **Margin snapshot** `margin/<date>.json` (`apex.risk.margin/v1`): per instrument initial
  margin rate (`notional × leverage ratio` labelled `basis: leverage_estimate`; broker
  `margin_rate` / `margin_rate_pct` agar config mein ho to `broker_sheet`), account equity /
  balance / margin used / free margin / margin level (MT5 snapshot ya `unavailable`),
  liquidation distance = equity loss until stop-out (`equity − margin_used × stop_out / 100`)
  — stop-out level na ho to `unavailable`.
- **Margin forecast** order ke liye: `forecast_margin(record, instrument, notional| lots+price)`
  → `required_margin`, `margin_rate`, `margin_rate_basis`, `margin_used_after`,
  `free_margin_after`, `utilization_pct_after`; account na ho to required margin + rate
  aata hai magar utilization/free margin `null` + reason. CLI: `--instrument --notional`
  (ya `--lots --price`). `01_pre_trade_risk` ka `margin` check isi record ko padhta hai
  (top-level `required_margin` / `margin_rate` / `equity` / `margin_used` pins).
- **Stress report** `stress/<date>.json`: scenarios per instrument aur book:
  - `var_1d_95`, `cvar_1d_95` (07.09 standalone, 1d),
  - `carry_crash_5d` (06.05 absolute worst 5d; 07.09 fallback),
  - `gap_weekend` (Friday close → next bar open, >= 3 calendar days, daily bars se),
  - `news_jump` (worst 1-day close-to-close move, daily bars se),
  - `correlated_tail` (EURUSD↔XAUUSD cluster joint equal-weight worst 5d overlap),
  - har scenario: `per_instrument_pct`, `book_loss_notional` / `book_loss_pct_equity`
    (positions/equity na hon to `null`), `basis`; `reverse_stress` = max notional
    (`equity × drawdown_limit_pct / loss_pct`, ya `% equity` ratio bina equity ke).
- **Broker config validation**: contract size, volume min/step/max, account currency,
  leverage — missing/zero → `config_invalid`; `missing_fields` list record mein.
- **Alerts**: margin level ≤ 150% (policy alert threshold), utilization > 50%, liquidation
  distance ≤ 25%, stop-out / margin-call breach, stress > drawdown limit at 1× equity
  notional — missing inputs par `unavailable`.
- **Published records**: `margin/<date>.json` aur `stress/<date>.json` same payload
  (required shape downstream readers ke liye: top-level `margin_level_pct`, `account`,
  `available`, `as_of`).

## Spec — record schema `apex.risk.margin/v1` (registered in `_shared/records.py`)

Required keys: `as_of`, `available`, `status`, `reason`, `account`, `broker_config`,
`margin_schedule`, `instruments`, `margin`, `liquidation`, `stress`, `inputs`, `spec`,
`limits`. Extra keys: `margin_level_pct`, `equity`, `margin_used`, `required_margin`,
`margin_rate`, `forecast`.

| Key | Kya |
|---|---|
| `as_of`, `available`, `status`, `reason` | `status` ∈ `evaluated` · `account_unavailable` · `config_invalid`; `available` sirf evaluated par true |
| `account` | `available`, `fresh`, `equity`, `balance`, `margin_used`, `free_margin`, `margin_level_pct`, `as_of`, `age_minutes`, `reason` |
| `broker_config` | broker, server, leverage, account_currency, `valid`, `missing_fields` (`margin_rate`, `margin_call_level`, `stop_out_level`, `commission_schedule`), `validation_issues` |
| `margin_schedule` | per instrument: `broker_symbol`, `contract_size`, `volume_min/step/max`, `margin_rate`, `margin_rate_pct`, `margin_rate_basis` (`broker_sheet` / `leverage_estimate` / `unavailable`), `margin_call_level_pct`, `stop_out_level_pct`, swap points, `conversion_required` |
| `margin` | `available`, `basis`, equity / margin_used / free_margin / margin_level_pct / utilization_pct, `reason` |
| `liquidation` | `available`, `basis`, `stop_out_level_pct`, `margin_call_level_pct`, `distance_pct`, `distance_notional`, margin-call distance, `near_liquidation`, `stop_out_breached`, `margin_call_breached`, `reason` |
| `stress` | `scenarios[]` (name, horizon_days, per_instrument_pct, basis, book loss), `per_instrument`, `worst_case`, `cluster`, `correlated_tail`, `book`, `reverse_stress`, `alerts[]` |
| `inputs` | broker config / risk limits / carry crash / vol / cost / bars / cluster / account / positions availability + source pins |
| `spec`, `limits` | formulas, scenario horizons, alert thresholds, caveats |

**Writes:** `margin/<date>.json`, `stress/<date>.json`

## Logic design (step-by-step)

1. **Clock & sources** — `as_of` date ka end-of-day UTC evaluation instant; har dated
   source (07.09, 06.05, 04.06, 07.06) `as_of` se `max_source_age_days` (7) ke andar aur
   future nahi; bars sirf `<= as_of` date ke. Future/stale source ignore (unavailable).
2. **Broker validation** — config load; leverage > 0, account_currency present, symbols
   mein contract_size / volume_min / step / max valid; missing → `validation_issues`;
   any issue → `status: config_invalid`, `available: false`.
3. **Margin schedule** — per instrument: broker `margin_rate`/`margin_rate_pct` agar ho to
   `broker_sheet`, warna `1/leverage` (`leverage_estimate`), warna `unavailable`;
   margin call / stop-out levels config se (warna null); quote currency account currency
   se different ho to `conversion_required`.
4. **Account snapshot** — `as_of` require; future ya `age > account_max_age_minutes` (60)
   → unavailable; equity > 0 required; margin_used / margin_level present ya derive
   (`equity / margin_used × 100`); free margin = equity − margin_used. Missing → null + reason.
5. **Margin block** — utilization = margin_used / equity × 100; account unavailable →
   sab null, `basis: account_unavailable`.
6. **Liquidation** — stop-out level broker config se (global ya saare symbols same);
   missing → `available: false`, `basis: broker_stop_out_level_unavailable`; stop-out ho
   magar account na ho → `account_unavailable`. Dono hon:
   `stop_equity = margin_used × stop_out / 100`, `distance = equity − stop_equity`,
   `distance_pct = distance / equity × 100`; margin call ke liye wahi; near if
   `distance_pct <= 25`.
7. **Market risk / carry** — 07.09 `market_risk[instrument].standalone` se VaR/CVaR;
   06.05 `performance.worst_5day.return_pct` ka absolute (fallback 07.09 carry crash tail).
8. **Bars scenarios** — daily bars (<= as_of) se:
   - `gap_weekend`: consecutive bars jin mein pehla Friday ho aur gap >= 3 calendar days;
     `abs(next_open / close − 1) × 100` maximum.
   - `news_jump`: worst `abs(close / prev_close − 1) × 100`.
9. **Cluster tail** — 07.09 cluster pair linked ho to common dates par 5-bar rolling
   return = `0.5 × r_a + 0.5 × r_b`; worst absolute × 100; bar correlation + overlap pinned.
10. **Scenario rows** — 6 rows fixed order; `per_instrument_pct` values absolute loss %;
    missing instrument scenario row `missing` list mein; book loss positions notional × pct
    (positions shape `{instrument, notional}` ya `{instrument, lots, price}`); equity na ho
    to `book_loss_pct_equity` null.
11. **Reverse stress** — har instrument × scenario:
    `max_notional_pct_equity = drawdown_limit_pct / loss_pct × 100`; equity ho to
    `max_notional = equity × drawdown_limit_pct / loss_pct`; stop-out reverse schedule
    missing → unavailable. Drawdown limit 07.09 policy `max_drawdown_pct` se (fallback 8.0).
12. **Alerts** — margin level, utilization, liquidation distance, stop-out, margin call,
    stress-over-drawdown (max scenario loss > drawdown limit at 1× equity) — missing inputs
    par `unavailable`.
13. **Forecast** — `forecast_margin`: `required_margin = notional × margin_rate`;
    account available ho to `used_after`, `free_after`, `utilization_after`; lots+price se
    notional (`lots × contract_size × price`); conversion required → unavailable.
14. **Status** — config invalid → `config_invalid`; account unavailable →
    `account_unavailable`; warna `evaluated`. Record schema validate karke publish
    (`margin/<date>.json`, `stress/<date>.json`).

**Look-ahead kyun nahi:** har source ki apni `as_of` freshness check, bars `<= as_of`,
future-dated account/source refuse; calculations pure arithmetic, deterministic; koi
fitted parameter nahi.

## Check

```
python _tools/run_stress_margin.py --date 2026-12-24
python _tools/run_stress_margin.py --date 2026-12-24 --instrument XAUUSD --notional 10000
python -m unittest tests.test_stress_margin
```

Real run (`2026-12-24`, 2026-12-29):

- `status: account_unavailable`, `available: false`; broker `exness`, leverage 500, USD,
  valid true; missing fields `['margin_rate', 'margin_call_level', 'stop_out_level',
  'commission_schedule']`.
- Margin schedule: EURUSD (EURUSDm) contract 100000, XAUUSD (XAUUSDm) contract 100; dono
  `margin_rate_pct 0.2`, basis `leverage_estimate`; stop-out / margin-call `null`.
- Liquidation: available false, basis `broker_stop_out_level_unavailable`; distance null.
- Stress per instrument:
  - `var_1d_95`: EURUSD 0.5911%, XAUUSD 2.6648%
  - `cvar_1d_95`: EURUSD 0.7773%, XAUUSD 3.4223%
  - `carry_crash_5d`: EURUSD 4.2%, XAUUSD 10.51%
  - `gap_weekend`: EURUSD 0.3814%, XAUUSD 0.5664%
  - `news_jump`: EURUSD 2.8008%, XAUUSD 10.0595%
  - `correlated_tail`: EURUSD 6.5474%, XAUUSD 6.5474% (equal-weight worst 5d, overlap 1492
    bars, bar correlation 0.4071)
- Reverse stress: drawdown limit 8.0% → EURUSD carry max 190.48% of equity; XAUUSD carry
  max 76.12% of equity; XAUUSD VaR max 300.21%; currency amounts null (equity unavailable).
- Alerts: margin level / utilization / liquidation / stop-out / margin-call `unavailable`;
  stress-over-drawdown `alert` — XAUUSD carry crash 10.51% > 8.0% at 1× equity notional.
- Forecast CLI (`XAUUSD --notional 10000`): `available: true`, `required_margin: 20.0`,
  `margin_rate_pct: 0.2`, utilization/free margin null + account reason.
- `python -m unittest tests.test_stress_margin` → **44 tests OK**.

## Code

| File | Kaam |
|---|---|
| `stress_margin.py` | `StressMarginSpec`, `broker_validation`, `build_margin_schedule`, `normalize_account`, `margin_block`, `liquidation_block`, `extract_market_risk`, `extract_carry`, gap/news/cluster, `stress_margin_record`, `forecast_margin` |
| `../../_tools/run_stress_margin.py` | captures → `margin/<date>.json`, `stress/<date>.json` |
| `../../tests/test_stress_margin.py` | 44 tests (real captures, fail-closed, schedule, liquidation, forecast, look-ahead, run tool) |

## Failure modes

| Kya | Rok |
|---|---|
| Broker margin rate ghalat ya missing par number banana | `margin_rate_basis: unavailable`; leverage estimate label |
| Stop-out level ko ignore karke risk | liquidation `unavailable`; pretrade margin check fail-closed (`margin_unavailable`) |
| Margin shock (leverage change / contract size mismatch) | broker config validation + `config_invalid` |
| Historical scenario ko poori future crisis samajhna | hypothetical + reverse stress sath; caveat record mein |
| Weekend gap miss | bars se Friday close → next open gap scenario |
| Equity na hote hue % equity ka number | `book_loss_pct_equity: null` + reason |
| Currency conversion ghalat | account currency USD; non-USD leg → `conversion_required`, forecast unavailable |
| Stale/future account ya source | freshness window; future refuse, number invent nahi |
| Stale/future bar se look-ahead | bars `<= as_of` filter |
| Alert threshold ko broker stop-out samajhna | 150% margin-level alert internal policy hai, broker stop-out level alag (missing → unavailable) |

## Status

`implemented` — `apex.risk.margin/v1` registered, `stress_margin.py` + `_tools/run_stress_margin.py`
+ 44 tests + real `margin/2026-12-24.json` & `stress/2026-12-24.json`. Today:
`account_unavailable` (margin estimate 0.20% notional; stop-out / margin utilization
`unavailable`; XAUUSD carry-crash 10.51% > drawdown 8%). Order: 4/10.
