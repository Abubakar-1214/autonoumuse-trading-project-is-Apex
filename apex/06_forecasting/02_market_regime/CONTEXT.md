---
title: 06.02 — Market-Regime and Transition Intelligence
component: market_regime
layer: 06
status: implemented
updated: 2026-12-20
---

# 06.02 — Market-Regime and Transition Intelligence

## Kaam

Trending, ranging, high/low volatility, illiquid, crisis aur transitional conditions identify karna.

## Reads

| Input | Path |
|---|---|
| EURUSD / gold daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json`, `mt5_xauusd_d1.json` |
| VIX, credit spread (FRED) | `../../tests/fixtures/fred_vix.json`, `fred_credit.json` |
| Vol state | `../../04_rates/06_volatility/` |

## Does

- **Trend axis**: efficiency ratio = |net move| / Σ|moves| over 21 bars → `trend` / `transition` / `range`
- **Vol axis**: aaj ki 21-din vol, pichhli 252 readings ke quantiles ke muqable → `calm` / `normal` / `stressed`
- Combined label: `trend_stressed`, `range_calm`, …
- Transition alert + `flip_rate` (regime kitni jaldi badalta hai) + average spell lengths
- Har label **online** — sirf us waqt tak ka data

## Writes

| Output | Path |
|---|---|
| Regime state | `regime/<pair>/<date>.json` |

## Check

- Regime calibration
- Transition detection delay

## Failure modes

| Kya | Rok |
|---|---|
| Regime ko baad mein label karna | `regime_series` har index par sirf us tak ka data; ek test isay pin karta hai |
| Transition ko certainty samajhna | `transition_uncertainty` field |
| Threshold ko absolute samajhna | `bands` isi series ke quantiles hain |
| Regime ko trade signal samajhna | `flip_rate` saath publish hota hai |

## Code

| File | Kaam |
|---|---|
| `market_regime.py` | `RegimeSpec`, `closes`, `efficiency_ratio`, `rolling_vol`, `quantile`, `trend_label`, `vol_label`, `regime_series`, `transitions`, `market_regime_state` |
| `../../_tools/run_regime.py` | Daily bars se regime state (`regime/<pair>/<date>.json`) |

## Evidence — 2026-12-20

```
EURUSD: trend_stressed | ER 0.4305 | vol 6.51% | last change 1 bars ago
        transitions 411/1479 bars (flip rate 0.278) | spells {range 5.0, transition 2.5, trend 3.9} | alert True
XAUUSD: range_normal | ER 0.1028 | vol 26.18% | last change 12 bars ago
        transitions 348/1479 bars (flip rate 0.235) | spells {range 6.2, trend 5.4, transition 2.4} | alert False
```

Teen cheezein is table se seedha nikalti hain.

**Pehli: `stressed` relative hai, absolute nahi.** EURUSD ki vol **6.51%** hai — koi bhi
trader isay "calm" kahega. Magar yeh label apni pichhli 252 readings ke `66th` quantile se
ooper hai, is liye `stressed` aaya. Yani "stressed" ka matlab yahan "2022 jaisa crisis" nahi,
"is pair ke apne recent behaviour se zyada" hai. Record `bands` mein quantiles publish karta
hai taake koi label ko akela na padhe.

**Doosri: `flip_rate` 0.24-0.28 hai.** Yani regime label har ~4 din mein badalta hai
(average spells 2.5-6.2 din). Yeh is component ka sab se ahem disclaimer hai: regime
**context** hai, signal nahi. Jo system is label ko switch samajh kar position badle, woh saal
mein ~90 dafa position badlega — cost se marta hua.

**Teesri: trend aur range ek doosre se alag hain.** EURUSD ka efficiency ratio **0.4305**
(trend) aur gold ka **0.1028** (range) — yani gold ka recent move seedha nahi, back-and-forth
tha, jabke EURUSD ka path zyada seedha. Yeh woh farq hai jo "dono gir rahe hain" kehne se
chhup jata hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Illiquid / crisis regime | Spread aur liquidity data daily bars mein nahi; `02_microstructure` se aana chahiye |
| Hidden Markov / Markov-switching model | Sirf do transparent axes; HMM ek model hai jo mixing aur overfit laata hai |
| Trade signal | `flip_rate` khud iska jawab hai |
| Future regime probability | Yeh state hai; probability `09_calibration` mein |

## Status

`implemented` — 20 tests, jin mein 5 asli captures par (`TestRealCapture`). Sab se ahem test
`test_past_labels_do_not_change_when_new_data_arrives` hai: naya data aane par purane labels
badalna **hindsight leak** hota hai, aur woh test usi ko pakadta hai.
