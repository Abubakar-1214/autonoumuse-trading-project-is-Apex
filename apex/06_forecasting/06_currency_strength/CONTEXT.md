---
title: 06.06 — Relative-Currency Strength Intelligence
component: currency_strength
layer: 06
status: implemented
updated: 2026-12-24
---

# 06.06 — Relative-Currency Strength Intelligence

## Kaam

Currency ko network/cross-section mein evaluate karna, pair ke dono sides ki relative strength
compare karna — aur jo pairs maujood nahi unki coverage saaf batana.

**Spec ka nichor:** har pair ek equation hai

    r(base vs quote) = s_base − s_quote

`r` us horizon ka log return (%) hai, `s` currency ki strength us hi units mein. Har connected
component mein strengths ka sum zero (gauge) rakha jata hai, kyunki level ka koi matlab nahi —
sirf **relative** farq.

## Research basis

| Baat | Kahan se |
|---|---|
| Cross rates additive hain: log return(EURGBP) = log return(EURUSD) − log return(GBPUSD) — ek cycle ki teen equations mein sirf do independent hain | No-arbitrage identity (triangular consistency) |
| Currencies ke returns ka pehla factor "dollar factor" hai — bahut sari currencies ek hi common factor par load karti hain, is liye cross-section ke liye kaafi currencies chahiye | Lustig, Roussanov & Verdelhan (2011), *Common Risk Factors in Currency Markets*, RFS 24(11) |
| Currency momentum ka cross-section (rank-based) 12+ currencies ke universe par kaam karta hai | Menkhoff, Sarno, Schmeling & Schrimpf (2012), *Currency Momentum Strategies*, JFE |
| Ek dollar index ek basket hai, ek currency nahi — ICE DXY ka EUR weight 57.6% hai, is liye DXY aur EURUSD ek saath ginnay se EUR double count hota hai | ICE US Dollar Index weights (EUR 57.6%, JPY 13.6%, GBP 11.9%, CAD 9.1%, SEK 4.2%, CHF 3.6%) |

Isi liye design: **pure-pair equations + cycle guard + honest coverage**; basket index (DTWEXBGS)
vector mein nahi aata, aur 2 currencies ko cross-section nahi kaha jata.

## Reads

| Input | Path |
|---|---|
| EURUSD daily bars (MT5) | `../../tests/fixtures/mt5_eurusd_d1_long.json` |
| Risk context (optional, `as_of` se pehle ka) | `../../04_rates/09_risk_appetite/risk/2026-12-19.json` |
| Broad dollar index (sirf excluded list mein zikr) | `../../tests/fixtures/fred_dxy.json` |

## Does

- **Strength vector** un tamam currencies par jo maujood pairs se banen: `s = (BᵀB + 11ᵀ)⁻¹ Bᵀ r`
  (least squares, sum-zero gauge per component). Ek pair par EUR = +r/2, USD = −r/2 — dono
  sides alag measure hote hain, strong pair ka matlab strong currency nahi.
- Horizons: `1w` = 5 din, `1m` = 21 din, `3m` = 63 din; har horizon ka apna vector, `rank`,
  `dispersion_pct` (max − min strength), `residual_pct`, pair-level `return_pct`/`vol_ann_pct`/`z`,
  aur `stability` (pichhle 252 bars par aaj ki ranking kitni der ek jaisi rahi).
- **Double-counting guard**:
  - `exposure`: har currency ka `degree`, `share_per_pair = 1/degree`, `total_weight = 1.0` —
    koi currency doosri se zyada weight par nahi ginti
  - `duplicates`: reversed/repeated pair (e.g. `EURUSD` + `USDEUR`) detect aur drop
  - `independent_rank`, `independent_pairs`, `redundant_pairs`: union-find se cycle-closing
    pairs alag; cycle ki disagreement `residual_pct` mein dikhti hai
  - `components`: alag components (e.g. `EURUSD` aur `GBPJPY`) ke strengths aapas mein compare
    nahi hote — gauge har component ka apna hai
- **Coverage** (saaf): `pairs_available`, `pairs_missing` (G10 market-convention universe ke 45
  pairs mein se jo nahi hain), `pairs_missing_count`, `currencies_present`, `currencies_missing`,
  `cross_section` / `ranking_informative` (≥ 3 currencies hone par hi `true`).
- **Excluded** list: `XAUUSD` (metal, currency nahi), `DTWEXBGS` (broad dollar basket, monthly) —
  dono vector mein nahi aate, wajah record mein likhi hoti hai.
- **Context**: risk appetite state (`as_of` se pehle ka) — label + agreement, "context not signal".

## Writes

| Output | Path |
|---|---|
| Strength vector | `strength/<date>.json` (schema `apex.strength.state/v1`) |

Record schema (`apex.strength.state/v1`, required keys): `as_of`, `available`, `currencies`,
`horizons`, `coverage`, `guard`, `limits` — plus optional `data_through`, `observations`,
`period`, `excluded`, `context`, `spec`.

## Check

- Ranking stability (`horizons.*.stability.same_order_share`, `flips`)
- Portfolio usefulness: `limits.portfolio_usefulness` — 2 currencies par `available: false`
- Record `_shared/records.py` ke `apex.strength.state/v1` se validate hota hai

## Failure modes

| Kya | Rok |
|---|---|
| Overlapping pairs se double-counting | `guard.exposure` per-currency weight 1; `duplicates` aur `redundant_pairs` naam se; `residual_pct` cycle ki disagreement |
| 2 currencies ko "cross-section" kehna | `coverage.cross_section` false + note + `limits.rank_kind` |
| Strong pair ko strong currency samajhna | dono sides alag strength rakhte hain (EUR = +r/2, USD = −r/2) |
| Alag components ko compare karna | `guard.components`; `limits.components` |
| Basket (DXY/DTWEXBGS) ko ek currency ki tarah milana | `excluded` list mein wajah ke saath; vector mein nahi |
| Look-ahead | har horizon `as_of` tak ke bars se; `pair_series` future bars drop karta hai; stability bhi online |
| In-sample ko forecast samajhna | `limits.not_a_forecast` — yeh decomposition hai, calibrated forecast `09_calibration` mein |
| Thin history par guess | `available: false` + reason, sab required keys ke saath |

## Unavailable paths

- Koi pair capture nahi / bars `max(min_bars=64, max_horizon+1)` se kam → `available: false`,
  `currencies: []`, `horizons: {}`, `coverage.pairs_missing` poora universe, `limits.reason`.
- `stability`: 2 se kam bars → `stability.available: false` + reason (horizon phir bhi valid).
- `portfolio_usefulness`: 3 se kam currencies → `available: false` + reason.
- `context`: risk record nahi ya `as_of` ke baad ka → `available: false` + reason.

## Code

| File | Kaam |
|---|---|
| `currency_strength.py` | `StrengthSpec`, `parse_pair`, `canonical_pair`, `pair_series`, `aligned_closes`, `exposure_weights`, `guard`, `solve_strength`, `ranking_from`, `pair_returns`, `realized_vol`, `ranking_stability`, `risk_context`, `currency_strength_state` |
| `../../_tools/run_strength.py` | EURUSD daily capture (+ optional risk state) se `strength/<date>.json` |
| `../../tests/test_currency_strength.py` | 29 tests (pairs, guard, solve, state, real capture) |

```
python _tools/run_strength.py --date 2026-12-20
```

## Evidence — 2026-12-24

```
EURUSD: 1500 bars (2022-03-02 -> 2026-12-18) | pairs EURUSD | currencies EUR, USD
        cross_section False | guard rank 1 | exposure EUR deg 1 (weight 1.0), USD deg 1 (weight 1.0)
  1w ( 5d)  EUR -0.552% (#2)  USD +0.552% (#1)  spread 1.104%  residual 0.0000  stability 0.60, 52 flips/252
  1m (21d)  EUR -1.367% (#2)  USD +1.367% (#1)  spread 2.735%  residual 0.0000  stability 0.69, 18 flips/252
  3m (63d)  EUR -2.677% (#2)  USD +2.677% (#1)  spread 5.354%  residual 0.0000  stability 0.79, 21 flips/252
coverage: 44/45 G10 pairs missing; currencies missing AUD, CAD, CHF, GBP, JPY, NOK, NZD, SEK
excluded: XAUUSD (metal), DTWEXBGS (broad dollar basket, monthly)
context: risk_off (agreement 0.67) as of 2026-12-19 — context, not signal
```

Paanch cheezein is table se seedha nikalti hain.

**Pehli: vector ek pair ka aaina hai, cross-section nahi.** Sirf `EURUSD` maujood hai, is liye
`USD > EUR` ka matlab yeh hai ke EURUSD ne us window mein neeche move kiya (1w −1.104%,
1m −2.735%, 3m −5.354% log return). `coverage.cross_section` false hai aur
`limits.portfolio_usefulness` `available: false` — 2 currencies par ranking ka koi cross-sectional
matlab nahi. Jo bhi consumer is vector ko cross-sectional signal samajh kar use karega woh
ghalat hoga, aur record usay yeh saaf bata raha hai.

**Doosri: 45 mein 44 pairs maujood nahi.** G10 universe (10 currencies, 45 pairs) mein se sirf
ek pair capture hua hai; 8 currencies (`AUD, CAD, CHF, GBP, JPY, NOK, NZD, SEK`) ka koi pair
nahi. Isi liye `pairs_missing` list 44 entries ki hai, aur gold (`XAUUSD`) currency nahi hone ki
wajah se vector se bahar hai — yeh teen lines coverage field ka pura kaam hai.

**Teesri: guard ne real capture par kuch nahi pakda — aur yehi sahi jawab hai.** Ek pair,
koi duplicate nahi, `independent_rank` 1, `redundant_pairs` khali, har currency ka
`total_weight` 1.0. Guard ka asli imtihaan synthetic tests se hota hai: `EURUSD` + `EURGBP` +
`GBPUSD` ka triangle (rank 2 < 3, `GBPUSD` redundant), aur
`EURUSD` + `USDEUR` (duplicate drop). Cycle hone par `residual_pct` us disagreement ko dikhata
hai (test mein 1.5 vs 1.2 ka farq pakda jata hai).

**Chauthi: stability ranking ka sab se bara disclaimer hai.** `same_order_share` 1w par **0.60**
(252 bars mein 52 flips), 1m par **0.69** (18 flips), 3m par **0.79** (21 flips). Yani chhote
horizon par `USD > EUR` har dusre-teesre hafte palat jata hai. Ranking ek state hai, is liye
woh din-ba-din badalti rehti hai.

**Panchwi: yeh decomposition hai, forecast nahi.** Strength ka `return_pct` wahi hai jo
`01_multi_timeframe` ne 1w par −1.10%, 1m par −2.70%, 3m par −5.21% bataya (farq log vs simple
return ka hai). Koi bhi forward-looking number nahi — calibrated probability `09_calibration` ka
kaam hai.

## Kya nahi hai

| Cheez | Kyun nahi |
|---|---|
| Cross-sectional strength (ranking) | Sirf ek pair hai — 3+ currencies aur unke independent pairs chahiye |
| USD ki asli strength ek basket par | `DTWEXBGS`/DXY ek basket hai (EUR weight bara); vector mein milana double count hai |
| Gold ko currency ki tarah ginnna | `XAUUSD` metal pair hai, wajah `excluded` mein |
| Carry / rates / macro ka strength | Alag components (`05_carry_premium`, `04_rates/`, `03_macro/`) |
| Forecast / calibrated probability | Yeh state hai; `09_calibration` |
| Portfolio usefulness ka test | 3+ independent currencies ke bina measure hi nahi hota (`available: false`) |

## Status

`implemented` — 29 tests, jin mein 6 asli captures par (`TestRealCapture`). Char tests pin
karte hain ke ek currency ka exposure weight kabhi 1 se zyada nahi hota, reversed duplicate
pair drop hota hai, triangle mein ek redundant pair + `residual_pct` aata hai, aur 2 currencies
ke saath `cross_section` false rehta hai. Ek real-capture test pin karta hai ke `as_of` ke baad
ke bars record nahi badalte. `python -m unittest discover -s tests`: 1126 tests, sirf 3
pre-existing `test_pipeline.TestPipelineComposes` failures.
